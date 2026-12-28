# -*- coding: utf-8 -*-
"""Strategy-specific execution runners and durable order submission helpers."""

import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from application.execution_recovery_service import (
    has_ambiguous_order,
    mark_ambiguous_order_error,
    restore_history_orders,
)
from application.order_report_service import OrderReportService
from application.order_submission_service import DurableOrderSubmissionService
from application.strategy_execution_lifecycle import (
    active_targets,
    begin_strategy_execution,
    history_for_date,
    target_order_enabled,
)
from application.strategy_history_repository import (
    build_merged_history_entries,
    build_order_history_entry,
    build_strategy_history_data,
    save_strategy,
)
from application.strategy_run_service import StrategyHistoryService
from domain.strategy import raoeo, rebalancing, value_averaging
from domain.strategy.base import StrategyOrder, StrategyStatus
from domain.strategy.pricing import resolve_current_price


def build_base_report(today_str: str, market_status: Dict[str, Any]) -> Dict[str, Any]:
    """Create base report structure used by all strategies."""
    return {
        "date": today_str,
        "status": None,
        "market_status": market_status,
        "orders": [],
        "succeeded_orders": [],
        "pending_orders": [],
        "execution_results": [],
        "info": {},
        "error": None,
    }


def execution_status(
    orders: List[StrategyOrder],
    results: List[Dict[str, Any]],
) -> StrategyStatus:
    success_count = sum(1 for result in results if result["success"])
    if success_count == len(orders):
        return StrategyStatus.EXECUTED
    return StrategyStatus.PARTIAL


def apply_execution_results(
    report: Dict[str, Any],
    orders: List[StrategyOrder],
    results: List[Dict[str, Any]],
) -> None:
    """Store execution results and derive report status/order buckets."""
    report["execution_results"] = results
    report["status"] = execution_status(orders, results)
    report["succeeded_orders"] = [
        result["order"] for result in results if result["success"]
    ]
    report["pending_orders"] = [
        result["order"] for result in results if not result["success"]
    ]


def persist_submission_intent(
    *,
    today_str: str,
    strategy_key: str,
    report: Dict[str, Any],
    history_service: StrategyHistoryService,
    extra_fields: Optional[Dict[str, Any]] = None,
    orders_to_submit: Optional[List[StrategyOrder]] = None,
    succeeded_orders: Optional[List[StrategyOrder]] = None,
) -> None:
    """Durably block retries before sending any order to a broker."""
    orders_to_submit = orders_to_submit or report.get("orders", [])

    intent_data = build_strategy_history_data(
        report,
        strategy_key,
        extra_fields=extra_fields,
    )
    intent_data["status"] = StrategyStatus.PARTIAL.value
    intent_data["orders"] = [
        build_order_history_entry(order, True, "Success")
        for order in succeeded_orders or []
    ] + [
        build_order_history_entry(
            order,
            False,
            "Submission started; reconcile before retrying.",
            ambiguous=True,
        )
        for order in orders_to_submit
    ]
    save_strategy(history_service, today_str, strategy_key, intent_data)


def submit_strategy_orders(
    *,
    report: Dict[str, Any],
    strategy_key: str,
    today_str: str,
    orders: List[StrategyOrder],
    history_service: StrategyHistoryService,
    order_report_service: OrderReportService,
    extra_fields: Optional[Dict[str, Any]] = None,
    succeeded_orders: Optional[List[StrategyOrder]] = None,
    sell_first: bool = False,
    sell_wait_seconds: int = 0,
) -> List[Dict[str, Any]]:
    """Submit orders through the single durable strategy submission boundary."""
    preserved_orders = succeeded_orders or []

    def persist_intent(submission_orders: List[StrategyOrder]) -> None:
        persist_submission_intent(
            today_str=today_str,
            strategy_key=strategy_key,
            report=report,
            history_service=history_service,
            extra_fields=extra_fields,
            orders_to_submit=submission_orders,
            succeeded_orders=preserved_orders,
        )

    def persist_order_result(result: Dict[str, Any]) -> None:
        if not result.get("broker_order_id"):
            return
        updater = getattr(history_service, "update_order_submission", None)
        if updater is None:
            return
        entry = build_order_history_entry(
            result["order"],
            result["success"],
            result["message"],
            ambiguous=result.get("ambiguous", False),
        )
        updater(today_str, strategy_key, entry)

    def persist_outcome(results: List[Dict[str, Any]]) -> None:
        apply_execution_results(report, orders, results)
        save_data = build_strategy_history_data(
            report,
            strategy_key,
            extra_fields=extra_fields,
        )
        if preserved_orders:
            report["succeeded_orders"] = preserved_orders + report["succeeded_orders"]
            report["orders"] = preserved_orders + orders
            save_data["orders"] = build_merged_history_entries(
                preserved_orders,
                results,
            )
        save_strategy(history_service, today_str, strategy_key, save_data)

    return DurableOrderSubmissionService(order_report_service).submit(
        orders,
        persist_intent=persist_intent,
        persist_outcome=persist_outcome,
        persist_order_result=persist_order_result,
        sell_first=sell_first,
        sell_wait_seconds=sell_wait_seconds,
    )


def retry_failed_history_orders(
    report: Dict[str, Any],
    strategy_key: str,
    today_str: str,
    succeeded: List[StrategyOrder],
    failed: List[StrategyOrder],
    extra_fields: Optional[Dict[str, Any]] = None,
    sell_first: bool = False,
    sell_wait_seconds: int = 0,
    *,
    order_report_service: OrderReportService,
    history_service: StrategyHistoryService,
) -> None:
    report["orders"] = succeeded + failed
    submit_strategy_orders(
        report=report,
        strategy_key=strategy_key,
        today_str=today_str,
        orders=failed,
        history_service=history_service,
        order_report_service=order_report_service,
        extra_fields=extra_fields,
        succeeded_orders=succeeded,
        sell_first=sell_first,
        sell_wait_seconds=sell_wait_seconds,
    )


def handle_raoeo_history(
    report: Dict[str, Any],
    raoeo_hist: Dict[str, Any],
    execute: bool,
    market_status: Dict[str, Any],
    today_str: str,
    order_report_service: OrderReportService,
    history_service: StrategyHistoryService,
) -> None:
    logging.info(f"RAOEO: Found today's history at {raoeo_hist.get('time', '?')}")
    succeeded, failed = restore_history_orders(report, raoeo_hist)

    if has_ambiguous_order(raoeo_hist):
        mark_ambiguous_order_error(report)
        return

    if not failed:
        report["status"] = StrategyStatus.EXECUTED
        logging.info("RAOEO: All orders from history were successful.")
        return

    if not execute:
        report["status"] = StrategyStatus.PARTIAL
        return

    if not market_status["is_market_open"]:
        report["status"] = StrategyStatus.NON_MARKET_TIME
        return

    logging.info(f"RAOEO: Re-executing {len(failed)} failed orders.")
    retry_failed_history_orders(
        report,
        "raoeo",
        today_str,
        succeeded,
        failed,
        sell_first=True,
        sell_wait_seconds=5,
        order_report_service=order_report_service,
        history_service=history_service,
    )


def handle_va_history(
    report: Dict[str, Any],
    va_hist: Dict[str, Any],
    execute: bool,
    market_status: Dict[str, Any],
    today_str: str,
    order_report_service: OrderReportService,
    history_service: StrategyHistoryService,
) -> None:
    logging.info(f"VA: Found today's history at {va_hist.get('time', '?')}")
    succeeded, failed = restore_history_orders(report, va_hist)
    report["info"]["targets_context"] = va_hist.get("targets_context", {})

    if has_ambiguous_order(va_hist):
        mark_ambiguous_order_error(report)
        return

    if not failed:
        hist_status = va_hist.get("status")
        try:
            report["status"] = StrategyStatus(hist_status)
        except ValueError:
            report["status"] = StrategyStatus.EXECUTED
        return

    if not execute:
        report["status"] = StrategyStatus.PARTIAL
        return

    if not market_status["is_market_open"]:
        report["status"] = StrategyStatus.NON_MARKET_TIME
        return

    retry_failed_history_orders(
        report,
        "va",
        today_str,
        succeeded,
        failed,
        extra_fields={
            "targets_context": va_hist.get("targets_context", {}),
        },
        order_report_service=order_report_service,
        history_service=history_service,
    )


def handle_rebalancing_history(report: Dict[str, Any], reb_hist: Dict[str, Any]) -> None:
    logging.info(f"[Rebalancing] Found today's history at {reb_hist.get('time', '?')}")
    _, failed = restore_history_orders(report, reb_hist)
    report["info"]["context"] = reb_hist.get("context", {})

    if has_ambiguous_order(reb_hist):
        mark_ambiguous_order_error(report)
        return

    if not failed:
        report["status"] = StrategyStatus.ALREADY_DONE
    else:
        report["status"] = StrategyStatus.PARTIAL


def calculate_raoeo_reserved_cash(strategy_config: Dict[str, Any]) -> float:
    raoeo_conf = strategy_config.get("raoeo", {}).get("targets", {})
    reserved_cash = 0.0

    for target_config in raoeo_conf.values():
        if not target_order_enabled(target_config, "buy"):
            continue
        seed = float(target_config.get("seed", 0))
        duration = int(target_config.get("duration", 1))
        if duration > 0 and seed > 0:
            reserved_cash += seed / duration

    return reserved_cash


def rebalancing_reference_asset(
    reb_conf: Dict[str, Any],
    holdings: Dict[str, Any],
    prices: Dict[str, float],
) -> Tuple[Any, float]:
    reference_asset = reb_conf.get("assets", [{}])[0].get("ticker")
    reference_holding = holdings.get(reference_asset, {}) if reference_asset else {}
    reference_price = (
        resolve_current_price(reference_asset, reference_holding, prices)
        if reference_asset
        else 0.0
    )
    return reference_asset, reference_price


def rebalancing_history_context(calc_info: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "seed": calc_info.get("seed"),
        "orderable_usd": calc_info.get("orderable_usd"),
        "total_available": calc_info.get("total_available"),
        "scale_factor": calc_info.get("scale_factor"),
        "asset_status": calc_info.get("asset_status", {}),
    }


def get_cached_orderable_usd(
    *,
    get_orderable_usd: Callable[[str, float], float],
    orderable_usd_cache: Dict[str, float],
    symbol: str,
    order_price: float,
    cache_key: str = "",
) -> float:
    if not cache_key:
        return get_orderable_usd(symbol, order_price)
    if cache_key not in orderable_usd_cache:
        orderable_usd_cache.clear()
        orderable_usd_cache[cache_key] = get_orderable_usd(symbol, order_price)
    return orderable_usd_cache[cache_key]


def run_raoeo_strategy(
    *,
    today_str: str,
    load_strategy_config: Callable[[], Dict[str, Any]],
    get_market_status: Callable[[str], Dict[str, Any]],
    history_service: StrategyHistoryService,
    order_report_service: OrderReportService,
    get_market_data: Callable[..., Tuple[Dict[str, Any], Dict[str, float]]],
    execute: bool = False,
) -> Dict[str, Any]:
    """Run RAOEO strategy with unified 6-step flow."""
    session = begin_strategy_execution(
        today=today_str,
        get_market_status=get_market_status,
        build_report=build_base_report,
        history_service=history_service,
        order_report_service=order_report_service,
    )
    market_status = session.market_status
    report = session.report

    try:
        strategy_config = load_strategy_config()
        raoeo_section = strategy_config.get("raoeo", {})

        if not raoeo_section.get("enabled", True):
            report["status"] = StrategyStatus.DISABLED
            return report

        enabled_targets = active_targets(strategy_config, "raoeo")

        if not enabled_targets:
            report["status"] = StrategyStatus.DISABLED
            return report

        hist_data = history_service.load_history()
        today_entry = history_for_date(hist_data, today_str)
        raoeo_hist = today_entry.get("raoeo") if today_entry else None

        if raoeo_hist and raoeo_hist.get("orders"):
            handle_raoeo_history(
                report,
                raoeo_hist,
                execute,
                market_status,
                today_str,
                order_report_service=order_report_service,
                history_service=history_service,
            )
            return report

        if not market_status["is_market_open"]:
            report["status"] = StrategyStatus.NON_MARKET_TIME
            return report

        holdings, prices = get_market_data(force_refresh=True)
        report["info"]["holdings"] = holdings
        report["info"]["current_prices"] = prices

        orders, calc_info = raoeo.calculate_orders(
            targets_config=enabled_targets,
            portfolio=holdings,
            current_prices=prices,
            history_data=hist_data,
            today_date=today_str,
        )
        report["orders"] = orders
        report["pending_orders"] = orders
        report["info"].update(calc_info)

        if not orders:
            report["status"] = StrategyStatus.SKIPPED
            if execute and report["info"].get("skipped_buy_budgets"):
                save_data = build_strategy_history_data(report, "raoeo")
                save_strategy(history_service, today_str, "raoeo", save_data)
            return report

        if not execute:
            report["status"] = (
                StrategyStatus.NON_MARKET_TIME
                if not market_status["is_market_open"]
                else StrategyStatus.SKIPPED
            )
            return report

        if not market_status["is_market_open"]:
            report["status"] = StrategyStatus.NON_MARKET_TIME
            return report

        submit_strategy_orders(
            report=report,
            strategy_key="raoeo",
            today_str=today_str,
            orders=orders,
            history_service=history_service,
            order_report_service=order_report_service,
            sell_first=True,
            sell_wait_seconds=5,
        )

    except requests.exceptions.Timeout as e:
        logging.error(f"[API Timeout] RAOEO Service Timeout Error: {e}", exc_info=True)
        report["status"] = StrategyStatus.ERROR
        report["error"] = "API Timeout"
    except Exception as e:
        logging.error(f"RAOEO Service Error: {e}", exc_info=True)
        report["status"] = StrategyStatus.ERROR
        report["error"] = str(e)

    return report


def run_va_strategy(
    *,
    today_str: str,
    load_strategy_config: Callable[[], Dict[str, Any]],
    get_market_status: Callable[[str], Dict[str, Any]],
    history_service: StrategyHistoryService,
    order_report_service: OrderReportService,
    get_market_data: Callable[..., Tuple[Dict[str, Any], Dict[str, float]]],
    execute: bool = False,
    market_snapshot: Optional[Tuple[Dict[str, Any], Dict[str, float]]] = None,
) -> Dict[str, Any]:
    """Run Value Averaging strategy with unified 6-step flow."""
    session = begin_strategy_execution(
        today=today_str,
        get_market_status=get_market_status,
        build_report=build_base_report,
        history_service=history_service,
        order_report_service=order_report_service,
    )
    market_status = session.market_status
    report = session.report

    try:
        strategy_config = load_strategy_config()
        va_section = strategy_config.get("value_averaging", {})

        if not va_section.get("enabled", True):
            report["status"] = StrategyStatus.DISABLED
            return report

        enabled_targets = active_targets(strategy_config, "value_averaging")

        if not enabled_targets:
            report["status"] = StrategyStatus.DISABLED
            return report

        hist_data = history_service.load_history()
        today_entry = history_for_date(hist_data, today_str)
        va_hist = today_entry.get("va") if today_entry else None

        if va_hist:
            handle_va_history(
                report,
                va_hist,
                execute,
                market_status,
                today_str,
                order_report_service=order_report_service,
                history_service=history_service,
            )
            return report

        if not market_status["is_market_open"]:
            report["status"] = StrategyStatus.NON_MARKET_TIME
            return report

        if market_snapshot is not None:
            holdings, prices = market_snapshot
        else:
            holdings, prices = get_market_data(force_refresh=True)

        orders, context_map = value_averaging.calculate_orders(
            targets_config=enabled_targets,
            portfolio=holdings,
            current_prices=prices,
            history_data=hist_data,
            today_date=today_str,
        )

        targets_context = {
            t: {"day_count": ctx.get("day_count", 0)} for t, ctx in context_map.items()
        }
        report["orders"] = orders
        report["pending_orders"] = orders
        report["info"]["targets_context"] = targets_context
        report["info"]["context_map"] = context_map

        if not orders:
            report["status"] = StrategyStatus.SKIPPED
            if execute:
                save_data = build_strategy_history_data(
                    report,
                    "va",
                    extra_fields={"targets_context": targets_context},
                )
                save_strategy(history_service, today_str, "va", save_data)
            return report

        if not execute:
            report["status"] = (
                StrategyStatus.NON_MARKET_TIME
                if not market_status["is_market_open"]
                else StrategyStatus.SKIPPED
            )
            return report

        if not market_status["is_market_open"]:
            report["status"] = StrategyStatus.NON_MARKET_TIME
            return report

        submit_strategy_orders(
            report=report,
            strategy_key="va",
            today_str=today_str,
            orders=orders,
            history_service=history_service,
            order_report_service=order_report_service,
            extra_fields={"targets_context": targets_context},
        )

    except requests.exceptions.Timeout as e:
        logging.error(f"[API Timeout] VA Service Timeout Error: {e}", exc_info=True)
        report["status"] = StrategyStatus.ERROR
        report["error"] = "API Timeout"
    except Exception as e:
        logging.error(f"VA Service Error: {e}", exc_info=True)
        report["status"] = StrategyStatus.ERROR
        report["error"] = str(e)

    return report


def run_rebalancing_strategy(
    *,
    today_str: str,
    load_strategy_config: Callable[[], Dict[str, Any]],
    get_market_status: Callable[[str], Dict[str, Any]],
    history_service: StrategyHistoryService,
    order_report_service: OrderReportService,
    get_market_data: Callable[..., Tuple[Dict[str, Any], Dict[str, float]]],
    get_orderable_usd: Callable[[str, float], float],
    orderable_usd_cache: Dict[str, float],
    execute: bool = False,
    orderable_cache_key: str = "",
    get_orderable_usd_port: Optional[Callable[[str, float], float]] = None,
) -> Dict[str, Any]:
    """Run Rebalancing strategy with unified 6-step flow."""
    session = begin_strategy_execution(
        today=today_str,
        get_market_status=get_market_status,
        build_report=build_base_report,
        history_service=history_service,
        order_report_service=order_report_service,
    )
    market_status = session.market_status
    report = session.report

    try:
        strategy_config = load_strategy_config()
        reb_conf = strategy_config.get("rebalancing", {})

        if not reb_conf.get("enabled", False):
            report["status"] = StrategyStatus.DISABLED
            return report

        hist_data = history_service.load_history()
        today_entry = history_for_date(hist_data, today_str)
        reb_hist = today_entry.get("rebalancing") if today_entry else None

        if reb_hist and reb_hist.get("orders"):
            handle_rebalancing_history(report, reb_hist)
            return report

        if not market_status["is_market_open"]:
            report["status"] = StrategyStatus.NON_MARKET_TIME
            return report

        holdings, prices = get_market_data(force_refresh=True)

        raoeo_daily_total = calculate_raoeo_reserved_cash(strategy_config)
        reference_asset, reference_price = rebalancing_reference_asset(
            reb_conf,
            holdings,
            prices,
        )
        orderable_usd = (
            (
                get_cached_orderable_usd(
                    get_orderable_usd=get_orderable_usd,
                    orderable_usd_cache=orderable_usd_cache,
                    symbol=reference_asset,
                    order_price=reference_price,
                    cache_key=orderable_cache_key,
                )
                if get_orderable_usd_port is None
                else get_orderable_usd_port(reference_asset, reference_price)
            )
            if reference_asset and reference_price > 0
            else 0.0
        )

        orders, calc_info = rebalancing.calculate_orders(
            config=reb_conf,
            portfolio=holdings,
            current_prices=prices,
            orderable_usd=orderable_usd,
            reserved_cash=raoeo_daily_total,
        )

        report["orders"] = orders
        report["pending_orders"] = orders
        report["info"].update(calc_info)

        if not orders:
            report["status"] = StrategyStatus.SKIPPED
            return report

        if not execute:
            report["status"] = StrategyStatus.SKIPPED
            return report

        history_context = rebalancing_history_context(calc_info)
        submit_strategy_orders(
            report=report,
            strategy_key="rebalancing",
            today_str=today_str,
            orders=orders,
            history_service=history_service,
            order_report_service=order_report_service,
            extra_fields={"context": history_context},
            sell_first=True,
            sell_wait_seconds=60,
        )

    except requests.exceptions.Timeout as e:
        logging.error(f"[API Timeout] Rebalancing Service Timeout Error: {e}", exc_info=True)
        report["status"] = StrategyStatus.ERROR
        report["error"] = "API Timeout"
    except Exception as e:
        logging.error(f"Rebalancing Service Error: {e}", exc_info=True)
        report["status"] = StrategyStatus.ERROR
        report["error"] = str(e)

    return report
