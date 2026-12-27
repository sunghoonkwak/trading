# -*- coding: utf-8 -*-
"""Application-owned facade for Toss strategy trading operations."""

import logging
import os
from typing import Dict, Tuple

from domain.strategy.base import OrderSide, StrategyOrder
from domain.strategy.constants import ORDER_TYPE_LIMIT, ORDER_TYPE_LOC
from infrastructure.runtime_settings import ENV_TRUE_VALUES
from infrastructure.toss.account_cache import get_default_account_seq
from infrastructure.toss.auth import load_access_token
from infrastructure.toss.rest.orders import create_order, get_buying_power
from infrastructure.toss.rest.stocks import get_stock_warnings

_BLOCKING_BUY_WARNING_TYPES = frozenset({
    "LIQUIDATION_TRADING",
    "OVERHEATED",
    "INVESTMENT_WARNING",
    "INVESTMENT_RISK",
    "VI_STATIC",
    "VI_DYNAMIC",
    "VI_STATIC_AND_DYNAMIC",
})


def _is_buy_warning_guard_enabled() -> bool:
    return (
        os.environ.get("TOSS_ENABLE_BUY_WARNING_GUARD", "").strip().lower()
        in ENV_TRUE_VALUES
    )


def _check_buy_warnings(symbol: str, access_token: str) -> str | None:
    warnings = get_stock_warnings(symbol=symbol, access_token=access_token)
    matched = sorted(
        {
            str(item.get("warningType", "")).strip().upper()
            for item in warnings
            if isinstance(item, dict)
            and str(item.get("warningType", "")).strip().upper()
            in _BLOCKING_BUY_WARNING_TYPES
        }
    )
    if matched:
        return f"Blocked by Toss stock warning(s): {', '.join(matched)}"
    return None


def _to_float(value, field_name: str) -> float:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"Toss {field_name} is not numeric: {value!r}") from exc


def get_orderable_usd(symbol: str, order_price: float) -> float:
    """Return Toss USD cash buying power."""
    access_token = load_access_token()
    account_seq = get_default_account_seq(access_token)
    result = get_buying_power(
        account_seq=account_seq,
        currency="USD",
        access_token=access_token,
    )
    return _to_float(result.get("cashBuyingPower"), "cashBuyingPower")


def _order_payload(order: StrategyOrder) -> Dict[str, str]:
    if order.order_type not in {ORDER_TYPE_LIMIT, ORDER_TYPE_LOC}:
        raise ValueError(f"Unsupported Toss order type: {order.order_type!r}")

    side = "BUY" if order.side == OrderSide.BUY else "SELL"
    payload = {
        "symbol": order.symbol,
        "side": side,
        "quantity": str(order.quantity),
    }

    if order.price > 0:
        payload["order_type"] = "LIMIT"
        payload["price"] = str(order.price)
    else:
        payload["order_type"] = "MARKET"

    if order.order_type == ORDER_TYPE_LOC:
        if order.price <= 0:
            raise ValueError("Toss LOC order requires a positive limit price.")
        payload["order_type"] = "LIMIT"
        payload["time_in_force"] = "CLS"

    return payload


def place_order(order: StrategyOrder) -> Tuple[bool, str]:
    """Place a single stock order through Toss Invest."""
    try:
        payload = _order_payload(order)
        access_token = load_access_token()
        if order.side == OrderSide.BUY and _is_buy_warning_guard_enabled():
            warning_reason = _check_buy_warnings(order.symbol, access_token)
            if warning_reason is not None:
                logging.warning(
                    "[Toss] Skipping BUY order for %s: %s",
                    order.symbol,
                    warning_reason,
                )
                return False, warning_reason
        account_seq = get_default_account_seq(access_token)
        create_order(
            account_seq=account_seq,
            access_token=access_token,
            client_order_id=order.correlation_id,
            **payload,
        )
        return True, "Success"
    except Exception as exc:
        logging.error("[Toss] Strategy order failed for %s: %s", order.symbol, exc)
        return False, str(exc)
