# -*- coding: utf-8 -*-
"""Broker-boundary order ID and Toss label normalization helpers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from domain.order_formatting import EMPTY_SENTINELS, first_present_value, is_missing_value


def resolve_toss_order_label(order_type: str, time_in_force: str) -> str:
    """Map Toss ``orderType`` + ``timeInForce`` to a compact order-type label."""
    ot = str(order_type or "").strip().upper()
    tif = str(time_in_force or "").strip().upper()
    if ot == "LIMIT" and tif == "CLS":
        return "LOC"
    if ot == "MARKET" and tif == "CLS":
        return "MOC"
    if tif == "OPG":
        return "OPG"
    return ot


def toss_order_label_from_row(row_lower: Mapping[str, Any]) -> str:
    """Resolve Toss order label from a lowercased open-order row."""
    order_type = str(row_lower.get("ordertype", row_lower.get("order_type", "")))
    time_in_force = str(row_lower.get("timeinforce", row_lower.get("time_in_force", "")))
    return resolve_toss_order_label(order_type, time_in_force)


def format_toss_side_label(
    side: str,
    order_type: str,
    time_in_force: str,
    *,
    include_market: bool = False,
) -> str:
    """Format a human-readable side/order-type label such as ``LOC Buy``."""
    raw_side = str(side or "").strip()
    upper_side = raw_side.upper()
    base_side = "Buy" if upper_side == "BUY" else "Sell" if upper_side == "SELL" else raw_side
    label = resolve_toss_order_label(order_type, time_in_force)
    if label in {"LOC", "MOC", "OPG"}:
        return f"{label} {base_side}"
    if include_market and label == "MARKET":
        return f"Market {base_side}"
    return base_side


def extract_order_id(row_lower: Mapping[str, Any]) -> str:
    """Return the first non-empty KIS or Toss order ID from a lowercased row."""
    found = first_present_value(
        row_lower.get("odno"),
        row_lower.get("ord_no"),
        row_lower.get("orderid"),
        default="",
    )
    return str(found) if found is not None else ""


def normalize_broker_order_id(broker: str, order_id: Any) -> str:
    """Normalize a broker order ID for reliable cross-endpoint matching.

    KIS numeric order numbers (``ODNO`` / ``ODER_NO`` / ``OODER_NO``) may vary
    in zero-padding between REST and WebSocket payloads, so all-digit KIS IDs
    are canonicalized without leading zeros. Toss IDs are opaque tokens and are
    matched verbatim after stripping whitespace.
    """
    if is_missing_value(order_id):
        return ""
    text = str(order_id).strip()
    if not text or text in EMPTY_SENTINELS:
        return ""
    if str(broker or "").strip().lower() == "kis" and text.isascii() and text.isdigit():
        stripped = text.lstrip("0")
        return stripped or "0"
    return text
