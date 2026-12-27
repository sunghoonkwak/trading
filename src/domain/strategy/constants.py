# -*- coding: utf-8 -*-
"""Strategy policy defaults shared by strategy modules."""
import re
from collections.abc import Mapping
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_FEAR_GREED = 50.0
DEFAULT_VA_THRESHOLD = 0.15
DEFAULT_RAOEO_PROFIT = 0.10
DEFAULT_REBALANCE_THRESHOLD = 0.05

STRATEGY_HISTORY_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STRATEGY_HISTORY_COMPACT_DATE_RE = re.compile(r"^\d{8}$")

# Broker-neutral order intents used by strategies.
ORDER_TYPE_LIMIT = "LIMIT"
ORDER_TYPE_LOC = "LOC"

ALLOWED_RAOEO_BUY_TYPES = frozenset({"normal", "average", "filling"})
ALLOWED_RAOEO_SELL_TYPES = frozenset({"LOC", "Limit"})
_TRUTHY_DISABLE_VALUES = frozenset({"true", "1", "yes", "on"})

# KIS rejects buy orders exceeding 30% above current price.
# Use 25% cap as a safety margin.
MAX_BUY_PRICE_RATIO = 1.25

TZ_ET = ZoneInfo("America/New_York")


def is_rule_disabled(rule: Mapping[str, Any]) -> bool:
    """Return whether a strategy buy/sell rule has a truthy ``disable`` flag."""
    value = rule.get("disable", False)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in _TRUTHY_DISABLE_VALUES
    return False


def target_order_enabled(target: Mapping[str, Any], side: str) -> bool:
    """Return whether one target order side (``buy`` or ``sell``) is enabled."""
    enabled = target.get("enabled", True)
    if isinstance(enabled, Mapping):
        return enabled.get(side, True) is True
    return enabled is True


def target_has_enabled_orders(target: Mapping[str, Any]) -> bool:
    """Return whether a strategy target has at least one enabled order side."""
    return target_order_enabled(target, "buy") or target_order_enabled(target, "sell")
