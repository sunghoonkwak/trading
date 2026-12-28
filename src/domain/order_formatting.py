# -*- coding: utf-8 -*-
"""Dependency-free order formatting, masking, and label normalization helpers."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

_EMPTY_SENTINELS = frozenset({"", "Unknown", "nan", "None"})


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    # Support pandas/numpy NA scalars without importing pandas.
    if hasattr(value, "__float__"):
        try:
            if math.isnan(float(value)):
                return True
        except (TypeError, ValueError):
            pass
    return False


def first_present_value(*values: Any, default: Any = None) -> Any:
    """Return the first non-empty, non-NaN value from ``values``."""
    for value in values:
        if _is_missing(value):
            continue
        if isinstance(value, str) and value.strip() in _EMPTY_SENTINELS:
            continue
        return value
    return default


def format_order_quantity(value: Any) -> str:
    """Preserve fractional broker quantities while keeping whole shares compact."""
    if _is_missing(value):
        return "0"

    text = str(value).strip()
    if not text:
        return "0"

    try:
        quantity = Decimal(text)
    except (InvalidOperation, ValueError):
        return text

    if quantity == quantity.to_integral_value():
        return str(quantity.quantize(Decimal("1")))
    return format(quantity.normalize(), "f")


def mask_order_id(value: Any) -> str:
    """Mask order IDs of any length so raw order numbers are never logged."""
    if _is_missing(value):
        return "***"
    text = str(value).strip()
    if not text:
        return "***"
    if text in _EMPTY_SENTINELS:
        return text
    if len(text) > 12:
        return f"{text[:6]}...{text[-6:]}"
    if len(text) > 4:
        return f"***{text[-4:]}"
    return "***"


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
    if _is_missing(order_id):
        return ""
    text = str(order_id).strip()
    if not text or text in _EMPTY_SENTINELS:
        return ""
    if str(broker or "").strip().lower() == "kis" and text.isascii() and text.isdigit():
        stripped = text.lstrip("0")
        return stripped or "0"
    return text


def format_iso_order_time(value: Any) -> Optional[str]:
    """Extract ``HH:MM:SS`` from an ISO-8601 timestamp string."""
    if _is_missing(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).strftime("%H:%M:%S")
    except ValueError:
        if "T" in text:
            time_part = text.split("T", 1)[1]
            return time_part[:8] if len(time_part) >= 8 else None
        return None
