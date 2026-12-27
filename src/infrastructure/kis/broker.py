# -*- coding: utf-8 -*-
"""KIS adapter for strategy trading operations."""

import logging
from typing import Tuple

import requests

from domain.strategy.base import OrderSide, StrategyOrder
from domain.strategy.constants import ORDER_TYPE_LIMIT, ORDER_TYPE_LOC
from infrastructure import trading_configuration as trading_config
from infrastructure.kis.constants import (
    EXCHANGE_CODE_MAP,
    ORDER_TYPE_US_LIMIT,
    ORDER_TYPE_US_LOC,
)

ka = None
inquire_psamount = None
order_overseas_stock = None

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
    if not trading_config.is_kis_rest_api_enabled():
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
    if not trading_config.is_kis_rest_api_enabled():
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
