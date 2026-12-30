import asyncio
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from domain.strategy.base import OrderSide, StrategyOrder, StrategyStatus
from interfaces.telegram import daily_report as telegram_daily_report
from interfaces.telegram import gsheet as telegram_gsheet
from interfaces.telegram import guards as telegram_guards
from interfaces.telegram import memo as telegram_memo
from interfaces.telegram import portfolio as telegram_portfolio
from interfaces.telegram import rebalancing as telegram_rebalancing
from interfaces.telegram import strategy as telegram_strategy
from interfaces.telegram import system as telegram_system


def _portfolio_dependencies(**overrides):
    defaults = {
        "reader": SimpleNamespace(get_portfolio_data=lambda: {}),
        "market_reader": SimpleNamespace(
            get_current_price=lambda _ticker: 0.0,
            fetch_price=lambda _ticker: 0.0,
        ),
        "order_reader": SimpleNamespace(fetch_open_orders=lambda: (None, 0, 0, 0)),
        "get_weight_diffs": lambda _scope: ([], 0.0, {}),
        "load_stock_configuration": lambda: {"KR": [], "US": []},
        "get_fear_and_greed": lambda: 50.0,
    }
    defaults.update(overrides)
    return telegram_portfolio.PortfolioCommandDependencies(**defaults)


def _gsheet_dependencies(**overrides):
    defaults = {
        "refresh_gsheet_cache": lambda: {},
        "gsheet_sync_service": None,
    }
    defaults.update(overrides)
    return telegram_gsheet.GsheetCommandDependencies(**defaults)


def _strategy_dependencies(**overrides):
    def normalize_date(value):
        if len(value) == 8 and value.isdigit():
            value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")

    defaults = {
        "strategy_run_service": SimpleNamespace(run_suite=lambda *, execute: ({}, {})),
        "clear_history": lambda _date: {"removed": False, "date": _date},
        "normalize_history_date": normalize_date,
        "prepare_cash_funding": lambda _report: (None, {"required": False}),
        "execute_cash_funding": lambda _report: (None, {"required": False}),
        "save_cash_funding_result": lambda _date, _result: None,
    }
    defaults.update(overrides)
    return telegram_strategy.StrategyCommandDependencies(**defaults)


def test_telegram_strategy_handler_uses_application_service(monkeypatch):
    class Service:
        def run_suite(self, *, execute):
            return ({"execute": execute}, {})

    handler = telegram_strategy.StrategyCommandHandler(
        _strategy_dependencies(strategy_run_service=Service())
    )

    assert handler.run_strategy_suite(execute=True) == ({"execute": True}, {})


def test_telegram_rebalancing_uses_application_facade(monkeypatch):
    class Service:
        def run_rebalancing(self, *, execute):
            return {"execute": execute}

    handler = telegram_rebalancing.RebalancingCommandHandler(Service())

    assert handler.run_rebalancing_strategy(execute=True) == {"execute": True}


def test_memo_handler_uses_its_own_store(monkeypatch):
    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(telegram_memo, "wrap_reply", fake_reply)
    handler = telegram_memo.MemoCommandHandler(
        telegram_memo.MemoStore(
            load=lambda: {}, save=lambda _memos: True, add_alert=lambda _message: None
        )
    )

    class Update:
        pass

    class Context:
        pass

    asyncio.run(handler.cmd_memo(Update(), Context()))

    assert replies == ["📭 No saved messages."]


def test_strategy_command_shows_cash_funding_summary(monkeypatch):
    buy_order = StrategyOrder("SOXL", OrderSide.BUY, 4, 250.0, "Buy Normal")
    funding_order = StrategyOrder("BIL", OrderSide.SELL, 3, 99.0, "cash funding")
    raoeo_report = {
        "date": "2026-05-28",
        "status": StrategyStatus.SKIPPED,
        "orders": [buy_order],
        "pending_orders": [buy_order],
        "info": {"ticker_info": {}},
    }
    va_report = {
        "date": "2026-05-28",
        "status": StrategyStatus.SKIPPED,
        "orders": [],
        "pending_orders": [],
        "info": {},
    }
    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies(
        strategy_run_service=SimpleNamespace(
            run_suite=lambda *, execute: (raoeo_report, va_report)
        ),
        prepare_cash_funding=lambda report: (
            funding_order,
            {
                "buy_budget": 1000.0,
                "orderable_usd": 800.0,
                "shortfall": 200.0,
                "required": True,
                "error": None,
            },
        ),
    ))

    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

        class Message:
            message_id = 1

        return Message()

    monkeypatch.setattr(telegram_strategy, "wrap_reply", fake_reply)

    class Update:
        pass

    class Context:
        user_data = {}

    result = asyncio.run(handler.cmd_strategy(Update(), Context()))

    assert result == telegram_strategy.STRATEGY_CONFIRM
    assert "Buy needed: $1,000.00" in replies[0]
    assert "Orderable USD: $800.00" in replies[0]
    assert "Sell BIL: 3 @ $99.00" in replies[0]
    assert "Est. proceeds: $297.00" in replies[0]


def test_system_guides_split_off_initial_and_on_runtime_commands():
    from interfaces.telegram import system as telegram_system

    initial = telegram_system.get_initial_control_guide()
    runtime = telegram_system.get_runtime_on_guide()

    assert "/system_on" in initial
    assert "/memo - View recent memos (1 week)" in initial
    assert "Add memo" not in initial
    assert "/system_off" not in initial
    assert "/system_off" in runtime
    assert "/strategy" in runtime
    assert "/rebalance" in runtime


def test_strategy_confirmation_guides_before_system_off(monkeypatch):
    buy_order = StrategyOrder("SOXL", OrderSide.BUY, 1, 250.0, "Buy Normal")
    raoeo_report = {
        "date": "2026-05-28",
        "status": StrategyStatus.SKIPPED,
        "orders": [buy_order],
        "pending_orders": [buy_order],
        "info": {"ticker_info": {}},
    }
    va_report = {
        "date": "2026-05-28",
        "status": StrategyStatus.SKIPPED,
        "orders": [],
        "pending_orders": [],
        "info": {},
    }
    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies(
        strategy_run_service=SimpleNamespace(
            run_suite=lambda *, execute: (raoeo_report, va_report)
        ),
        prepare_cash_funding=lambda report: (None, {"required": False, "error": None}),
    ))
    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

        class Message:
            message_id = 1

        return Message()

    monkeypatch.setattr(telegram_strategy, "wrap_reply", fake_reply)

    class Update:
        pass

    class Context:
        user_data = {}

    result = asyncio.run(handler.cmd_strategy(Update(), Context()))

    assert result == telegram_strategy.STRATEGY_CONFIRM
    assert "/system_off" in replies[0]
    assert "취소" in replies[0]
    assert Context.user_data["runtime_confirmation_pending"] == "strategy"


def test_system_off_is_blocked_while_confirmation_is_pending(monkeypatch):
    from application.runtime_service import RuntimeCommandResult, RuntimeController
    from interfaces.telegram import system as telegram_system

    stop_calls = []
    replies = []
    controller = RuntimeController(
        start=lambda: RuntimeCommandResult(True, "ON"),
        stop=lambda: stop_calls.append("stop") or RuntimeCommandResult(True, "OFF"),
        is_running=lambda: True,
    )

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(telegram_system, "wrap_reply", fake_reply)

    class Update:
        message = object()
        callback_query = None

    class Context:
        user_data = {"runtime_confirmation_pending": "strategy"}

    handler = telegram_system.RuntimeCommandHandler(controller)
    asyncio.run(handler.cmd_system_off(Update(), Context()))

    assert stop_calls == []
    assert "/system_off" in replies[0]
    assert "확인" in replies[0]


def test_runtime_callback_is_blocked_when_runtime_is_off(monkeypatch):
    from telegram.ext import ApplicationHandlerStop

    from application.runtime_service import RuntimeCommandResult, RuntimeController
    from interfaces.telegram import system as telegram_system

    replies = []
    controller = RuntimeController(
        start=lambda: RuntimeCommandResult(True, "ON"),
        stop=lambda: RuntimeCommandResult(True, "OFF"),
        is_running=lambda: False,
    )

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(telegram_system, "wrap_reply", fake_reply)

    class Query:
        data = "strategy_without_cash_sale"

        async def answer(self):
            return None

    class Update:
        callback_query = Query()
        effective_message = object()

    class Context:
        user_data = {}

    try:
        handler = telegram_system.RuntimeCommandHandler(controller)
        asyncio.run(handler.block_runtime_callbacks_when_off(Update(), Context()))
    except ApplicationHandlerStop:
        stopped = True
    else:
        stopped = False

    assert stopped is True
    assert "OFF" in replies[0]


def test_failed_cash_funding_stops_all_strategy_execution(monkeypatch):
    funding_result = {
        "order": StrategyOrder("BIL", OrderSide.SELL, 10, 99.0, "funding"),
        "success": False,
        "message": "rejected",
    }
    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies(
        strategy_run_service=SimpleNamespace(
            run_suite=lambda *, execute: (_ for _ in ()).throw(
                AssertionError("strategies must stop")
            )
        ),
        execute_cash_funding=lambda report=None: (funding_result, {"required": True}),
    ))

    edits = []

    async def fake_edit(update, text, **kwargs):
        edits.append(text)

    monkeypatch.setattr(telegram_strategy, "wrap_edit", fake_edit)

    class Query:
        data = "strategy_with_cash_sale"

        async def answer(self):
            return None

    class Update:
        callback_query = Query()

    class Context:
        user_data = {}

    asyncio.run(handler.handle_strategy_callback(Update(), Context()))

    assert "Cash funding failed" in edits[-1]


def test_successful_cash_funding_runs_strategies_and_reports_sale(monkeypatch):
    funding_result = {
        "order": StrategyOrder("BIL", OrderSide.SELL, 10, 99.0, "funding"),
        "success": True,
        "message": "Success",
    }
    saved = []
    calls = []
    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies(
        strategy_run_service=SimpleNamespace(
            run_suite=lambda *, execute: calls.append(("suite", execute)) or (
                {"date": "2026-05-27"}, {}
            )
        ),
        execute_cash_funding=lambda report=None: (funding_result, {"required": True}),
        save_cash_funding_result=lambda today, result: saved.append((today, result)),
    ))
    formatted = []
    monkeypatch.setattr(
        telegram_strategy,
        "format_strategy_report",
        lambda raoeo, va: formatted.append(raoeo) or "final report",
    )

    async def fake_edit(update, text, **kwargs):
        return None

    monkeypatch.setattr(telegram_strategy, "wrap_edit", fake_edit)

    class Query:
        data = "strategy_with_cash_sale"

        async def answer(self):
            return None

    class Update:
        callback_query = Query()

    class Context:
        user_data = {"strategy_raoeo": {"date": "2026-05-27"}}

    asyncio.run(handler.handle_strategy_callback(Update(), Context()))

    assert calls == [("suite", True)]
    assert saved == [("2026-05-27", funding_result)]
    assert formatted[0]["cash_funding_results"] == [funding_result]


def test_successful_multi_broker_cash_funding_attaches_to_broker_report(monkeypatch):
    funding_result = {
        "order": StrategyOrder("BIL", OrderSide.SELL, 10, 99.0, "funding"),
        "success": True,
        "message": "Success",
        "broker": "toss",
    }
    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies(
        strategy_run_service=SimpleNamespace(
            run_suite=lambda *, execute: (
                {
                    "date": "2026-05-27",
                    "broker_reports": {
                        "toss": {"status": StrategyStatus.EXECUTED, "orders": []},
                        "kis": {"status": StrategyStatus.SKIPPED, "orders": []},
                    },
                },
                {
                    "date": "2026-05-27",
                    "broker_reports": {
                        "toss": {"status": StrategyStatus.DISABLED, "orders": []},
                        "kis": {"status": StrategyStatus.DISABLED, "orders": []},
                    },
                },
            )
        ),
        execute_cash_funding=lambda report=None: (funding_result, {"required": True, "broker": "toss"}),
        save_cash_funding_result=lambda _today, _result: None,
    ))

    edits = []

    async def fake_edit(update, text, **kwargs):
        edits.append(text)

    monkeypatch.setattr(telegram_strategy, "wrap_edit", fake_edit)

    class Query:
        data = "strategy_with_cash_sale"

        async def answer(self):
            return None

    class Update:
        callback_query = Query()

    class Context:
        user_data = {"strategy_raoeo": {"date": "2026-05-27"}}

    asyncio.run(handler.handle_strategy_callback(Update(), Context()))

    assert "BIL SELL 10 @ 99.0" in edits[-1]
    assert "1/1 succeeded" in edits[-1]


def test_execute_without_cash_sale_skips_funding_and_runs_strategies(monkeypatch):
    calls = []
    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies(
        strategy_run_service=SimpleNamespace(
            run_suite=lambda *, execute: calls.append(("suite", execute)) or (
                {"date": "2026-05-27"}, {}
            )
        ),
        execute_cash_funding=lambda: (_ for _ in ()).throw(
            AssertionError("cash funding must be skipped")
        ),
    ))
    formatted = []
    monkeypatch.setattr(
        telegram_strategy,
        "format_strategy_report",
        lambda raoeo, va: formatted.append((raoeo, va)) or "final report",
    )

    async def fake_edit(update, text, **kwargs):
        return None

    monkeypatch.setattr(telegram_strategy, "wrap_edit", fake_edit)

    class Query:
        data = "strategy_without_cash_sale"

        async def answer(self):
            return None

    class Update:
        callback_query = Query()

    class Context:
        user_data = {"strategy_raoeo": {"date": "2026-05-27"}}

    asyncio.run(handler.handle_strategy_callback(Update(), Context()))

    assert calls == [("suite", True)]
    assert len(formatted) == 1


def test_clear_strategy_history_accepts_compact_date(monkeypatch):
    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append((text, kwargs))

    monkeypatch.setattr(telegram_strategy, "wrap_reply", fake_reply)

    class Update:
        pass

    class Context:
        args = ["20260630"]

    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies())
    asyncio.run(handler.cmd_clear_strategy_history(Update(), Context()))

    text, kwargs = replies[0]
    assert "2026-06-30" in text
    keyboard = kwargs["reply_markup"].inline_keyboard
    assert keyboard[0][0].callback_data == "clear_strategy_history_yes:2026-06-30"
    assert len(keyboard[0][0].callback_data.encode("utf-8")) <= 64


def test_clear_strategy_history_rejects_invalid_date(monkeypatch):
    replies = []
    cleared = []

    async def fake_reply(update, text, **kwargs):
        replies.append((text, kwargs))

    monkeypatch.setattr(telegram_strategy, "wrap_reply", fake_reply)

    class Update:
        pass

    class Context:
        args = ["<bad&date>" * 20]

    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies(
        clear_history=lambda target_date: cleared.append(target_date)
    ))
    asyncio.run(handler.cmd_clear_strategy_history(Update(), Context()))

    text, kwargs = replies[0]
    assert "Invalid date" in text
    assert "&lt;bad&amp;date&gt;" in text
    assert "reply_markup" not in kwargs
    assert cleared == []


def test_clear_strategy_history_rejects_impossible_date(monkeypatch):
    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append((text, kwargs))

    monkeypatch.setattr(telegram_strategy, "wrap_reply", fake_reply)

    class Update:
        pass

    class Context:
        args = ["2026-99-99"]

    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies())
    asyncio.run(handler.cmd_clear_strategy_history(Update(), Context()))

    text, kwargs = replies[0]
    assert "Invalid date" in text
    assert "2026-99-99" in text
    assert "reply_markup" not in kwargs


def test_portfolio_weight_command_uses_valid_portfolio_scope(monkeypatch):
    captured = {}

    def fake_get_weight_diffs(scope="all"):
        captured["scope"] = scope
        return [], 0.0, {"current": 0.0, "target": 0.1}

    class ImmediateResult:
        def __init__(self, value):
            self.value = value

        def __await__(self):
            yield
            return self.value

    class FakeLoop:
        def run_in_executor(self, executor, func, *args):
            return ImmediateResult(func(*args))

    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(
        telegram_portfolio.asyncio,
        "get_running_loop",
        lambda: FakeLoop(),
    )
    monkeypatch.setattr(
        telegram_portfolio,
        "format_weight_diffs",
        lambda diffs, total_usd, cash_info, get_fear_and_greed: "weights",
    )
    monkeypatch.setattr(telegram_portfolio, "wrap_reply", fake_reply)

    class Update:
        pass

    class Context:
        user_data = {}

    handler = telegram_portfolio.PortfolioCommandHandler(
        _portfolio_dependencies(get_weight_diffs=fake_get_weight_diffs)
    )
    asyncio.run(handler.cmd_portfolio_weight(Update(), Context()))

    assert captured == {"scope": "all"}
    assert replies


def test_ticker_keyboard_uses_injected_stock_configuration():
    keyboard = telegram_portfolio.build_ticker_keyboard(
        {"merged_data": {}},
        lambda: {"KR": [], "US": [{"ticker": "QQQ", "telegram_button": True}]},
    )

    assert keyboard.inline_keyboard[0][0].text == "QQQ"


def test_gsheet_command_opens_menu_and_refresh_callback_updates_cache(monkeypatch):
    replies = []
    edits = []

    async def fake_reply(update, text, **kwargs):
        replies.append((text, kwargs))
        return SimpleNamespace(message_id=101)

    async def fake_edit(update, text, **kwargs):
        edits.append((text, kwargs))
        return SimpleNamespace(message_id=101)

    class ImmediateResult:
        def __init__(self, value):
            self.value = value

        def __await__(self):
            yield
            return self.value

    class FakeLoop:
        def run_in_executor(self, executor, func, *args):
            return ImmediateResult(func(*args))

    monkeypatch.setattr(
        telegram_gsheet.asyncio,
        "get_running_loop",
        lambda: FakeLoop(),
    )
    monkeypatch.setattr(telegram_gsheet, "wrap_reply", fake_reply)
    monkeypatch.setattr(telegram_gsheet, "wrap_edit", fake_edit)
    refresh = lambda: {
        "success": True,
        "holdings_count": 3,
        "cash_count": 1,
        "accounts_count": 2,
        "error": None,
        "last_updated": "2026-06-26T01:02:03+00:00",
    }

    class FakeQuery:
        def __init__(self, data):
            self.data = data

        async def answer(self):
            return None

    context = SimpleNamespace(user_data={})
    handler = telegram_gsheet.GsheetCommandHandler(
        _gsheet_dependencies(refresh_gsheet_cache=refresh)
    )

    state = asyncio.run(handler.cmd_gsheet(SimpleNamespace(), context))
    assert state == telegram_gsheet.GSHEET_MENU
    assert len(replies) == 1
    markup = replies[0][1]["reply_markup"]
    callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row]
    assert callbacks == ["gsheet_refresh", "gsheet_toss_preview", "gsheet_cancel"]

    next_state = asyncio.run(
        handler.handle_gsheet_callback(
            SimpleNamespace(callback_query=FakeQuery("gsheet_refresh")),
            context,
        )
    )
    assert next_state == telegram_gsheet.ConversationHandler.END
    assert "GSheet cache updated" in edits[-1][0]
    assert "Holdings: 3" in edits[-1][0]


def test_gsheet_toss_sync_preview_and_apply_flow(monkeypatch):
    from application.gsheet_sync_service import (
        GsheetSyncApplyResult,
        GsheetSyncPreviewResult,
    )
    from domain.portfolio.gsheet_sync import (
        CellChange,
        GsheetSyncPlan,
        UnregisteredHolding,
    )

    edits = []

    async def fake_edit(update, text, **kwargs):
        edits.append((text, kwargs))
        return SimpleNamespace(message_id=202)

    class ImmediateResult:
        def __init__(self, value):
            self.value = value

        def __await__(self):
            yield
            return self.value

    class FakeLoop:
        def run_in_executor(self, executor, func, *args):
            return ImmediateResult(func(*args))

    monkeypatch.setattr(
        telegram_gsheet.asyncio,
        "get_running_loop",
        lambda: FakeLoop(),
    )
    monkeypatch.setattr(telegram_gsheet, "wrap_edit", fake_edit)

    plan = GsheetSyncPlan(
        account_name="토스",
        changes=(
            CellChange("USD", 4, "QQQM", False, False, 10.0, 12.0, 200.0, 205.5, True, True),
            CellChange("USD", 15, "SOXL", False, True, 5.0, 0.0, 30.0, 0.0, True, True),
            CellChange("USD", 44, "달러예수금", True, False, 500.0, 750.25, 1.0, 1.0, True, False),
        ),
        unregistered_holdings=(
            UnregisteredHolding("USD", "TSLA", "Tesla", 2.0, 250.0),
        ),
    )
    applied_plans = []
    sync_service = SimpleNamespace(
        preview_toss_sync=lambda: GsheetSyncPreviewResult(success=True, plan=plan),
        apply_toss_sync=lambda submitted_plan: (
            applied_plans.append(submitted_plan)
            or GsheetSyncApplyResult(success=True, updated_rows=3, cache_refreshed=True)
        ),
    )

    class FakeQuery:
        def __init__(self, data):
            self.data = data

        async def answer(self):
            return None

    context = SimpleNamespace(user_data={})
    handler = telegram_gsheet.GsheetCommandHandler(
        _gsheet_dependencies(gsheet_sync_service=sync_service)
    )

    state = asyncio.run(
        handler.handle_gsheet_callback(
            SimpleNamespace(callback_query=FakeQuery("gsheet_toss_preview")),
            context,
        )
    )
    assert state == telegram_gsheet.GSHEET_CONFIRM
    assert telegram_guards.is_runtime_confirmation_pending(context) is True
    assert "Toss → Google Sheets Update Preview" in edits[-1][0]
    assert "QQQM" in edits[-1][0]
    assert "Sold Out" in edits[-1][0]
    assert "달러예수금" in edits[-1][0]
    assert "TSLA" in edits[-1][0]

    done_state = asyncio.run(
        handler.handle_gsheet_callback(
            SimpleNamespace(callback_query=FakeQuery("gsheet_toss_apply")),
            context,
        )
    )
    assert done_state == telegram_gsheet.ConversationHandler.END
    assert telegram_guards.is_runtime_confirmation_pending(context) is False
    assert applied_plans == [plan]
    assert "Google Sheets Updated" in edits[-1][0]
    assert "Updated rows: <b>3</b>" in edits[-1][0]
    assert "QQQM" in edits[-1][0]
    assert "Sold Out" in edits[-1][0]
    assert "달러예수금" in edits[-1][0]
    assert "TSLA" in edits[-1][0]


def test_gsheet_callbacks_are_blocked_when_runtime_is_off(monkeypatch):
    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(telegram_system, "wrap_reply", fake_reply)

    class FakeQuery:
        data = "gsheet_toss_preview"

        async def answer(self):
            return None

    controller = SimpleNamespace(is_running=lambda: False)
    with pytest.raises(telegram_system.ApplicationHandlerStop):
        asyncio.run(
            telegram_system.block_runtime_callbacks_when_off(
                controller,
                SimpleNamespace(callback_query=FakeQuery()),
                SimpleNamespace(user_data={}),
            )
        )
    assert any("Trading runtime is OFF" in msg for msg in replies)


def test_format_weight_diffs_shows_group_total_and_main_ticker(monkeypatch):
    text = telegram_portfolio.format_weight_diffs(
        [
            {
                "ticker": "QQQM",
                "name": "Nasdaq100",
                "cur_w": 0.40,
                "tgt_w": 0.60,
                "diff": 0.20,
                "abs_diff": 0.20,
                "qty_diff": 10,
                "is_group": True,
                "current_value_usd": 4000,
                "target_value_usd": 6000,
            }
        ],
        10000,
        {"current": 0.20, "target": 0.20},
        lambda: 50.0,
    )

    assert "<b>Nasdaq100</b> [QQQM]" in text
    assert "$4.0K → $6.0K" in text
    assert "Qty: +10 QQQM" in text


def test_ticker_detail_hides_current_price_source(monkeypatch):
    handler = telegram_portfolio.PortfolioCommandHandler(
        _portfolio_dependencies(
            market_reader=SimpleNamespace(
                get_current_price=lambda _ticker: 100.0,
                fetch_price=lambda _ticker: 0.0,
            )
        )
    )
    text = handler.format_ticker_detail(
        "AAPL",
        {
            "qty": 2,
            "total_investment": 150.0,
            "currency": "USD",
            "name": "Apple",
            "cur_price": 0,
        },
        {
            "current_weights": {"AAPL": 0.1},
            "targets": {"AAPL": 0.2},
        },
        )

    assert "<b>Cur Price:</b> $100.00" in text
    assert "(WS)" not in text
    assert "(API)" not in text
    assert "(Avg)" not in text


def test_ticker_not_in_portfolio_hides_current_price_source(monkeypatch):
    handler = telegram_portfolio.PortfolioCommandHandler(
        _portfolio_dependencies(
            market_reader=SimpleNamespace(
                get_current_price=lambda _ticker: 7460.0,
                fetch_price=lambda _ticker: 0.0,
            )
        )
    )
    text = handler.format_ticker_not_in_portfolio(
        "453850",
        {"targets": {"453850": 0}},
    )

    assert "<b>Cur Price:</b> $7,460.00" in text
    assert "(WebSocket)" not in text
    assert "(API)" not in text


def _initialize_telegram_kwargs(credentials_loader):
    from application.runtime_service import RuntimeCommandResult, RuntimeController

    return {
        "portfolio_dependencies": _portfolio_dependencies(),
        "gsheet_dependencies": _gsheet_dependencies(),
        "strategy_dependencies": _strategy_dependencies(),
        "strategy_run_service": SimpleNamespace(run_rebalancing=lambda *, execute: {}),
        "memo_store": telegram_memo.MemoStore(
            load=lambda: {}, save=lambda _memos: True, add_alert=lambda _message: None
        ),
        "runtime_controller": RuntimeController(
            start=lambda: RuntimeCommandResult(True, "ON"),
            stop=lambda: RuntimeCommandResult(True, "OFF"),
            is_running=lambda: False,
        ),
        "credentials_loader": credentials_loader,
        "add_alert": lambda _msg, _level: None,
    }


def test_initialize_telegram_allows_retry_after_credential_load_failure(monkeypatch):
    from interfaces.telegram import bot as telegram_bot

    monkeypatch.setattr(telegram_bot, "_is_initialized", False)
    monkeypatch.setattr(telegram_bot, "_bot_token", None)
    monkeypatch.setattr(telegram_bot, "_chat_id", None)

    started_threads = []

    class FakeThread:
        def __init__(self, *, target, args=(), daemon=False):
            self.target = target
            self.args = args
            self.daemon = daemon

        def start(self):
            started_threads.append((self.args, self.daemon))

    monkeypatch.setattr(telegram_bot.threading, "Thread", FakeThread)

    first = telegram_bot.initialize_telegram(
        **_initialize_telegram_kwargs(lambda: (None, None))
    )
    assert first is False
    assert telegram_bot._is_initialized is False
    assert telegram_bot._bot_token is None
    assert telegram_bot._chat_id is None
    assert started_threads == []

    second = telegram_bot.initialize_telegram(
        **_initialize_telegram_kwargs(lambda: ("test-token", "12345"))
    )
    assert second is True
    assert telegram_bot._is_initialized is True
    assert telegram_bot._bot_token == "test-token"
    assert telegram_bot._chat_id == "12345"
    assert started_threads == [(("test-token", "12345"), True)]

    loader_calls = []
    third = telegram_bot.initialize_telegram(
        **_initialize_telegram_kwargs(
            lambda: loader_calls.append("called") or ("other-token", "99999")
        )
    )
    assert third is True
    assert loader_calls == []
    assert len(started_threads) == 1


def test_initialize_telegram_keeps_uninitialized_when_credentials_loader_raises(monkeypatch):
    import pytest

    from interfaces.telegram import bot as telegram_bot

    monkeypatch.setattr(telegram_bot, "_is_initialized", False)
    monkeypatch.setattr(telegram_bot, "_bot_token", None)
    monkeypatch.setattr(telegram_bot, "_chat_id", None)

    def failing_loader():
        raise OSError("credential file unreadable")

    with pytest.raises(OSError, match="credential file unreadable"):
        telegram_bot.initialize_telegram(**_initialize_telegram_kwargs(failing_loader))

    assert telegram_bot._is_initialized is False
    assert telegram_bot._bot_token is None
    assert telegram_bot._chat_id is None


def test_initialize_telegram_rolls_back_state_when_thread_start_fails(monkeypatch):
    import pytest

    from interfaces.telegram import bot as telegram_bot

    monkeypatch.setattr(telegram_bot, "_is_initialized", False)
    monkeypatch.setattr(telegram_bot, "_bot_token", None)
    monkeypatch.setattr(telegram_bot, "_chat_id", None)

    class FailingThread:
        def __init__(self, *, target, args=(), daemon=False):
            pass

        def start(self):
            raise RuntimeError("cannot start thread")

    monkeypatch.setattr(telegram_bot.threading, "Thread", FailingThread)

    with pytest.raises(RuntimeError, match="cannot start thread"):
        telegram_bot.initialize_telegram(
            **_initialize_telegram_kwargs(lambda: ("test-token", "12345"))
        )

    assert telegram_bot._is_initialized is False
    assert telegram_bot._bot_token is None
    assert telegram_bot._chat_id is None


def test_portfolio_formatter_formats_open_orders_for_kis_and_toss():
    import pandas as pd

    from interfaces.telegram import portfolio_formatter

    df = pd.DataFrame(
        [
            {
                "_market": "US",
                "pdno": "SOXL",
                "sll_buy_dvsn_cd": "02",
                "sll_buy_dvsn_cd_name": "LOC매수",
                "ft_ord_unpr3": "25.5",
                "nccs_qty": "4",
            },
            {
                "_market": "TOSS",
                "symbol": "TQQQ",
                "side": "SELL",
                "orderType": "LIMIT",
                "timeInForce": "CLS",
                "price": 80.25,
                "remainingQuantity": "3.0",
            },
        ]
    )

    text = portfolio_formatter.format_placed_orders(df, num_us=1, num_kr=0, num_toss=1)

    assert "US: 1 / KR: 0 / Toss: 1" in text
    assert "<b>KIS</b>" in text
    assert "<b>SOXL</b>" in text
    assert "LOC  4 @ $25.50" in text
    assert "<b>Toss</b>" in text
    assert "<b>TQQQ</b>" in text
    assert "LOC  3 @ $80.25" in text


def test_format_placed_orders_handles_toss_opg_and_alphanumeric_krx_symbol():
    import pandas as pd

    from interfaces.telegram import portfolio_formatter

    df = pd.DataFrame(
        [
            {
                "_market": "TOSS",
                "symbol": "0101N0",
                "currency": "KRW",
                "side": "BUY",
                "orderType": "LIMIT",
                "timeInForce": "OPG",
                "price": 12500,
                "remainingQuantity": "5",
            },
        ]
    )

    text = portfolio_formatter.format_placed_orders(df, num_us=0, num_kr=0, num_toss=1)

    assert "<b>0101N0</b>" in text
    assert "OPG  5 @ ₩12,500" in text


def test_format_portfolio_summary_scales_us_assets_in_thousands_and_handles_none_rate():
    from interfaces.telegram import portfolio_formatter

    text = portfolio_formatter.format_portfolio_summary(
        {
            "total_value_usd": 80_000.0,
            "exchange_rate": 1400.0,
            "stats": {
                "us_stock_usd": 50_000.0,
                "us_cash_usd": 10_000.0,
                "us_pct": 75.0,
                "us_cash_ratio": 16.7,
                "kr_stock_krw": 20_000_000.0,
                "kr_cash_krw": 8_000_000.0,
                "kr_pct": 25.0,
                "kr_cash_ratio": 28.6,
                "total_cash_usd": 15_714.28,
            },
        },
        lambda: 52.0,
    )

    assert "🇺🇸 <b>US Assets</b>: $60.0K (75.0%)" in text
    assert "🇰🇷 <b>KR Assets</b>: ₩28.0M (25.0%)" in text

    none_rate_text = portfolio_formatter.format_portfolio_summary(
        {
            "total_value_usd": 10_000.0,
            "exchange_rate": None,
            "stats": {
                "us_stock_usd": 8_000.0,
                "us_cash_usd": 2_000.0,
                "us_pct": 100.0,
            },
        },
        lambda: 50.0,
    )

    assert "Rate: 0.0" in none_rate_text
    assert "🇺🇸 <b>US Assets</b>: $10.0K (100.0%)" in none_rate_text
    assert "USD Cash:" not in none_rate_text


def test_format_portfolio_summary_shows_kis_and_toss_usd_cash():
    from interfaces.telegram import portfolio_formatter

    base_data = {
        "total_value_usd": 80_000.0,
        "exchange_rate": 1400.0,
        "stats": {
            "us_stock_usd": 50_000.0,
            "us_cash_usd": 1_802.45,
            "us_pct": 64.8,
            "us_cash_ratio": 3.5,
            "kr_stock_krw": 20_000_000.0,
            "kr_cash_krw": 8_000_000.0,
            "kr_pct": 35.2,
            "kr_cash_ratio": 28.6,
            "total_cash_usd": 7_516.74,
        },
        "raw": {
            "accounts": [
                {"id": "acc_01", "name": "한국투자증권"},
                {"id": "acc_02", "name": "토스"},
            ],
            "cash_holdings": [
                {
                    "account_id": "acc_01",
                    "account_name": "한국투자증권",
                    "currency": "USD",
                    "amount": 1234.56,
                },
                {
                    "account_id": "acc_02",
                    "account_name": "토스",
                    "currency": "USD",
                    "amount": 567.89,
                },
            ],
        },
    }

    text = portfolio_formatter.format_portfolio_summary(base_data, lambda: 52.0)
    assert "  USD Cash: KIS $1,234.56 | Toss $567.89" in text
    assert text.index("  USD Cash: KIS $1,234.56 | Toss $567.89") < text.index("🇰🇷 <b>KR Assets</b>")

    partial_data = {
        **base_data,
        "raw": {
            "accounts": [{"id": "acc_02", "name": "토스"}],
            "cash_holdings": [],
        },
    }
    partial_text = portfolio_formatter.format_portfolio_summary(partial_data, lambda: 52.0)
    assert "  USD Cash: KIS N/A | Toss $0.00" in partial_text


def test_unauthorized_chat_is_blocked_and_authorized_chat_passes():
    import pytest
    from telegram.ext import ApplicationHandlerStop

    class Update:
        def __init__(self, chat_id):
            self.effective_chat = SimpleNamespace(id=chat_id) if chat_id is not None else None

    class Context:
        pass

    asyncio.run(telegram_guards.block_unauthorized_chat("12345", Update(12345), Context()))
    asyncio.run(telegram_guards.block_unauthorized_chat(" 12345 ", Update("12345"), Context()))

    for bad_allowed, bad_actual in [
        ("12345", 99999),
        ("12345", None),
        ("", 12345),
        (None, 12345),
    ]:
        with pytest.raises(ApplicationHandlerStop):
            asyncio.run(
                telegram_guards.block_unauthorized_chat(
                    bad_allowed, Update(bad_actual), Context()
                )
            )


def test_runtime_off_blocks_case_insensitive_commands_and_port_callbacks(monkeypatch):
    import pytest
    from telegram.ext import ApplicationHandlerStop

    from application.runtime_service import RuntimeCommandResult, RuntimeController
    from interfaces.telegram import system as telegram_system

    replies = []
    controller = RuntimeController(
        start=lambda: RuntimeCommandResult(True, "ON"),
        stop=lambda: RuntimeCommandResult(True, "OFF"),
        is_running=lambda: False,
    )

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(telegram_system, "wrap_reply", fake_reply)
    handler = telegram_system.RuntimeCommandHandler(controller)

    class Context:
        user_data = {}

    for raw_cmd in ("/Portfolio", "/STRATEGY@trading_bot", "/Daily_Report 20260701"):
        update = SimpleNamespace(effective_message=SimpleNamespace(text=raw_cmd))
        with pytest.raises(ApplicationHandlerStop):
            asyncio.run(handler.block_runtime_commands_when_off(update, Context()))

    answered = []

    class PortQuery:
        data = "port_AAPL"

        async def answer(self):
            answered.append(True)

    port_update = SimpleNamespace(callback_query=PortQuery(), effective_message=object())
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(handler.block_runtime_callbacks_when_off(port_update, Context()))

    assert answered == [True]
    assert len(replies) == 4
    assert all("OFF" in reply for reply in replies)


def test_daily_report_validates_date_and_uses_injected_history_dir(monkeypatch, tmp_path):
    history_dir = tmp_path / "portfolio_history"
    history_dir.mkdir()
    (history_dir / "report_20260715.txt").write_text("daily content", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("top-secret", encoding="utf-8")

    replies = []

    async def fake_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(telegram_daily_report, "wrap_reply", fake_reply)

    # Path traversal and malformed dates are rejected.
    for bad_arg in ("../secret", "../../etc/passwd", "20269999", "20260715.txt"):
        replies.clear()
        ctx = SimpleNamespace(args=[bad_arg])
        asyncio.run(
            telegram_daily_report.cmd_daily_report(
                SimpleNamespace(), ctx, history_dir=str(history_dir)
            )
        )
        assert len(replies) == 1
        assert "Invalid date" in replies[0]
        assert "top-secret" not in replies[0]

    # Symlink escaping history_dir is rejected.
    symlink_report = history_dir / "report_20260716.txt"
    symlink_report.symlink_to(tmp_path / "secret.txt")
    replies.clear()
    asyncio.run(
        telegram_daily_report.cmd_daily_report(
            SimpleNamespace(),
            SimpleNamespace(args=["2026-07-16"]),
            history_dir=str(history_dir),
        )
    )
    assert replies == ["⚠️ Error reading report."]

    # Valid formatted date reads from DI history_dir.
    replies.clear()
    asyncio.run(
        telegram_daily_report.cmd_daily_report(
            SimpleNamespace(),
            SimpleNamespace(args=["2026-07-15"]),
            history_dir=str(history_dir),
        )
    )
    assert "Daily Report Archive (20260715)" in replies[0]
    assert "daily content" in replies[0]

    # Omitted arg loads latest valid report from DI history_dir.
    replies.clear()
    asyncio.run(
        telegram_daily_report.cmd_daily_report(
            SimpleNamespace(),
            SimpleNamespace(args=[]),
            history_dir=str(history_dir),
        )
    )
    assert "Daily Report Archive (20260715)" in replies[0]
    assert "daily content" in replies[0]


def test_clear_strategy_history_timeout_releases_pending_confirmation(monkeypatch):
    from application.runtime_service import RuntimeCommandResult, RuntimeController
    from interfaces.telegram import system as telegram_system

    expired_messages = []

    async def fake_reply(update, text, **kwargs):
        return SimpleNamespace(message_id=77)

    async def fake_expire(message_id, text="expired"):
        expired_messages.append(message_id)

    monkeypatch.setattr(telegram_strategy, "wrap_reply", fake_reply)
    monkeypatch.setattr(telegram_strategy, "expire_conversation_message", fake_expire)

    handler = telegram_strategy.StrategyCommandHandler(_strategy_dependencies())
    context = SimpleNamespace(args=["20260630"], user_data={})

    state = asyncio.run(handler.cmd_clear_strategy_history(SimpleNamespace(), context))
    assert state == telegram_strategy.CLEAR_HISTORY_CONFIRM
    assert context.user_data[telegram_guards.PENDING_CONFIRMATION_KEY] == "clear_strategy_history"
    assert context.user_data["clear_history_msg_id"] == 77

    # Simulate timeout handler firing.
    end_state = asyncio.run(
        handler.clear_strategy_history_timeout(SimpleNamespace(), context)
    )
    assert end_state == telegram_strategy.ConversationHandler.END
    assert expired_messages == [77]
    assert telegram_guards.PENDING_CONFIRMATION_KEY not in context.user_data

    # Also verify TTL expiry unblocks /system_off even if timeout callback hasn't fired.
    telegram_guards.mark_runtime_confirmation_pending(
        context, "clear_strategy_history", timeout_seconds=60.0, now=100.0
    )
    assert telegram_guards.is_runtime_confirmation_pending(context, now=159.0) is True
    assert telegram_guards.is_runtime_confirmation_pending(context, now=160.0) is False
    assert telegram_guards.PENDING_CONFIRMATION_KEY not in context.user_data

    stop_calls = []
    replies = []
    controller = RuntimeController(
        start=lambda: RuntimeCommandResult(True, "ON"),
        stop=lambda: stop_calls.append("stop") or RuntimeCommandResult(True, "OFF"),
        is_running=lambda: True,
    )

    async def fake_sys_reply(update, text, **kwargs):
        replies.append(text)

    monkeypatch.setattr(telegram_system, "wrap_reply", fake_sys_reply)
    sys_handler = telegram_system.RuntimeCommandHandler(controller)
    telegram_guards.mark_runtime_confirmation_pending(
        context, "clear_strategy_history", timeout_seconds=0.0
    )
    asyncio.run(sys_handler.cmd_system_off(SimpleNamespace(), context))
    assert stop_calls == ["stop"]
    assert any("OFF" in r for r in replies)
