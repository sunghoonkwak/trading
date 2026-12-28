# -*- coding: utf-8 -*-
"""Toss broker adapter for open-order queries, actions, and display formatting."""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from application.ports.order_normalization import toss_order_label_from_row
from domain.order_formatting import (
    first_present_value,
    format_iso_order_time,
    format_order_quantity,
    mask_order_id,
)
from domain.portfolio.symbols import is_kr_asset
from infrastructure.toss import account_cache, auth
from infrastructure.toss.rest import orders as toss_orders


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


def format_toss_order_for_display(
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    """Extract display tuple ``(side, price, qty, time_str)`` for a Toss order."""
    side = "Buy" if str(row_l.get("side", "")).upper() == "BUY" else "Sell"
    label = toss_order_label_from_row(row_l)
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
    qty = format_order_quantity(q_val)
    time_str = format_iso_order_time(row_l.get("orderedat"))
    return side, price, qty, time_str


def fetch_toss_open_orders() -> pd.DataFrame:
    """Fetch all paginated Toss ``OPEN`` orders tagged with ``_market='TOSS'``."""
    access_token = auth.load_access_token()
    account_seq = account_cache.get_default_account_seq(access_token)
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
        result = toss_orders.get_orders(**kwargs)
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


def execute_toss_manage_action(
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    """Execute a Toss order cancel (``'2'``) or limit correction (``'1'``)."""
    if action_type == "2":
        access_token = auth.load_access_token()
        account_seq = account_cache.get_default_account_seq(access_token)
        result = toss_orders.cancel_order(
            order_id=str(order_no),
            account_seq=account_seq,
            access_token=access_token,
        )
        logging.info("[OrderAdmin] TOSS CANCEL success: %s", mask_order_id(order_no))
        return pd.DataFrame([result]), None

    if action_type != "1":
        return None, f"Unsupported Toss order action: {action_type}"

    price_text = _parse_positive_decimal_text(new_price)
    if price_text is None:
        return None, "Valid positive new_price is required for Toss order correction"

    symbol = first_present_value(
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
        raw_qty = first_present_value(
            order_data.get("remainingquantity"),
            order_data.get("remaining_quantity"),
            order_data.get("quantity"),
            order_data.get("orderquantity"),
        )
        quantity_text = _parse_positive_int_text(raw_qty)
        if quantity_text is None:
            return None, "Valid positive integer quantity is required for KR Toss order correction"

    access_token = auth.load_access_token()
    account_seq = account_cache.get_default_account_seq(access_token)
    result = toss_orders.modify_order(
        order_id=str(order_no),
        account_seq=account_seq,
        access_token=access_token,
        order_type="LIMIT",
        quantity=quantity_text,
        price=price_text,
    )
    logging.info("[OrderAdmin] TOSS CORRECT success: %s", mask_order_id(order_no))
    return pd.DataFrame([result]), None
