import logging
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))


def test_daily_order_report_runs_strategy_suite_once():
    from interfaces.scheduler import order_runner as scheduler_order

    calls = []
    raoeo_report = {"status": "skipped", "error": None}
    va_report = {"status": "skipped", "error": None}

    notifications = []
    class Service:
        def run_suite(self, *, execute):
            calls.append(execute)
            return raoeo_report, va_report

    scheduler_order.SchedulerOrderRunner(
        strategy_run_service=Service(), notify=notifications.append,
        format_strategy_report=lambda *_args: "strategy report",
        format_rebalancing_report=lambda _report: "rebalancing",
    ).run_daily_order_report()

    assert calls == [True]
    assert notifications == [
        "⏰ <b>Daily Scheduler Execution</b>\n\nstrategy report"
    ]


def test_daily_order_report_warns_for_broker_scoped_api_timeout():
    from interfaces.scheduler import order_runner as scheduler_order

    class Service:
        def run_suite(self, *, execute):
            assert execute is True
            return (
                {
                    "error": "kis: API Timeout",
                    "broker_reports": {
                        "toss": {"status": "skipped"},
                        "kis": {"status": "error", "error": "API Timeout"},
                    },
                },
                {"status": "skipped", "error": None},
            )

    notifications = []
    scheduler_order.SchedulerOrderRunner(
        strategy_run_service=Service(),
        notify=notifications.append,
        format_strategy_report=lambda *_args: "strategy report",
        format_rebalancing_report=lambda _report: "rebalancing",
    ).run_daily_order_report()

    assert len(notifications) == 2
    assert "네트워크 타임아웃" in notifications[0]
    assert notifications[1].endswith("strategy report")


def test_scheduler_rebalancing_uses_application_facade_with_cache_key(monkeypatch):
    from interfaces.scheduler import order_runner as scheduler_order

    class Service:
        def run_rebalancing(self, *, execute, orderable_cache_key):
            return {"execute": execute, "cache_key": orderable_cache_key}

    runner = scheduler_order.SchedulerOrderRunner(
        strategy_run_service=Service(), notify=lambda _message: None,
        format_strategy_report=lambda *_args: "report",
        format_rebalancing_report=lambda _report: "rebalancing",
    )
    assert runner._strategy_run_service.run_rebalancing(
        execute=True, orderable_cache_key="2026-07-11"
    ) == {"execute": True, "cache_key": "2026-07-11"}


def test_periodic_rebalancing_is_quiet_when_disabled(monkeypatch, caplog):
    from domain.strategy.base import StrategyStatus
    from interfaces.scheduler import order_runner as scheduler_order

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 6, 23, 10, 0, tzinfo=tz)

    calls = []
    notifications = []
    class Service:
        def run_rebalancing(self, *, execute, orderable_cache_key):
            calls.append((execute, orderable_cache_key))
            return {"status": StrategyStatus.DISABLED}

    runner = scheduler_order.SchedulerOrderRunner(
        strategy_run_service=Service(), notify=notifications.append,
        format_strategy_report=lambda *_args: "report",
        format_rebalancing_report=lambda _report: "rebalancing",
    )

    caplog.set_level(logging.INFO)
    with patch("datetime.datetime", FrozenDateTime):
        runner.run_periodic_rebalancing()

    assert calls == [(True, "2026-06-23")]
    assert notifications == []
    assert "Running periodic rebalancing" not in caplog.text
    assert "Rebalancing checked: No action needed." not in caplog.text
