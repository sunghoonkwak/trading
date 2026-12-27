# -*- coding: utf-8 -*-
"""
Strategy execution application service.

This module owns StrategyExecutionRuntime, StrategyRunContext, history date
normalization, and compatibility entry points while delegating concrete
strategy execution and manual cash funding to dedicated modules.
"""
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from application import strategy_cash_funding, strategy_runners
from application.order_report_service import OrderReportService
from application.order_submission_service import DurableOrderSubmissionService
from application.strategy_history_repository import (
    save_cash_funding_result as _save_cash_funding_result,
)
from application.strategy_history_repository import (
    save_strategy,
)
from application.strategy_run_service import (
    StrategyHistoryService,
    StrategyMarketDataService,
    StrategyRunService,
)
from application.strategy_runners import (
    calculate_raoeo_reserved_cash as _calculate_raoeo_reserved_cash,
)
from application.strategy_runners import (
    handle_raoeo_history as _handle_raoeo_history,
)
from application.strategy_runners import (
    retry_failed_history_orders as _retry_failed_history_orders,
)
from domain.strategy import raoeo, rebalancing, value_averaging
from domain.strategy.base import StrategyOrder
from domain.strategy.constants import (
    STRATEGY_HISTORY_COMPACT_DATE_RE,
    STRATEGY_HISTORY_DATE_RE,
    TZ_ET,
)
from domain.strategy.pricing import resolve_current_price

__all__ = [
    "StrategyExecutionDependencies",
    "StrategyExecutionRuntime",
    "StrategyRunContext",
    "OrderReportService",
    "StrategyHistoryService",
    "configure_strategy_execution",
    "get_market_data",
    "normalize_strategy_history_date",
    "clear_strategy_history_for_date",
    "prepare_raoeo_cash_funding",
    "execute_raoeo_cash_funding",
    "save_raoeo_cash_funding_result",
    "run_raoeo_strategy",
    "run_va_strategy",
    "run_strategy_suite",
    "run_rebalancing_strategy",
    "raoeo",
    "value_averaging",
    "rebalancing",
    "_handle_raoeo_history",
    "_retry_failed_history_orders",
    "_calculate_raoeo_reserved_cash",
]


@dataclass(frozen=True)
class StrategyExecutionDependencies:
    """Infrastructure collaborators supplied by the composition root."""

    load_strategy_config: Callable[[], Dict[str, Any]]
    load_history: Callable[[], List[Dict[str, Any]]]
    save_history: Callable[[List[Dict[str, Any]]], bool]
    fetch_prices: Callable[[List[str]], Dict[str, float]]
    strategy_broker_name: Callable[[], str]
    get_orderable_usd: Callable[[str, float], float]
    execute_order: Callable[[StrategyOrder], Tuple[bool, str]]
    portfolio_reader_factory: Callable[[], Any]
    get_market_status: Callable[[str], Dict[str, Any]]
    orderable_usd_cache: Dict[str, float] = field(default_factory=dict)
    history_broker_name: str | None = None


class StrategyExecutionRuntime:
    """Instance-owned collaborators for one configured strategy execution."""

    def __init__(self, dependencies: StrategyExecutionDependencies) -> None:
        self.dependencies = dependencies
        self._execution_lock = _strategy_execution_lock

    def market_data_service(self) -> StrategyMarketDataService:
        reader = self.dependencies.portfolio_reader_factory()
        return StrategyMarketDataService(
            load_portfolio=reader.get_portfolio_data,
            load_strategy_config=self.dependencies.load_strategy_config,
            fetch_prices=self.dependencies.fetch_prices,
            resolve_price=resolve_current_price,
            strategy_broker_name=self.dependencies.strategy_broker_name,
        )

    def order_report_service(self) -> OrderReportService:
        return OrderReportService(
            execute_order=self.dependencies.execute_order,
            sleep=time.sleep,
        )

    def order_submission_service(self) -> DurableOrderSubmissionService:
        return DurableOrderSubmissionService(self.order_report_service())

    def history_service(self) -> StrategyHistoryService:
        return _history_service_for(self.dependencies)

    def strategy_run_service(self) -> StrategyRunService:
        """Expose this runtime's execution entry points without global lookup."""
        return StrategyRunService(
            run_raoeo=self.run_raoeo,
            run_value_averaging=self.run_value_averaging,
            run_rebalancing=self.run_rebalancing,
            run_suite=self.run_suite,
        )

    def run_raoeo(self, *, execute: bool = False, **kwargs: Any) -> Dict[str, Any]:
        with self._execution_lock:
            run_context = kwargs.get("context") or self._build_run_context()
            return strategy_runners.run_raoeo_strategy(
                today_str=datetime.now(TZ_ET).strftime("%Y-%m-%d"),
                load_strategy_config=self.dependencies.load_strategy_config,
                get_market_status=self.dependencies.get_market_status,
                history_service=self.history_service(),
                order_report_service=self.order_report_service(),
                get_market_data=run_context.get_market_data,
                execute=execute,
            )

    def run_value_averaging(
        self, *, execute: bool = False, **kwargs: Any
    ) -> Dict[str, Any]:
        with self._execution_lock:
            run_context = kwargs.get("context") or self._build_run_context()
            return strategy_runners.run_va_strategy(
                today_str=datetime.now(TZ_ET).strftime("%Y-%m-%d"),
                load_strategy_config=self.dependencies.load_strategy_config,
                get_market_status=self.dependencies.get_market_status,
                history_service=self.history_service(),
                order_report_service=self.order_report_service(),
                get_market_data=run_context.get_market_data,
                execute=execute,
                market_snapshot=kwargs.get("market_snapshot"),
            )

    def run_rebalancing(
        self, *, execute: bool = False, **kwargs: Any
    ) -> Dict[str, Any]:
        with self._execution_lock:
            market_data_service = kwargs.get("market_data_service")
            get_market_data = (
                market_data_service.get_market_data
                if market_data_service is not None
                else lambda **data_kwargs: self.market_data_service().get_market_data(
                    **data_kwargs
                )
            )
            return strategy_runners.run_rebalancing_strategy(
                today_str=datetime.now(TZ_ET).strftime("%Y-%m-%d"),
                load_strategy_config=self.dependencies.load_strategy_config,
                get_market_status=self.dependencies.get_market_status,
                history_service=self.history_service(),
                order_report_service=self.order_report_service(),
                get_market_data=get_market_data,
                get_orderable_usd=self.dependencies.get_orderable_usd,
                orderable_usd_cache=self.dependencies.orderable_usd_cache,
                execute=execute,
                orderable_cache_key=kwargs.get("orderable_cache_key", ""),
                get_orderable_usd_port=kwargs.get("get_orderable_usd_port"),
            )

    def run_suite(
        self,
        *,
        execute: bool = False,
        context: Optional["StrategyRunContext"] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        with self._execution_lock:
            context = context or self._build_run_context()
            return (
                self.run_raoeo(execute=execute, context=context),
                self.run_value_averaging(execute=execute, context=context),
            )

    def clear_history(self, target_date: str = "") -> Dict[str, Any]:
        with self._execution_lock:
            target_date = normalize_strategy_history_date(target_date)
            return self.history_service().clear_date(target_date)

    def prepare_cash_funding(
        self,
        raoeo_report: Optional[Dict[str, Any]] = None,
        context: Optional["StrategyRunContext"] = None,
    ) -> Tuple[Any, Dict[str, Any]]:
        run_context = context or self._build_run_context()
        return strategy_cash_funding.prepare_cash_funding(
            raoeo_report=raoeo_report,
            run_raoeo_preview=lambda: self.run_raoeo(execute=False),
            get_market_data=run_context.get_market_data,
            strategy_broker_name=self.dependencies.strategy_broker_name,
            get_orderable_usd=self.dependencies.get_orderable_usd,
            load_strategy_config=self.dependencies.load_strategy_config,
        )

    def execute_cash_funding(
        self,
        raoeo_report: Optional[Dict[str, Any]] = None,
        context: Optional["StrategyRunContext"] = None,
    ) -> Tuple[Any, Dict[str, Any]]:
        order, info = self.prepare_cash_funding(raoeo_report, context=context)
        if not info.get("required") or order is None:
            return None, info

        with self._execution_lock:
            return strategy_cash_funding.execute_cash_funding(
                order=order,
                info=info,
                today_str=datetime.now(TZ_ET).strftime("%Y-%m-%d"),
                history_service=self.history_service(),
                order_submission_service=self.order_submission_service(),
                sleep=time.sleep,
            )

    def save_cash_funding_result(
        self, today_str: str, result: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        with self._execution_lock:
            return strategy_cash_funding.save_cash_funding_result(
                history_service=self.history_service(),
                today_str=today_str,
                result=result,
            )

    def _build_run_context(self) -> "StrategyRunContext":
        return StrategyRunContext(
            get_market_data=lambda **kwargs: self.market_data_service().get_market_data(
                **kwargs
            ),
            load_strategy_config=self.dependencies.load_strategy_config,
            fetch_prices=self.dependencies.fetch_prices,
        )


_dependencies: Optional[StrategyExecutionDependencies] = None
_strategy_execution_lock = threading.RLock()


def configure_strategy_execution(dependencies: StrategyExecutionDependencies) -> None:
    """Configure the application service from the runtime composition root."""
    global _dependencies
    _dependencies = dependencies


def _require_dependencies() -> StrategyExecutionDependencies:
    if _dependencies is None:
        raise RuntimeError("Strategy execution dependencies are not configured.")
    return _dependencies


def _legacy_runtime() -> StrategyExecutionRuntime:
    """Adapt legacy module entry points to the instance-owned runtime."""
    return StrategyExecutionRuntime(
        replace(_require_dependencies(), load_history=_load_history)
    )


def _history_service_for(
    dependencies: StrategyExecutionDependencies,
) -> StrategyHistoryService:
    return StrategyHistoryService(
        load=dependencies.load_history,
        save=dependencies.save_history,
        broker_name=dependencies.history_broker_name,
    )


class StrategyRunContext:
    """Share expensive market data across one strategy execution bundle."""

    def __init__(
        self,
        *,
        get_market_data: Callable[..., Tuple[Dict[str, Any], Dict[str, float]]],
        load_strategy_config: Callable[[], Dict[str, Any]],
        fetch_prices: Callable[[List[str]], Dict[str, float]],
    ):
        self._market_snapshot: Optional[Tuple[Dict[str, Any], Dict[str, float]]] = None
        self._get_market_data = get_market_data
        self._load_strategy_config = load_strategy_config
        self._fetch_prices = fetch_prices

    def get_market_data(
        self,
        force_refresh: bool = True,
        include_cash_ticker: bool = False,
    ) -> Tuple[Dict[str, Any], Dict[str, float]]:
        if self._market_snapshot is None:
            if include_cash_ticker:
                self._market_snapshot = self._get_market_data(
                    force_refresh=force_refresh,
                    include_cash_ticker=True,
                )
            else:
                self._market_snapshot = self._get_market_data(
                    force_refresh=force_refresh,
                )
        elif include_cash_ticker:
            self._ensure_cash_ticker_price()
        return self._market_snapshot

    def _ensure_cash_ticker_price(self) -> None:
        if self._market_snapshot is None:
            return

        strategy_config = self._load_strategy_config()
        cash_ticker = strategy_config.get("cash_ticker", "")
        if not cash_ticker:
            return

        holdings, prices = self._market_snapshot
        if prices.get(cash_ticker, 0.0) > 0:
            return

        holding_price = resolve_current_price(cash_ticker, holdings.get(cash_ticker, {}), {})
        if holding_price > 0:
            prices[cash_ticker] = holding_price
            return

        prices.update(self._fetch_prices([cash_ticker]))


def _build_strategy_run_context() -> StrategyRunContext:
    """Build one execution context from the configured application ports."""
    dependencies = _require_dependencies()
    return StrategyRunContext(
        get_market_data=get_market_data,
        load_strategy_config=dependencies.load_strategy_config,
        fetch_prices=dependencies.fetch_prices,
    )


def get_market_data(
    force_refresh: bool = False,
    include_cash_ticker: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, float]]:
    """
    Fetch current portfolio and prices for all configured strategy targets.
    Returns: (portfolio_holdings, current_prices_map)
    """
    return _legacy_runtime().market_data_service().get_market_data(
        force_refresh=force_refresh,
        include_cash_ticker=include_cash_ticker,
    )


def _load_history() -> list:
    """Load unified strategy history."""
    return _require_dependencies().load_history()


def normalize_strategy_history_date(raw: str = "") -> str:
    """Return a strategy history date string, defaulting to today in ET."""
    if not raw:
        return datetime.now(TZ_ET).strftime("%Y-%m-%d")

    raw = raw.strip()
    if STRATEGY_HISTORY_COMPACT_DATE_RE.match(raw):
        normalized = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    elif STRATEGY_HISTORY_DATE_RE.match(raw):
        normalized = raw
    else:
        raise ValueError("Date must be YYYY-MM-DD or YYYYMMDD.")

    try:
        datetime.strptime(normalized, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Date must be a valid calendar date.") from exc
    return normalized


def clear_strategy_history_for_date(target_date: str = "") -> Dict[str, Any]:
    """Remove the full strategy history entry for a date."""
    target_date = normalize_strategy_history_date(target_date)
    return _legacy_runtime().clear_history(target_date)


def _save_strategy_to_history(
    today_str: str,
    strategy_key: str,
    strategy_data: Dict[str, Any],
    history_service: Optional[StrategyHistoryService] = None,
) -> None:
    """Save a strategy's result to the unified history file."""
    service = history_service or StrategyHistoryService(
        load=_load_history,
        save=_require_dependencies().save_history,
    )
    save_strategy(service, today_str, strategy_key, strategy_data)


def prepare_raoeo_cash_funding(
    raoeo_report: Optional[Dict[str, Any]] = None,
    context: Optional[StrategyRunContext] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """Calculate a manual cash-ticker funding order for pending RAOEO buys."""
    return _legacy_runtime().prepare_cash_funding(
        raoeo_report,
        context=context or _build_strategy_run_context(),
    )


def execute_raoeo_cash_funding(
    raoeo_report: Optional[Dict[str, Any]] = None,
    context: Optional[StrategyRunContext] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """Compatibility entry point routed through the durable runtime flow."""
    return _legacy_runtime().execute_cash_funding(
        raoeo_report,
        context=context,
    )


def save_raoeo_cash_funding_result(
    today_str: str, result: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """Store a manual funding result without turning it into a retry order."""
    return _save_cash_funding_result(
        StrategyHistoryService(
            load=_load_history,
            save=_require_dependencies().save_history,
        ),
        today_str,
        result,
    )


def run_raoeo_strategy(
    execute: bool = False,
    context: Optional[StrategyRunContext] = None,
) -> Dict[str, Any]:
    """Compatibility entry point for callers not yet composed with a runtime."""
    return _legacy_runtime().run_raoeo(
        execute=execute,
        context=context or _build_strategy_run_context(),
    )


def run_va_strategy(
    execute: bool = False,
    market_snapshot: Optional[Tuple[Dict[str, Any], Dict[str, float]]] = None,
    context: Optional[StrategyRunContext] = None,
) -> Dict[str, Any]:
    """Compatibility entry point for callers not yet composed with a runtime."""
    return _legacy_runtime().run_value_averaging(
        execute=execute,
        market_snapshot=market_snapshot,
        context=context or _build_strategy_run_context(),
    )


def run_strategy_suite(
    execute: bool = False,
    context: Optional[StrategyRunContext] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Run RAOEO and Value Averaging with shared market data."""
    return _legacy_runtime().run_suite(
        execute=execute,
        context=context or _build_strategy_run_context(),
    )


def run_rebalancing_strategy(
    execute: bool = False,
    orderable_cache_key: str = "",
) -> Dict[str, Any]:
    """Compatibility entry point for callers not yet composed with a runtime."""
    return _legacy_runtime().run_rebalancing(
        execute=execute,
        orderable_cache_key=orderable_cache_key,
        market_data_service=_build_strategy_run_context(),
    )
