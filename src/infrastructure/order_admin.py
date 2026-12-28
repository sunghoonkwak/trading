# -*- coding: utf-8 -*-
"""Infrastructure adapter for cross-broker open-order administration."""

import logging
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from domain.order_formatting import (
    first_present_value,
    format_iso_order_time,
    format_order_quantity,
    mask_order_id,
    toss_order_label_from_row,
)
from domain.portfolio.symbols import is_kr_asset
from infrastructure import runtime_settings
from infrastructure import trading_configuration as trading_config
from infrastructure.display import add_alert, clear_order_states, update_order_state


class OpenOrderFetchError(RuntimeError):
    """Raised when no configured broker can provide open-order data."""


_order_modified_callback = None
_order_submission_tracker = None


def configure_order_modified_callback(callback) -> None:
    """Register callback ``(broker, old_order_id, new_order_id)`` for modified orders."""
    global _order_modified_callback
    _order_modified_callback = callback


def configure_order_submission_tracker(tracker) -> None:
    """Register context-manager factory ``(broker) -> ContextManager`` for order modifies."""
    global _order_submission_tracker
    _order_submission_tracker = tracker


def _notify_order_modified(
    market: str,
    old_order_no: str,
    res_df: Optional[pd.DataFrame],
) -> None:
    if _order_modified_callback is None or res_df is None or res_df.empty:
        return
    row_lower = {str(k).lower(): v for k, v in res_df.iloc[0].items()}
    new_order_no = _first_present(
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
        _order_modified_callback(broker, str(old_order_no), new_order_str)
    except Exception as exc:
        logging.warning(
            "[OrderAdmin] Failed to link replaced order %s -> %s: %s",
            _mask_order_id(old_order_no),
            _mask_order_id(new_order_str),
            exc,
        )


def _get_trenv():
    from infrastructure.kis.kis_api import kis_auth as ka

    return ka.getTREnv()


def _get_domestic_order_endpoints():
    from infrastructure.kis.kis_api.domestic_stock.inquire_psbl_rvsecncl.inquire_psbl_rvsecncl import (
        inquire_psbl_rvsecncl,
    )
    from infrastructure.kis.kis_api.domestic_stock.order_rvsecncl.order_rvsecncl import (
        order_rvsecncl,
    )

    return inquire_psbl_rvsecncl, order_rvsecncl


def _get_overseas_order_endpoints():
    from infrastructure.kis.kis_api.overseas_stock.inquire_nccs.inquire_nccs import (
        inquire_nccs as inquire_nccs_overseas,
    )
    from infrastructure.kis.kis_api.overseas_stock.order_rvsecncl.order_rvsecncl import (
        order_rvsecncl as order_rvsecncl_overseas,
    )

    return inquire_nccs_overseas, order_rvsecncl_overseas


def _get_toss_cancel_helpers():
    from infrastructure.toss.account_cache import get_default_account_seq
    from infrastructure.toss.auth import load_access_token
    from infrastructure.toss.rest.orders import cancel_order

    return load_access_token, get_default_account_seq, cancel_order


def _get_toss_modify_helpers():
    from infrastructure.toss.account_cache import get_default_account_seq
    from infrastructure.toss.auth import load_access_token
    from infrastructure.toss.rest.orders import modify_order

    return load_access_token, get_default_account_seq, modify_order


def _fetch_toss_open_orders() -> pd.DataFrame:
    from infrastructure.toss.account_cache import get_default_account_seq
    from infrastructure.toss.auth import load_access_token
    from infrastructure.toss.rest.orders import get_orders

    access_token = load_access_token()
    account_seq = get_default_account_seq(access_token)
    all_orders: list[dict[str, Any]] = []
    cursor: Optional[str] = None
    seen_cursors: set[str] = set()

    while True:
        kwargs: Dict[str, Any] = {
            "account_seq": account_seq,
            "status": "OPEN",
            "access_token": access_token,
        }
        if cursor is not None:
            kwargs["cursor"] = cursor
        result = get_orders(**kwargs)
        orders = result.get("orders")
        if isinstance(orders, list) and orders:
            all_orders.extend(orders)

        has_next = bool(result.get("hasNext"))
        next_cursor = result.get("nextCursor")
        if (
            not has_next
            or not isinstance(next_cursor, str)
            or not next_cursor
            or next_cursor in seen_cursors
        ):
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    if not all_orders:
        return pd.DataFrame()

    df_toss = pd.DataFrame(all_orders)
    df_toss["_market"] = "TOSS"
    return df_toss


_first_present = first_present_value
_format_order_quantity = format_order_quantity
_toss_order_label = toss_order_label_from_row
_mask_order_id = mask_order_id
_format_iso_order_time = format_iso_order_time


def _format_kis_order_time(row_l: Dict[str, Any]) -> Optional[str]:
    raw_time = row_l.get("ord_tmd", "")
    if raw_time is None or pd.isna(raw_time):
        return None

    raw_time = str(raw_time)
    if raw_time and len(raw_time) == 6:
        return f"{raw_time[:2]}:{raw_time[2:4]}:{raw_time[4:]}"
    return None


def _format_kis_domestic_order_for_display(
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    side = "Buy" if row_l.get("sll_buy_dvsn_cd") == "02" else "Sell"
    price = str(int(float(row_l.get("ord_unpr", "0"))))
    qty = str(row_l.get("psbl_qty", 0))
    return side, price, qty, _format_kis_order_time(row_l)


def _format_toss_order_for_display(
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    side = "Buy" if str(row_l.get("side", "")).upper() == "BUY" else "Sell"
    label = _toss_order_label(row_l)
    if label in {"LOC", "MOC", "OPG"}:
        side = f"{label} {side}"

    p_val = row_l.get("price")
    try:
        p_float = float(p_val) if p_val is not None else 0.0
        price = f"{p_float:.2f}" if p_float > 0 else "Market"
    except Exception:
        price = "Market"

    q_val = next(
        (
            value
            for value in (
                row_l.get("remainingquantity"),
                row_l.get("remaining_quantity"),
                row_l.get("quantity"),
                row_l.get("orderquantity"),
            )
            if value is not None and not pd.isna(value)
        ),
        0,
    )
    qty = _format_order_quantity(q_val)
    time_str = _format_iso_order_time(row_l.get("orderedat"))
    return side, price, qty, time_str


def _format_kis_overseas_order_for_display(
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    side_text = row_l.get(
        "sll_buy_dvsn_cd_name",
        row_l.get("sll_buy_dvsn_name", ""),
    ).strip()
    if not side_text or side_text in ["?", "nan", "None", ""]:
        side = "Buy" if row_l.get("sll_buy_dvsn_cd") == "02" else "Sell"
    elif "매수" in side_text:
        side = side_text.replace("매수", " Buy")
    elif "매도" in side_text:
        side = side_text.replace("매도", " Sell")
    else:
        side = side_text

    p_val = row_l.get(
        "ft_ord_unpr3",
        row_l.get(
            "ft_ord_unpr4",
            row_l.get("ovrs_ord_unpr", row_l.get("ord_unpr", "0")),
        ),
    )
    try:
        p_float = float(p_val)
        price = f"{p_float:.2f}" if p_float > 0 else "Market"
    except Exception:
        price = "0"

    q_val = row_l.get(
        "nccs_qty",
        row_l.get("ft_ord_qty4", row_l.get("ord_qty", 0)),
    )
    qty = str(int(float(q_val)))
    return side, price, qty, _format_kis_order_time(row_l)


def _format_order_for_display(
    market: str,
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    if market == "KR":
        return _format_kis_domestic_order_for_display(row_l)
    if market == "TOSS":
        return _format_toss_order_for_display(row_l)
    return _format_kis_overseas_order_for_display(row_l)


def fetch_open_orders() -> Tuple[pd.DataFrame, int, int, int]:
    """Fetch open orders from all configured markets."""
    df_us = pd.DataFrame()
    df_kr = pd.DataFrame()
    fetch_attempts = 0
    successful_fetches = 0
    if runtime_settings.is_kis_rest_api_enabled():
        fetch_attempts += 1
        if runtime_settings.is_kis_domestic_enabled():
            fetch_attempts += 1
        try:
            trenv = _get_trenv()
            cano = trenv.my_acct
            prod = trenv.my_prod
            inquire_nccs_overseas, _ = _get_overseas_order_endpoints()
            df_us = inquire_nccs_overseas(
                cano=cano,
                acnt_prdt_cd=prod,
                ovrs_excg_cd="NASD",
                sort_sqn="DS",
                FK200="",
                NK200="",
            )
            if not df_us.empty:
                df_us["_market"] = "US"
            successful_fetches += 1
        except Exception as e:
            logging.error("[OrderAdmin] US order fetch failed: %s", e)

        if runtime_settings.is_kis_domestic_enabled():
            try:
                trenv = _get_trenv()
                cano = trenv.my_acct
                prod = trenv.my_prod
                inquire_psbl_rvsecncl, _ = _get_domestic_order_endpoints()
                df_kr = inquire_psbl_rvsecncl(
                    cano=cano,
                    acnt_prdt_cd=prod,
                    inqr_dvsn_1="0",
                    inqr_dvsn_2="0",
                )
                if not df_kr.empty:
                    df_kr["_market"] = "KR"
                successful_fetches += 1
            except Exception as e:
                logging.error("[OrderAdmin] KR order fetch failed: %s", e)

    fetch_attempts += 1
    try:
        df_toss = _fetch_toss_open_orders()
        if not df_toss.empty:
            df_toss["_market"] = "TOSS"
        successful_fetches += 1
    except Exception as e:
        logging.error("[OrderAdmin] Toss order fetch failed: %s", e)
        df_toss = pd.DataFrame()

    if fetch_attempts and not successful_fetches:
        raise OpenOrderFetchError("All broker open-order fetches failed")

    if df_us.empty and df_kr.empty and df_toss.empty:
        return pd.DataFrame(), 0, 0, 0

    combined = pd.concat([df_us, df_kr, df_toss], ignore_index=True)
    return combined, len(df_us), len(df_kr), len(df_toss)


def _parse_positive_decimal_text(value: Any) -> Optional[str]:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if parsed <= 0:
        return None
    return text


def _parse_positive_int_text(value: Any) -> Optional[str]:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if parsed <= 0 or parsed != parsed.to_integral_value():
        return None
    return str(parsed.quantize(Decimal("1")))


def _execute_toss_manage_action(
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    if action_type == "2":
        load_access_token, get_default_account_seq, cancel_order = (
            _get_toss_cancel_helpers()
        )
        access_token = load_access_token()
        account_seq = get_default_account_seq(access_token)
        result = cancel_order(
            order_id=str(order_no),
            account_seq=account_seq,
            access_token=access_token,
        )
        logging.info("[OrderAdmin] TOSS CANCEL success: %s", _mask_order_id(order_no))
        return pd.DataFrame([result]), None

    if action_type != "1":
        return None, f"Unsupported Toss order action: {action_type}"

    price_text = _parse_positive_decimal_text(new_price)
    if price_text is None:
        return None, "Valid positive new_price is required for Toss order correction"

    symbol = _first_present(
        order_data.get("symbol"),
        order_data.get("pdno"),
        order_data.get("stck_shrn_iscd"),
        default="",
    )
    is_kr = is_kr_asset(
        ticker=symbol,
        currency=order_data.get("currency"),
        market=order_data.get("market"),
    )

    quantity_text: Optional[str] = None
    if is_kr:
        raw_qty = _first_present(
            order_data.get("remainingquantity"),
            order_data.get("remaining_quantity"),
            order_data.get("quantity"),
            order_data.get("orderquantity"),
        )
        quantity_text = _parse_positive_int_text(raw_qty)
        if quantity_text is None:
            return None, "Valid positive integer quantity is required for KR Toss order correction"

    load_access_token, get_default_account_seq, modify_order = (
        _get_toss_modify_helpers()
    )
    access_token = load_access_token()
    account_seq = get_default_account_seq(access_token)
    result = modify_order(
        order_id=str(order_no),
        account_seq=account_seq,
        access_token=access_token,
        order_type="LIMIT",
        quantity=quantity_text,
        price=price_text,
    )
    logging.info("[OrderAdmin] TOSS CORRECT success: %s", _mask_order_id(order_no))
    return pd.DataFrame([result]), None


def _execute_kis_domestic_manage_action(
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    if not runtime_settings.is_kis_domestic_enabled():
        return None, "KIS domestic order management is disabled"

    trenv = _get_trenv()
    cano = trenv.my_acct
    prod = trenv.my_prod
    _, order_rvsecncl = _get_domestic_order_endpoints()
    return order_rvsecncl(
        env_dv="real",
        cano=cano,
        acnt_prdt_cd=prod,
        krx_fwdg_ord_orgno=order_data.get(
            "ord_gno_brno",
            order_data.get("krx_fwdg_ord_orgno", ""),
        ),
        orgn_odno=order_no,
        ord_dvsn=order_data.get("ord_dvsn_cd", order_data.get("ord_dvsn", "00")),
        rvse_cncl_dvsn_cd="02" if action_type == "2" else "01",
        ord_qty=order_data.get("psbl_qty"),
        ord_unpr=new_price if action_type == "1" else "0",
        qty_all_ord_yn="Y",
        excg_id_dvsn_cd=order_data.get("excg_id_dvsn_cd", "KRX"),
    )


def _execute_kis_overseas_manage_action(
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    trenv = _get_trenv()
    cano = trenv.my_acct
    prod = trenv.my_prod
    _, order_rvsecncl_overseas = _get_overseas_order_endpoints()

    qty = order_data.get(
        "nccs_qty",
        order_data.get("ft_ord_qty4", order_data.get("ord_qty", 0)),
    )
    return order_rvsecncl_overseas(
        cano=cano,
        acnt_prdt_cd=prod,
        ovrs_excg_cd=order_data.get("ovrs_excg_cd", "NASD"),
        pdno=order_data.get("pdno"),
        orgn_odno=order_no,
        rvse_cncl_dvsn_cd="02" if action_type == "2" else "01",
        ord_qty=str(qty),
        ovrs_ord_unpr=new_price if action_type == "1" else "0",
        mgco_aptm_odno="",
        ord_svr_dvsn_cd="0",
        env_dv="real",
    )


def _execute_kis_manage_action(
    market: str,
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    if not runtime_settings.is_kis_rest_api_enabled():
        return None, "KIS REST API is disabled"

    if market == "KR":
        return _execute_kis_domestic_manage_action(
            action_type,
            order_no,
            order_data,
            new_price,
        )
    return _execute_kis_overseas_manage_action(
        action_type,
        order_no,
        order_data,
        new_price,
    )


def _execute_manage_action(
    market: str,
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    if market == "TOSS":
        return _execute_toss_manage_action(action_type, order_no, order_data, new_price)
    return _execute_kis_manage_action(
        market,
        action_type,
        order_no,
        order_data,
        new_price,
    )


def execute_manage_action(
    market: str,
    action_type: str,
    order_data: Dict[str, Any],
    new_price: Optional[str] = None,
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    """Execute a KIS cancel (2) or correction (1) for an open order."""
    t_ord = {k.lower(): v for k, v in order_data.items()}
    order_no = _first_present(
        t_ord.get("odno"),
        t_ord.get("ord_no"),
        t_ord.get("orderid"),
        default="Unknown",
    )
    action_name = "CANCEL" if action_type == "2" else "CORRECT"

    masked_order_no = _mask_order_id(order_no)
    logging.info(
        "[OrderAdmin] Requesting %s for order %s (%s)",
        action_name,
        masked_order_no,
        market,
    )

    broker = "toss" if str(market or "").strip().upper() == "TOSS" else "kis"
    submission_ctx = (
        _order_submission_tracker(broker)
        if action_type == "1" and callable(_order_submission_tracker)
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
                _notify_order_modified(market, str(order_no), res_df)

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
    except Exception as e:
        logging.error(
            "[OrderAdmin] %s exception: %s | Error: %s",
            action_name,
            masked_order_no,
            e,
        )
        return None, str(e)


def _sync_display_open_orders():
    add_alert("[ORD] Syncing open orders...", "INFO")
    try:
        df, num_us, num_kr, num_toss = fetch_open_orders()
        clear_order_states()
        add_alert(
            f"[ORD] updated! Orders US/KR/Toss : {num_us} / {num_kr} / {num_toss}",
            "SUCCESS",
        )
        if not df.empty:
            for _, row in df.iterrows():
                row_l = {k.lower(): v for k, v in row.items()}
                odno = _first_present(
                    row_l.get('odno'),
                    row_l.get('ord_no'),
                    row_l.get('orderid'),
                    default='Unknown',
                )
                pdno = _first_present(
                    row_l.get('pdno'),
                    row_l.get('stck_shrn_iscd'),
                    row_l.get('symbol'),
                    default='Unknown',
                )
                api_name = _first_present(
                    row_l.get('prdt_name'),
                    row_l.get('stck_nm'),
                    row_l.get('stck_nm40'),
                    row_l.get('symbolname'),
                    row_l.get('instrumentname'),
                    row_l.get('name'),
                    default='Unknown',
                )

                market = row.get('_market', 'US')
                broker = "TOSS" if market == "TOSS" else "KIS"
                if market == "TOSS" and api_name == "Unknown":
                    api_name = pdno
                if api_name != pdno:
                    trading_config.update_stock_name(pdno, api_name)
                stock_info = trading_config.get_stock_info(pdno)

                display_name = _first_present(stock_info.get('name'), api_name, default=pdno)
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
    except Exception as e:
        add_alert(f"Sync failed: {e}", "ERROR")
        return None


def sync_open_orders():
    """Sync open orders into display state."""
    return _sync_display_open_orders()
