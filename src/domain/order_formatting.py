# -*- coding: utf-8 -*-
"""Broker-neutral order value formatting, masking, and timestamp helpers."""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

EMPTY_SENTINELS = frozenset({"", "Unknown", "nan", "None"})


def is_missing_value(value: Any) -> bool:
    """Return True when ``value`` is None or a float/pandas/numpy NaN scalar."""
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
        if is_missing_value(value):
            continue
        if isinstance(value, str) and value.strip() in EMPTY_SENTINELS:
            continue
        return value
    return default


def format_order_quantity(value: Any) -> str:
    """Preserve fractional quantities while keeping whole shares compact."""
    if is_missing_value(value):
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
    if is_missing_value(value):
        return "***"
    text = str(value).strip()
    if not text:
        return "***"
    if text in EMPTY_SENTINELS:
        return text
    if len(text) > 12:
        return f"{text[:6]}...{text[-6:]}"
    if len(text) > 4:
        return f"***{text[-4:]}"
    return "***"


def format_iso_order_time(value: Any) -> Optional[str]:
    """Extract ``HH:MM:SS`` from an ISO-8601 timestamp string."""
    if is_missing_value(value):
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
