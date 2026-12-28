# -*- coding: utf-8 -*-
"""Cross-broker open-order aggregation, dispatch, and display-sync facade."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import Any, Callable, ContextManager, Dict, Optional, Tuple

import pandas as pd

from domain.order_formatting import first_present_value, mask_order_id
from infrastructure import trading_configuration as trading_config
from infrastructure.display import add_alert, clear_order_states, update_order_state
from infrastructure.kis import order_admin as kis_order_admin
from infrastructure.toss import order_admin as toss_order_admin


class OpenOrderFetchError(RuntimeError):
    """Raised when no configured broker can provide open-order data."""


def _format_order_for_display(
    market: str,
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    if market == "KR":
        return kis_order_admin.format_kis_domestic_order_for_display(row_l)
    if market == "TOSS":
        return toss_order_admin.format_toss_order_for_display(row_l)
    return kis_order_admin.format_kis_overseas_order_for_display(row_l)


def _execute_manage_action(
    market: str,
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    if market == "TOSS":
        return toss_order_admin.execute_toss_manage_action(
            action_type, order_no, order_data, new_price
        )
    return kis_order_admin.execute_kis_manage_action(
        market, action_type, order_no, order_data, new_price
    )


class OrderAdminCoordinator:
    """Instance-owned cross-broker open-order facade with explicit callbacks."""

    def __init__(
        self,
        *,
        on_order_modified: Optional[Callable[[str, str, str], Any]] = None,
        submission_tracker: Optional[Callable[[str], ContextManager[Any]]] = None,
    ) -> None:
        self._on_order_modified = on_order_modified
        self._submission_tracker = submission_tracker

    def _notify_order_modified(
        self,
        market: str,
        old_order_no: str,
        res_df: Optional[pd.DataFrame],
    ) -> None:
        if self._on_order_modified is None or res_df is None or res_df.empty:
            return
        row_lower = {str(k).lower(): v for k, v in res_df.iloc[0].items()}
        new_order_no = first_present_value(
            row_lower.get("orderid"),
            row_lower.get("odno"),
            row_lower.get("ord_no"),
            default="",
        )
        new_order_str = str(new_order_no or "").strip()
        if not new_order_str or new_order_str == str(old_order_no).strip():
            return
        broker = "toss" if str(market or "").strip().upper() == "TOSS" else "kis"
        try:
            self._on_order_modified(broker, str(old_order_no), new_order_str)
        except Exception as exc:
            logging.warning(
                "[OrderAdmin] Failed to link replaced order %s -> %s: %s",
                mask_order_id(old_order_no),
                mask_order_id(new_order_str),
                exc,
            )

    def fetch_open_orders(self) -> Tuple[pd.DataFrame, int, int, int]:
        """Fetch open orders from all configured markets."""
        df_us, df_kr, fetch_attempts, successful_fetches = (
            kis_order_admin.fetch_kis_open_orders()
        )

        fetch_attempts += 1
        try:
            df_toss = toss_order_admin.fetch_toss_open_orders()
            if not df_toss.empty:
                df_toss["_market"] = "TOSS"
            successful_fetches += 1
        except Exception as exc:
            logging.error("[OrderAdmin] Toss order fetch failed: %s", exc)
            df_toss = pd.DataFrame()

        if fetch_attempts and not successful_fetches:
            raise OpenOrderFetchError("All broker open-order fetches failed")

        if df_us.empty and df_kr.empty and df_toss.empty:
            return pd.DataFrame(), 0, 0, 0

        combined = pd.concat([df_us, df_kr, df_toss], ignore_index=True)
        return combined, len(df_us), len(df_kr), len(df_toss)

    def execute_manage_action(
        self,
        market: str,
        action_type: str,
        order_data: Dict[str, Any],
        new_price: Optional[str] = None,
    ) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
        """Execute a cancel (2) or correction (1) for an open order."""
        t_ord = {k.lower(): v for k, v in order_data.items()}
        order_no = first_present_value(
            t_ord.get("odno"),
            t_ord.get("ord_no"),
            t_ord.get("orderid"),
            default="Unknown",
        )
        action_name = "CANCEL" if action_type == "2" else "CORRECT"

        masked_order_no = mask_order_id(order_no)
        logging.info(
            "[OrderAdmin] Requesting %s for order %s (%s)",
            action_name,
            masked_order_no,
            market,
        )

        broker = "toss" if str(market or "").strip().upper() == "TOSS" else "kis"
        submission_ctx = (
            self._submission_tracker(broker)
            if action_type == "1" and callable(self._submission_tracker)
            else nullcontext()
        )

        try:
            with submission_ctx:
                res_df, msg = _execute_manage_action(
                    market,
                    action_type,
                    order_no,
                    t_ord,
                    new_price,
                )

                if res_df is not None and action_type == "1":
                    self._notify_order_modified(market, str(order_no), res_df)

            if res_df is not None:
                logging.info(
                    "[OrderAdmin] %s success: %s | Msg: %s",
                    action_name,
                    masked_order_no,
                    msg,
                )
            else:
                logging.warning(
                    "[OrderAdmin] %s failed: %s | Msg: %s",
                    action_name,
                    masked_order_no,
                    msg,
                )

            return res_df, msg
        except Exception as exc:
            logging.error(
                "[OrderAdmin] %s exception: %s | Error: %s",
                action_name,
                masked_order_no,
                exc,
            )
            return None, str(exc)

    def sync_open_orders(self):
        """Sync open orders into display state."""
        add_alert("[ORD] Syncing open orders...", "INFO")
        try:
            df, num_us, num_kr, num_toss = self.fetch_open_orders()
            clear_order_states()
            add_alert(
                f"[ORD] updated! Orders US/KR/Toss : {num_us} / {num_kr} / {num_toss}",
                "SUCCESS",
            )
            if not df.empty:
                for _, row in df.iterrows():
                    row_l = {k.lower(): v for k, v in row.items()}
                    odno = first_present_value(
                        row_l.get("odno"),
                        row_l.get("ord_no"),
                        row_l.get("orderid"),
                        default="Unknown",
                    )
                    pdno = first_present_value(
                        row_l.get("pdno"),
                        row_l.get("stck_shrn_iscd"),
                        row_l.get("symbol"),
                        default="Unknown",
                    )
                    api_name = first_present_value(
                        row_l.get("prdt_name"),
                        row_l.get("stck_nm"),
                        row_l.get("stck_nm40"),
                        row_l.get("symbolname"),
                        row_l.get("instrumentname"),
                        row_l.get("name"),
                        default="Unknown",
                    )

                    market = row.get("_market", "US")
                    broker = "TOSS" if market == "TOSS" else "KIS"
                    if market == "TOSS" and api_name == "Unknown":
                        api_name = pdno
                    if api_name != pdno:
                        trading_config.update_stock_name(pdno, api_name)
                    stock_info = trading_config.get_stock_info(pdno)

                    display_name = first_present_value(
                        stock_info.get("name"), api_name, default=pdno
                    )
                    side, price, qty, time_str = _format_order_for_display(market, row_l)

                    update_order_state(
                        odno,
                        pdno,
                        display_name,
                        side,
                        price,
                        qty,
                        "PLACED",
                        notify=False,
                        time_str=time_str,
                        broker=broker,
                    )
            return True
        except Exception as exc:
            add_alert(f"Sync failed: {exc}", "ERROR")
            return None


_DEFAULT_COORDINATOR = OrderAdminCoordinator()


def fetch_open_orders() -> Tuple[pd.DataFrame, int, int, int]:
    """Fetch open orders through the stateless default coordinator."""
    return _DEFAULT_COORDINATOR.fetch_open_orders()


def execute_manage_action(
    market: str,
    action_type: str,
    order_data: Dict[str, Any],
    new_price: Optional[str] = None,
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    """Execute a cancel/correction through the stateless default coordinator."""
    return _DEFAULT_COORDINATOR.execute_manage_action(
        market, action_type, order_data, new_price
    )


def sync_open_orders():
    """Sync open orders into display state."""
    return _DEFAULT_COORDINATOR.sync_open_orders()
