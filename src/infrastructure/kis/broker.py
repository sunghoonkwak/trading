# -*- coding: utf-8 -*-
"""KIS adapter for strategy trading operations."""

import logging
from datetime import datetime
from typing import Any, List, Tuple

import requests

from application.ports.contracts import BrokerOrderEvent
from application.ports.order_normalization import normalize_broker_order_id
from domain.strategy.base import OrderSide, StrategyOrder
from domain.strategy.constants import ORDER_TYPE_LIMIT, ORDER_TYPE_LOC, TZ_ET
from infrastructure import runtime_settings
from infrastructure import trading_configuration as trading_config
from infrastructure.kis.constants import (
    EXCHANGE_CODE_MAP,
    ORDER_TYPE_US_LIMIT,
    ORDER_TYPE_US_LOC,
)

ka = None
inquire_psamount = None
order_overseas_stock = None
inquire_ccnl_overseas = None

_ORDER_TYPE_TO_KIS = {
    ORDER_TYPE_LIMIT: ORDER_TYPE_US_LIMIT,
    ORDER_TYPE_LOC: ORDER_TYPE_US_LOC,
}


def _get_kis_auth():
    global ka
    if ka is None:
        from infrastructure.kis.kis_api import kis_auth

        ka = kis_auth
    return ka


def _get_inquire_psamount():
    global inquire_psamount
    if inquire_psamount is None:
        from infrastructure.kis.kis_api.overseas_stock.inquire_psamount.inquire_psamount import (
            inquire_psamount as imported_inquire_psamount,
        )

        inquire_psamount = imported_inquire_psamount
    return inquire_psamount


def _get_order_overseas_stock():
    global order_overseas_stock
    if order_overseas_stock is None:
        from infrastructure.kis.kis_api.overseas_stock.order.order import (
            order as imported_order_overseas_stock,
        )

        order_overseas_stock = imported_order_overseas_stock
    return order_overseas_stock


def _get_inquire_ccnl_overseas():
    global inquire_ccnl_overseas
    if inquire_ccnl_overseas is None:
        from infrastructure.kis.kis_api.overseas_stock.inquire_ccnl.inquire_ccnl import (
            inquire_ccnl as imported_inquire_ccnl,
        )

        inquire_ccnl_overseas = imported_inquire_ccnl
    return inquire_ccnl_overseas


def resolve_overseas_exchange_code(symbol: str) -> str:
    """Resolve KIS 4-letter overseas exchange code (NASD/NYSE/AMEX) for a symbol."""
    stock_info = trading_config.get_stock_info(symbol)
    market = str(stock_info.get("market", "NASD")).strip().upper()
    return EXCHANGE_CODE_MAP.get(market, market)


def parse_overseas_orderable_usd(result) -> float:
    """Extract numeric ``ovrs_ord_psbl_amt`` from a KIS ``inquire_psamount`` frame."""
    if result is None or result.empty:
        raise RuntimeError("KIS did not return overseas orderable USD.")
    row = result.iloc[0]
    column = next(
        (key for key in ("ovrs_ord_psbl_amt", "OVRS_ORD_PSBL_AMT") if key in result),
        None,
    )
    if column is None:
        raise RuntimeError("KIS did not return overseas orderable USD.")
    amount = row[column]
    try:
        return float(str(amount).replace(",", ""))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            f"KIS overseas orderable USD is not numeric: {amount!r}"
        ) from exc


def get_orderable_usd(symbol: str, order_price: float) -> float:
    """Return KIS overseas buying power for a representative USD buy."""
    if not runtime_settings.is_kis_rest_api_enabled():
        raise RuntimeError("KIS REST API is disabled")

    ovrs_excg_cd = resolve_overseas_exchange_code(symbol)
    trenv = _get_kis_auth().getTREnv()

    result = _get_inquire_psamount()(
        cano=trenv.my_acct,
        acnt_prdt_cd=trenv.my_prod,
        ovrs_excg_cd=ovrs_excg_cd,
        ovrs_ord_unpr=str(order_price),
        item_cd=symbol,
        env_dv="real",
    )
    return parse_overseas_orderable_usd(result)


def place_overseas_order(order: StrategyOrder) -> Tuple[bool, str]:
    """Place a single overseas stock order through KIS."""
    if not runtime_settings.is_kis_rest_api_enabled():
        return False, "KIS REST API is disabled"
    if order.side not in {OrderSide.BUY, OrderSide.SELL}:
        return False, f"Unsupported KIS order side: {order.side!r}"
    if order.order_type not in _ORDER_TYPE_TO_KIS:
        return False, f"Unsupported KIS order type: {order.order_type!r}"
    if order.quantity <= 0:
        return False, "KIS order quantity must be positive."
    if order.price < 0:
        return False, "KIS order price cannot be negative."
    if order.order_type == ORDER_TYPE_LOC and order.price <= 0:
        return False, "KIS LOC order requires a positive limit price."
    if order.side == OrderSide.BUY and order.price <= 0:
        return False, "KIS BUY order requires a positive limit price."

    try:
        trenv = _get_kis_auth().getTREnv()
        ord_dv = "buy" if order.side == OrderSide.BUY else "sell"

        exec_price = order.price
        exec_type = _ORDER_TYPE_TO_KIS[order.order_type]
        if order.side == OrderSide.SELL and order.price == 0:
            exec_price = 0.01
            exec_type = ORDER_TYPE_US_LIMIT

        ovrs_excg_cd = resolve_overseas_exchange_code(order.symbol)

        res, err = _get_order_overseas_stock()(
            cano=trenv.my_acct,
            acnt_prdt_cd=trenv.my_prod,
            ovrs_excg_cd=ovrs_excg_cd,
            pdno=order.symbol,
            ord_qty=str(order.quantity),
            ovrs_ord_unpr=str(exec_price),
            ord_dv=ord_dv,
            ctac_tlno="",
            mgco_aptm_odno="",
            ord_svr_dvsn_cd="0",
            ord_dvsn=exec_type,
            env_dv="real",
        )

        if res is not None and not res.empty:
            row = res.iloc[0]
            odno_col = next(
                (key for key in ("ODNO", "odno") if key in res.columns),
                None,
            )
            if odno_col is not None:
                order_no = str(row[odno_col]).strip()
                if order_no and order_no.lower() not in {"nan", "none"}:
                    order.broker_order_id = order_no
            return True, "Success"
        return False, str(err)
    except requests.exceptions.Timeout:
        error_msg = (
            f"[AMBIGUOUS] execution timed out for {order.symbol}; "
            f"correlation_id={order.correlation_id or 'unassigned'}"
        )
        logging.error(error_msg)
        return False, error_msg
    except Exception as exc:
        return False, str(exc)


def _opt_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).replace(",", "").strip()
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return None if parsed != parsed else parsed


def _compact_kis_date(date_str: str) -> str:
    digits = "".join(ch for ch in str(date_str or "") if ch.isdigit())
    return digits[:8] if len(digits) >= 8 else ""


def _kis_event_type_from_ccnl_row(
    row_lower: dict[str, Any],
    *,
    order_date: str,
    now_et: datetime,
    order_type: str = "",
) -> str:
    filled_qty = _opt_float(row_lower.get("ft_ccld_qty")) or 0.0
    unfilled_qty = _opt_float(row_lower.get("nccs_qty")) or 0.0
    rvse_cncl = str(row_lower.get("rvse_cncl_dvsn") or "").strip()
    rvse_cncl_name = str(row_lower.get("rvse_cncl_dvsn_name") or "").strip()
    status_name = str(row_lower.get("prcs_stat_name") or "").strip()
    rjct_rson = str(row_lower.get("rjct_rson") or "").strip()
    rjct_name = str(row_lower.get("rjct_rson_name") or "").strip()
    after_market_ext = str(row_lower.get("usa_amk_exts_rqst_yn") or "").strip().upper()

    if rjct_rson or rjct_name or "거부" in status_name:
        return "REJECTED"
    if filled_qty > 0 and unfilled_qty <= 0:
        return "FILL"
    if filled_qty > 0 and unfilled_qty > 0:
        return "PARTIAL_FILL"
    if rvse_cncl == "02" or "취소" in rvse_cncl_name or "취소" in status_name:
        return "CANCELED"
    today_et = now_et.strftime("%Y%m%d")
    if unfilled_qty <= 0 and order_date:
        if order_date < today_et:
            return "EXPIRED"
        if order_date == today_et:
            is_loc = str(order_type or "").strip().upper() == ORDER_TYPE_LOC
            if (is_loc or after_market_ext == "N") and now_et.hour >= 16:
                return "EXPIRED"
            if now_et.hour >= 20:
                return "EXPIRED"
    return "OPEN"


def fetch_order_lifecycle_events(
    unresolved_orders: List[dict[str, Any]],
) -> List[BrokerOrderEvent]:
    """Query KIS overseas ``inquire_ccnl`` for unresolved strategy orders."""
    if not unresolved_orders or not runtime_settings.is_kis_rest_api_enabled():
        return []

    dates = sorted(
        compact
        for item in unresolved_orders
        if (compact := _compact_kis_date(str(item.get("date") or "")))
    )
    if not dates:
        return []

    order_type_by_id: dict[str, str] = {}
    for item in unresolved_orders:
        order_type = str(item.get("order_type") or "").strip().upper()
        for candidate in (
            item.get("broker_order_id"),
            *(item.get("previous_broker_order_ids") or ()),
        ):
            norm = normalize_broker_order_id("kis", candidate)
            if norm:
                order_type_by_id[norm] = order_type
    if not order_type_by_id:
        return []

    now_et = datetime.now(TZ_ET)
    today_et = now_et.strftime("%Y%m%d")
    trenv = _get_kis_auth().getTREnv()
    df = _get_inquire_ccnl_overseas()(
        cano=trenv.my_acct,
        acnt_prdt_cd=trenv.my_prod,
        pdno="%",
        ord_strt_dt=dates[0],
        ord_end_dt=max(dates[-1], today_et),
        sll_buy_dvsn="00",
        ccld_nccs_dvsn="00",
        ovrs_excg_cd="NASD",
        sort_sqn="DS",
        ord_dt="",
        ord_gno_brno="",
        odno="",
        env_dv="real",
    )
    if df is None or df.empty:
        return []

    events: List[BrokerOrderEvent] = []
    for _, row in df.iterrows():
        row_lower = {str(k).lower(): v for k, v in row.items()}
        odno = str(row_lower.get("odno") or "").strip()
        orgn_odno = str(row_lower.get("orgn_odno") or "").strip()
        norm_odno = normalize_broker_order_id("kis", odno)
        norm_orgn = normalize_broker_order_id("kis", orgn_odno)
        if norm_odno in order_type_by_id:
            matched_order_type = order_type_by_id[norm_odno]
        elif norm_orgn in order_type_by_id:
            matched_order_type = order_type_by_id[norm_orgn]
        else:
            continue

        order_date = _compact_kis_date(str(row_lower.get("ord_dt") or ""))
        ord_tmd = str(row_lower.get("ord_tmd") or "").strip()
        event_time = None
        if len(order_date) == 8 and len(ord_tmd) >= 6:
            event_time = (
                f"{order_date[:4]}-{order_date[4:6]}-{order_date[6:8]} "
                f"{ord_tmd[:2]}:{ord_tmd[2:4]}:{ord_tmd[4:6]}"
            )

        event_type = _kis_event_type_from_ccnl_row(
            row_lower,
            order_date=order_date,
            now_et=now_et,
            order_type=matched_order_type,
        )
        rjct_reason = str(
            row_lower.get("rjct_rson_name") or row_lower.get("rjct_rson") or ""
        ).strip() or None
        events.append(
            BrokerOrderEvent(
                broker="kis",
                order_id=odno,
                original_order_id=orgn_odno or None,
                event_type=event_type,
                filled_qty=_opt_float(row_lower.get("ft_ccld_qty")),
                filled_price=_opt_float(row_lower.get("ft_ccld_unpr3")),
                is_cumulative=True,
                filled_amount=_opt_float(row_lower.get("ft_ccld_amt3")),
                event_time=event_time,
                reason=rjct_reason,
            )
        )
    return events
