"""Coordinate isolated strategy runtimes for each configured broker."""

import threading
from typing import Any, Callable, Dict, Iterable, Protocol, Tuple

from application.strategy_run_service import StrategyRunService
from domain.strategy.base import StrategyStatus

_STATUS_PRIORITY = {
    StrategyStatus.ERROR.value: 8,
    StrategyStatus.PARTIAL.value: 7,
    StrategyStatus.EXECUTED.value: 6,
    StrategyStatus.SKIPPED.value: 5,
    StrategyStatus.ALREADY_DONE.value: 4,
    StrategyStatus.NON_MARKET_TIME.value: 3,
    StrategyStatus.HOLIDAY.value: 2,
    StrategyStatus.DISABLED.value: 1,
}


def _status_value(status: Any) -> Any:
    return status.value if isinstance(status, StrategyStatus) else status


def _aggregate_reports(reports: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    first = next(iter(reports.values()), {})
    statuses = [_status_value(report.get("status")) for report in reports.values()]
    status_value = max(statuses, key=lambda value: _STATUS_PRIORITY.get(value, 0), default=None)
    try:
        status = StrategyStatus(status_value)
    except (TypeError, ValueError):
        status = status_value
    errors = [
        f"{broker}: {report['error']}" for broker, report in reports.items() if report.get("error")
    ]

    def combined(field: str) -> list[Any]:
        return [item for report in reports.values() for item in report.get(field, [])]

    return {
        "date": first.get("date"),
        "status": status,
        "market_status": first.get("market_status", {}),
        "orders": combined("orders"),
        "succeeded_orders": combined("succeeded_orders"),
        "pending_orders": combined("pending_orders"),
        "execution_results": combined("execution_results"),
        "cash_funding_results": combined("cash_funding_results"),
        "info": {},
        "error": "; ".join(errors) if errors else None,
        "broker_reports": reports,
    }


class _StrategyRuntime(Protocol):
    def run_raoeo(self, *, execute: bool = False, **kwargs: Any) -> Dict[str, Any]: ...

    def run_value_averaging(
        self, *, execute: bool = False, **kwargs: Any
    ) -> Dict[str, Any]: ...

    def run_rebalancing(
        self, *, execute: bool = False, **kwargs: Any
    ) -> Dict[str, Any]: ...

    def run_suite(
        self, *, execute: bool = False
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]: ...

    def clear_history(self, target_date: str = "") -> Dict[str, Any]: ...

    def prepare_cash_funding(
        self, raoeo_report: Dict[str, Any] | None = None
    ) -> tuple[Any, Dict[str, Any]]: ...

    def execute_cash_funding(
        self, raoeo_report: Dict[str, Any] | None = None
    ) -> tuple[Any, Dict[str, Any]]: ...

    def save_cash_funding_result(
        self, today_str: str, result: Dict[str, Any]
    ) -> list[Dict[str, Any]]: ...


class MultiBrokerStrategyExecutionRuntime:
    """Run each broker in isolation and aggregate reports for existing interfaces."""

    def __init__(
        self,
        runtimes: Dict[str, _StrategyRuntime],
        configured_broker_names: Callable[[], Iterable[str]] | None = None,
    ) -> None:
        if not runtimes:
            raise ValueError("At least one strategy broker runtime is required.")
        self._runtimes = runtimes
        self._configured_broker_names = configured_broker_names
        self._lock = threading.RLock()

    def _ensure_broker_set_current(self) -> None:
        if self._configured_broker_names is None:
            return
        configured = set(self._configured_broker_names())
        if configured != set(self._runtimes):
            raise RuntimeError(
                "Enabled strategy broker set changed; restart the trading runtime"
            )

    def strategy_run_service(self) -> StrategyRunService:
        return StrategyRunService(
            run_raoeo=self.run_raoeo,
            run_value_averaging=self.run_value_averaging,
            run_rebalancing=self.run_rebalancing,
            run_suite=self.run_suite,
        )

    def _run(
        self,
        operation: Callable[[_StrategyRuntime], Dict[str, Any]],
    ) -> Dict[str, Any]:
        with self._lock:
            self._ensure_broker_set_current()
            reports = {}
            for broker, runtime in self._runtimes.items():
                report = operation(runtime)
                report["broker"] = broker
                reports[broker] = report
            return _aggregate_reports(reports)

    def run_raoeo(self, *, execute: bool = False, **kwargs: Any) -> Dict[str, Any]:
        return self._run(lambda runtime: runtime.run_raoeo(execute=execute, **kwargs))

    def run_value_averaging(self, *, execute: bool = False, **kwargs: Any) -> Dict[str, Any]:
        return self._run(
            lambda runtime: runtime.run_value_averaging(execute=execute, **kwargs)
        )

    def run_rebalancing(self, *, execute: bool = False, **kwargs: Any) -> Dict[str, Any]:
        return self._run(
            lambda runtime: runtime.run_rebalancing(execute=execute, **kwargs)
        )

    def run_suite(
        self, *, execute: bool = False
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        with self._lock:
            self._ensure_broker_set_current()
            raoeo_reports = {}
            va_reports = {}
            for broker, runtime in self._runtimes.items():
                raoeo_report, va_report = runtime.run_suite(execute=execute)
                raoeo_report["broker"] = broker
                va_report["broker"] = broker
                raoeo_reports[broker] = raoeo_report
                va_reports[broker] = va_report
            return _aggregate_reports(raoeo_reports), _aggregate_reports(va_reports)

    def clear_history(self, target_date: str = "") -> Dict[str, Any]:
        with self._lock:
            results = {
                broker: runtime.clear_history(target_date)
                for broker, runtime in self._runtimes.items()
            }
            first = next(iter(results.values()))
            return {
                "date": first.get("date", target_date),
                "removed": any(bool(result.get("removed")) for result in results.values()),
                "broker_results": results,
            }

    def _broker_reports(self, report: Dict[str, Any]) -> Iterable[tuple[str, Dict]]:
        broker_reports = report.get("broker_reports")
        if isinstance(broker_reports, dict):
            return broker_reports.items()
        broker = report.get("broker")
        return [(broker, report)] if broker in self._runtimes else []

    def prepare_cash_funding(
        self, raoeo_report: Dict[str, Any] | None = None
    ) -> tuple[Any, Dict[str, Any]]:
        self._ensure_broker_set_current()
        if raoeo_report is None:
            raoeo_report = self.run_raoeo(execute=False)
        checks = {}
        required = []
        for broker, report in self._broker_reports(raoeo_report):
            order, info = self._runtimes[broker].prepare_cash_funding(report)
            report["cash_funding"] = {**info, "order": order}
            checks[broker] = {**info, "order": order}
            if info.get("required"):
                required.append((broker, order, info))
        if not required:
            return None, {"required": False, "broker_reports": checks}
        if len(required) > 1:
            return None, {
                "required": True,
                "broker_reports": checks,
                "error": "Cash funding is required for multiple brokers.",
            }
        broker, order, info = required[0]
        return order, {**info, "broker": broker, "broker_reports": checks}

    def execute_cash_funding(
        self, raoeo_report: Dict[str, Any] | None = None
    ) -> tuple[Any, Dict[str, Any]]:
        order, info = self.prepare_cash_funding(raoeo_report)
        broker = info.get("broker")
        if order is None or broker not in self._runtimes:
            return None, info
        reports = dict(self._broker_reports(raoeo_report or {}))
        result, result_info = self._runtimes[broker].execute_cash_funding(reports.get(broker))
        if result is not None:
            result["broker"] = broker
        return result, {**result_info, "broker": broker}

    def save_cash_funding_result(
        self, today_str: str, result: Dict[str, Any]
    ) -> list[Dict[str, Any]]:
        broker = result.get("broker")
        if broker not in self._runtimes:
            raise ValueError("Cash funding result is missing its strategy broker.")
        return self._runtimes[broker].save_cash_funding_result(today_str, result)
