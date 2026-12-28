# -*- coding: utf-8 -*-
"""Application orchestration for manual RAOEO cash-ticker funding."""

import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from application.order_submission_service import DurableOrderSubmissionService
from application.strategy_history_repository import (
    build_cash_funding_history_entry,
)
from application.strategy_history_repository import (
    save_cash_funding_result as persist_cash_funding_result,
)
from application.strategy_run_service import StrategyHistoryService
from domain.strategy import raoeo
from domain.strategy.base import OrderSide, StrategyOrder


def report_orderable_usd(
    strategy_broker_name: Callable[[], str],
    report_info: Dict[str, Any],
) -> Optional[float]:
    """Reuse Toss USD cash buying power already present in a RAOEO report."""
    if strategy_broker_name() != "toss":
        return None
    usd_cash = report_info.get("holdings", {}).get("USD cash", {})
    if usd_cash.get("type") != "CASH":
        return None
    try:
        return float(usd_cash.get("qty", 0.0))
    except (TypeError, ValueError):
        return None


def prepare_cash_funding(
    *,
    raoeo_report: Optional[Dict[str, Any]],
    run_raoeo_preview: Callable[[], Dict[str, Any]],
    get_market_data: Callable[..., Tuple[Dict[str, Any], Dict[str, float]]],
    strategy_broker_name: Callable[[], str],
    get_orderable_usd: Callable[[str, float], float],
    load_strategy_config: Callable[[], Dict[str, Any]],
) -> Tuple[Any, Dict[str, Any]]:
    """Calculate a manual cash-ticker sale order for pending RAOEO buys."""
    if raoeo_report is None:
        raoeo_report = run_raoeo_preview()

    pending_orders = raoeo_report.get("pending_orders", [])
    reference_buy = next(
        (order for order in pending_orders if order.side == OrderSide.BUY),
        None,
    )
    report_info = raoeo_report.get("info", {})
    holdings = report_info.get("holdings")
    prices = report_info.get("current_prices", {})
    if holdings is None:
        holdings, prices = get_market_data(
            force_refresh=True,
            include_cash_ticker=True,
        )

    orderable_usd = report_orderable_usd(strategy_broker_name, report_info)
    if orderable_usd is None:
        orderable_usd = (
            get_orderable_usd(reference_buy.symbol, reference_buy.price)
            if reference_buy
            else 0.0
        )
    return raoeo.calculate_cash_funding_order(
        orders=pending_orders,
        portfolio=holdings,
        current_prices=prices,
        cash_ticker=load_strategy_config().get("cash_ticker", ""),
        orderable_usd=orderable_usd,
    )


def execute_cash_funding(
    *,
    order: StrategyOrder,
    info: Dict[str, Any],
    today_str: str,
    history_service: StrategyHistoryService,
    order_submission_service: DurableOrderSubmissionService,
    sleep: Callable[[float], None],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Submit a prepared cash-funding order through the durable submission boundary."""

    def persist_intent(submission_orders: List[StrategyOrder]) -> None:
        submitted_order = submission_orders[0]
        persist_cash_funding_result(
            history_service,
            today_str,
            {
                "order": submitted_order,
                "success": False,
                "message": "Submission started; reconcile before retrying.",
                "ambiguous": True,
            },
        )

    def persist_order_result(result: Dict[str, Any]) -> None:
        if not result.get("broker_order_id"):
            return
        updater = getattr(history_service, "update_order_submission", None)
        if updater is None:
            return
        updater(
            today_str,
            "raoeo",
            build_cash_funding_history_entry(result),
            is_cash_funding=True,
        )

    results = order_submission_service.submit(
        [order],
        persist_intent=persist_intent,
        persist_order_result=persist_order_result,
    )
    result = results[0]
    success, message = result["success"], result["message"]
    funding_result = {
        "order": order,
        "success": success,
        "message": message,
        "ambiguous": message.startswith("[AMBIGUOUS]"),
    }
    if success:
        logging.info("Cash funding sale accepted. Waiting 5s before strategy execution...")
        sleep(5)
    return funding_result, info


def save_cash_funding_result(
    *,
    history_service: StrategyHistoryService,
    today_str: str,
    result: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Store a manual cash-funding result without turning it into a retry order."""
    order = result.get("order") if result else None
    if order is None:
        return []
    return persist_cash_funding_result(history_service, today_str, result)
