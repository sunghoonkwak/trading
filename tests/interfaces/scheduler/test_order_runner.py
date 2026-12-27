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


def test_periodic_rebalancing_skips_holiday_and_after_early_close():
    from domain.strategy.base import StrategyStatus
    from interfaces.scheduler import order_runner as scheduler_order

    calls = []

    class Service:
        def run_rebalancing(self, *, execute, orderable_cache_key):
            calls.append((execute, orderable_cache_key))
            return {"status": StrategyStatus.DISABLED}

    # Holiday -> window is None
    class HolidayTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 7, 3, 11, 0, tzinfo=tz)

    holiday_runner = scheduler_order.SchedulerOrderRunner(
        strategy_run_service=Service(),
        notify=lambda _m: None,
        format_strategy_report=lambda *_args: "report",
        format_rebalancing_report=lambda _report: "rebalancing",
        get_rebalancing_window=lambda _date: None,
    )
    with patch("datetime.datetime", HolidayTime):
        holiday_runner.run_periodic_rebalancing()
    assert calls == []

    # Early close (09:40..12:40 ET): 12:45 skipped, 12:30 executed
    class AfterEarlyClose(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 27, 12, 45, tzinfo=tz)

    class BeforeEarlyClose(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 27, 12, 30, tzinfo=tz)

    early_runner = scheduler_order.SchedulerOrderRunner(
        strategy_run_service=Service(),
        notify=lambda _m: None,
        format_strategy_report=lambda *_args: "report",
        format_rebalancing_report=lambda _report: "rebalancing",
        get_rebalancing_window=lambda _date: ("09:40", "12:40"),
    )
    with patch("datetime.datetime", AfterEarlyClose):
        early_runner.run_periodic_rebalancing()
    assert calls == []

    with patch("datetime.datetime", BeforeEarlyClose):
        early_runner.run_periodic_rebalancing()
    assert calls == [(True, "2026-11-27")]


def test_periodic_rebalancing_skips_weekends_without_querying_calendar():
    from interfaces.scheduler import order_runner as scheduler_order

    calendar_calls = []

    class WeekendTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 6, 20, 11, 0, tzinfo=tz)  # Saturday

    runner = scheduler_order.SchedulerOrderRunner(
        strategy_run_service=object(),
        notify=lambda _m: None,
        format_strategy_report=lambda *_args: "report",
        format_rebalancing_report=lambda _report: "rebalancing",
        get_rebalancing_window=lambda d: calendar_calls.append(d) or ("09:40", "15:40"),
    )
    with patch("datetime.datetime", WeekendTime):
        runner.run_periodic_rebalancing()

    assert calendar_calls == []


def test_get_us_rebalancing_window_caches_regular_early_close_and_holiday(monkeypatch):
    from infrastructure import market_signals

    market_signals.clear_us_rebalancing_window_cache()
    calls = []

    def fake_calendar(us_date):
        calls.append(us_date)
        if us_date == "2026-03-25":
            # EDT (UTC-4): 22:30 KST = 09:30 ET, 05:00+1 KST = 16:00 ET
            return {
                "today": {
                    "date": us_date,
                    "regularMarket": {
                        "startTime": "2026-03-25T22:30:00+09:00",
                        "endTime": "2026-03-26T05:00:00+09:00",
                    },
                }
            }
        if us_date == "2026-11-27":
            # EST (UTC-5): 23:30 KST = 09:30 ET, 03:00+1 KST = 13:00 ET
            return {
                "today": {
                    "date": us_date,
                    "regularMarket": {
                        "startTime": "2026-11-27T23:30:00+09:00",
                        "endTime": "2026-11-28T03:00:00+09:00",
                    },
                }
            }
        if us_date == "2026-07-03":
            return {"today": {"date": us_date, "regularMarket": None}}
        raise RuntimeError("toss unavailable")

    assert market_signals.get_us_rebalancing_window(
        "2026-03-25", fetch_calendar=fake_calendar
    ) == ("09:40", "15:40")
    # Cached on second call
    assert market_signals.get_us_rebalancing_window(
        "2026-03-25", fetch_calendar=fake_calendar
    ) == ("09:40", "15:40")
    assert market_signals.get_us_rebalancing_window(
        "2026-11-27", fetch_calendar=fake_calendar
    ) == ("09:40", "12:40")
    assert market_signals.get_us_rebalancing_window(
        "2026-07-03", fetch_calendar=fake_calendar
    ) is None
    assert calls == ["2026-03-25", "2026-11-27", "2026-07-03"]

    # Fallback when Toss API fails (and does not poison cache)
    monkeypatch.setattr(market_signals, "_has_market_session", lambda *_args: True)
    assert market_signals.get_us_rebalancing_window(
        "2026-06-23", fetch_calendar=fake_calendar
    ) == ("09:40", "15:40")
    assert calls == ["2026-03-25", "2026-11-27", "2026-07-03", "2026-06-23"]
    market_signals.clear_us_rebalancing_window_cache()
