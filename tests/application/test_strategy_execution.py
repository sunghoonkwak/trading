import datetime as dt
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from application import strategy_execution as execution_service
from application.strategy_execution import StrategyExecutionDependencies
from domain.strategy import raoeo, rebalancing
from domain.strategy.base import OrderSide, StrategyOrder, StrategyStatus
from domain.strategy.constants import ORDER_TYPE_LIMIT, ORDER_TYPE_LOC


@pytest.fixture(autouse=True)
def strategy_dependencies(monkeypatch):
    """Test application behavior through injected ports, never legacy modules."""
    history = []
    load_config = lambda: {}
    portfolio = SimpleNamespace(
        get_portfolio_data=lambda force_refresh=False, scope="all": {"merged_data": {}}
    )
    broker = SimpleNamespace(
        get_strategy_broker_name=lambda: "kis",
        get_orderable_usd=lambda _symbol, _price: 0.0,
        place_order=lambda _order: (True, "Success"),
    )
    market_data = SimpleNamespace(
        fetch_price=lambda _ticker: 0.0,
        fetch_prices=lambda _tickers: {},
    )

    monkeypatch.setattr(execution_service, "strategy_broker", broker, raising=False)
    monkeypatch.setattr(execution_service, "market_data", market_data, raising=False)
    monkeypatch.setattr(execution_service, "get_portfolio_data", portfolio.get_portfolio_data, raising=False)
    monkeypatch.setattr(execution_service, "load_json", lambda *_args, **_kwargs: load_config(), raising=False)
    monkeypatch.setattr(execution_service, "save_json", lambda _file, data: True, raising=False)
    execution_service.configure_strategy_execution(
        StrategyExecutionDependencies(
            load_strategy_config=lambda: execution_service.load_json(None, default={}),
            load_history=lambda: history,
            save_history=lambda data: execution_service.save_json(None, data)
            or history.__setitem__(slice(None), data)
            or True,
            fetch_prices=lambda tickers: execution_service.market_data.fetch_prices(tickers),
            strategy_broker_name=lambda: execution_service.strategy_broker.get_strategy_broker_name(),
            get_orderable_usd=lambda symbol, price: execution_service.strategy_broker.get_orderable_usd(symbol, price),
            execute_order=lambda order: execution_service.strategy_broker.place_order(order),
            portfolio_reader_factory=lambda: SimpleNamespace(
                get_portfolio_data=execution_service.get_portfolio_data
            ),
            get_market_status=lambda _date: {
                "is_market_open": False,
                "message": "",
            },
        )
    )


def _targets_config():
    return {
        "TQQQ": {
            "seed": 1000,
            "duration": 1,
            "phase": [
                {
                    "name": "initial",
                    "threshold": 1.0,
                    "buy": [{"type": "normal", "ratio": 1.0}],
                    "sell": [],
                }
            ],
        }
    }


def _portfolio(cash_ticker_qty=100):
    return {
        "BIL": {"qty": cash_ticker_qty, "avg_price": 100.0, "cur_price": 100.0},
    }


def _calculate(cash_ticker_qty=100):
    orders, _ = raoeo.calculate_orders(
        targets_config=_targets_config(),
        portfolio=_portfolio(cash_ticker_qty=cash_ticker_qty),
        current_prices={"TQQQ": 100.0, "BIL": 100.0},
    )
    return orders


def _cash_funding(orderable_usd=0.0, cash_ticker_qty=100):
    return raoeo.calculate_cash_funding_order(
        orders=_calculate(cash_ticker_qty=cash_ticker_qty),
        portfolio=_portfolio(cash_ticker_qty=cash_ticker_qty),
        current_prices={"TQQQ": 100.0, "BIL": 100.0},
        cash_ticker="BIL",
        orderable_usd=orderable_usd,
    )


def _target_config(ticker, seed, duration, buy_rules, sell_profit=0.06):
    return {
        ticker: {
            "seed": seed,
            "duration": duration,
            "phase": [
                {
                    "name": "defensive",
                    "buy": buy_rules,
                    "sell": [{"type": "Limit", "ratio": 0.0, "profit": sell_profit}],
                }
            ],
        }
    }


def _fas_holding():
    return {"FAS": {"qty": 20, "avg_price": 133.99, "cur_price": 134.0}}


def _buy_orders(orders):
    return [order for order in orders if order.side == OrderSide.BUY]


def _successful_buy_history(ticker, qty, price, reason, target_budget):
    return [
        {
            "date": "2026-06-10",
            "raoeo": {
                "orders": [
                    {
                        "ticker": ticker,
                        "side": "BUY",
                        "qty": qty,
                        "price": price,
                        "reason": reason,
                        "success": True,
                        "target_budget": target_budget,
                    },
                ],
            },
        },
    ]


def test_standard_orders_do_not_automatically_sell_cash_ticker():
    orders = _calculate()

    cash_sales = [
        order for order in orders
        if order.symbol == "BIL" and order.side == OrderSide.SELL
    ]

    assert cash_sales == []


def test_raoeo_uses_broker_neutral_order_types():
    orders, _ = raoeo.calculate_orders(
        targets_config={
            "TQQQ": {
                "seed": 1000,
                "duration": 1,
                "phase": [
                    {
                        "name": "initial",
                        "threshold": 1.0,
                        "buy": [{"type": "normal", "ratio": 1.0}],
                        "sell": [
                            {"type": "Limit", "ratio": 0.5, "profit": 0.1},
                            {"type": "LOC", "ratio": 0.5, "profit": 0.2},
                        ],
                    }
                ],
            }
        },
        portfolio={"TQQQ": {"qty": 10, "avg_price": 100.0, "cur_price": 100.0}},
        current_prices={"TQQQ": 100.0},
    )

    sell_orders = [order for order in orders if order.side == OrderSide.SELL]
    buy_orders = [order for order in orders if order.side == OrderSide.BUY]

    assert [order.order_type for order in sell_orders] == [
        ORDER_TYPE_LIMIT,
        ORDER_TYPE_LOC,
    ]
    assert buy_orders[0].order_type == ORDER_TYPE_LOC


def test_cash_funding_sell_uses_full_buy_budget_without_orderable_usd():
    cash_sell, info = _cash_funding()

    assert cash_sell.quantity == 10
    assert cash_sell.price == 99.0
    assert cash_sell.order_type == ORDER_TYPE_LIMIT
    assert info["required"] is True


def test_cash_funding_sell_only_funds_shortfall_after_orderable_usd():
    cash_sell, info = _cash_funding(orderable_usd=500.0)

    assert cash_sell.quantity == 5
    assert "$989.91" in cash_sell.reason
    assert "$500.00" in cash_sell.reason
    assert "$489.91" in cash_sell.reason
    assert info["shortfall"] == 489.91


def test_cash_funding_sell_is_skipped_when_orderable_usd_covers_buys():
    cash_sell, info = _cash_funding(orderable_usd=1000.0)

    assert cash_sell is None
    assert info["required"] is False


def test_cash_funding_fails_when_holding_cannot_cover_shortfall():
    cash_sell, info = _cash_funding(cash_ticker_qty=3)

    assert cash_sell is None
    assert info["required"] is True
    assert "Insufficient" in info["error"]


def test_successful_buy_reuses_unspent_budget_next_day():
    targets_config = _target_config(
        "SOXL",
        seed=1000,
        duration=1,
        buy_rules=[{"type": "normal", "ratio": 1.0}],
        sell_profit=0.1,
    )
    history_data = _successful_buy_history(
        "SOXL",
        qty=3,
        price=266.63,
        reason="Buy Normal",
        target_budget=1000.0,
    )

    orders, info = raoeo.calculate_orders(
        targets_config=targets_config,
        portfolio={"SOXL": {"qty": 1, "avg_price": 242.4, "cur_price": 240.0}},
        current_prices={"SOXL": 240.0},
        history_data=history_data,
        today_date="2026-06-02",
    )

    buy_order = _buy_orders(orders)[0]
    assert buy_order.quantity == 4
    assert buy_order.target_budget == 1200.11
    assert info["ticker_info"]["SOXL"]["budget_carryover"] == 200.11


def test_skipped_buy_budget_returns_to_next_day_budget_pool():
    targets_config = _target_config(
        "FAS",
        seed=10000,
        duration=60,
        buy_rules=[{"type": "normal", "ratio": 1.0, "price_percent_cap": 0.06}],
    )
    history_data = [
        {
            "date": "2026-06-10",
            "raoeo": {
                "orders": [],
                "skipped_buy_budgets": {"FAS": 83.33},
            },
        }
    ]

    orders, info = raoeo.calculate_orders(
        targets_config=targets_config,
        portfolio=_fas_holding(),
        current_prices={"FAS": 134.0},
        history_data=history_data,
        today_date="2026-06-11",
    )

    buy_orders = _buy_orders(orders)

    assert [(order.reason, order.quantity) for order in buy_orders] == [
        ("Buy Normal", 1),
    ]
    assert buy_orders[0].target_budget == 250.0
    assert info["ticker_info"]["FAS"]["budget_carryover"] == 83.33

def _open_market(monkeypatch):
    dependencies = execution_service._require_dependencies()
    execution_service.configure_strategy_execution(
        StrategyExecutionDependencies(
            load_strategy_config=dependencies.load_strategy_config,
            load_history=dependencies.load_history,
            save_history=dependencies.save_history,
            fetch_prices=dependencies.fetch_prices,
            strategy_broker_name=dependencies.strategy_broker_name,
            get_orderable_usd=dependencies.get_orderable_usd,
            execute_order=dependencies.execute_order,
            portfolio_reader_factory=dependencies.portfolio_reader_factory,
            get_market_status=lambda _date: {
                "is_market_open": True,
                "message": "",
            },
        )
    )

def test_run_raoeo_stops_before_market_data_on_weekend(monkeypatch):
    class FrozenDateTime:
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 7, 4, 8, 12, 4, tzinfo=tz)

    config = {
        "raoeo": {
            "enabled": True,
            "targets": {
                "TQQQ": {
                    "enabled": True,
                    "seed": 1000,
                    "duration": 1,
                    "phase": [{
                        "name": "initial",
                        "threshold": 1.0,
                        "buy": [{"type": "normal", "ratio": 1.0}],
                        "sell": [],
                    }],
                },
            },
        },
    }
    monkeypatch.setattr(execution_service, "datetime", FrozenDateTime)
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False: (_ for _ in ()).throw(
            AssertionError("weekend run must not fetch market data")
        ),
    )

    report = execution_service.run_raoeo_strategy(execute=False)

    assert report["status"] == StrategyStatus.NON_MARKET_TIME


def _buy_order():
    return StrategyOrder(
        symbol="TQQQ",
        side=OrderSide.BUY,
        quantity=10,
        price=100.0,
        reason="Buy Normal",
    )


def test_prepare_cash_funding_uses_pending_raoeo_orders(monkeypatch):
    report = {"pending_orders": [_buy_order()]}
    requested = []
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_orderable_usd",
        lambda symbol, price: requested.append((symbol, price)) or 100.0,
    )
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False, include_cash_ticker=False: (
            {"BIL": {"qty": 20, "cur_price": 100.0}},
            {"BIL": 100.0},
        ),
    )
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: {"cash_ticker": "BIL"},
    )

    order, info = execution_service.prepare_raoeo_cash_funding(report)

    assert info["required"] is True
    assert info["orderable_usd"] == 100.0
    assert order.symbol == "BIL"
    assert order.quantity == 10
    assert requested == [("TQQQ", 100.0)]


def test_legacy_runtime_uses_the_legacy_history_adapter(monkeypatch):
    expected_history = [{"date": "2026-07-15"}]
    monkeypatch.setattr(execution_service, "_load_history", lambda: expected_history)

    assert execution_service._legacy_runtime().history_service().load_history() == (
        expected_history
    )


def test_legacy_raoeo_run_reads_the_configured_history_port():
    dependencies = execution_service._require_dependencies()
    execution_service.configure_strategy_execution(
        replace(
            dependencies,
            load_strategy_config=lambda: {
                "raoeo": {"targets": {"TQQQ": {"enabled": True}}}
            },
            load_history=lambda: [],
            get_market_status=lambda _date: {
                "is_market_open": False,
                "message": "closed",
            },
        )
    )

    report = execution_service.run_raoeo_strategy(execute=False)

    assert report["status"] == StrategyStatus.NON_MARKET_TIME


def test_get_market_data_uses_configured_broker_as_portfolio_scope(monkeypatch):
    requested = []

    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_strategy_broker_name",
        lambda: "toss",
    )
    monkeypatch.setattr(
        "application.strategy_execution.get_portfolio_data",
        lambda force_refresh=False, scope="all": requested.append(
            (force_refresh, scope)
        ) or {"merged_data": {"AAPL": {"qty": 2, "cur_price": 160.0}}},
    )
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: {
            "raoeo": {"targets": {}},
            "value_averaging": {"targets": {}},
            "rebalancing": {"assets": []},
        },
    )

    holdings, prices = execution_service.get_market_data(force_refresh=True)

    assert holdings == {"AAPL": {"qty": 2, "cur_price": 160.0}}
    assert prices == {}
    assert requested == [(True, "toss")]


def test_get_market_data_uses_holding_price_before_rest_price(monkeypatch):
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_strategy_broker_name",
        lambda: "toss",
    )
    monkeypatch.setattr(
        "application.strategy_execution.get_portfolio_data",
        lambda force_refresh=False, scope="all": {
            "merged_data": {"AAPL": {"qty": 2, "cur_price": 160.0}},
        },
    )
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: {
            "raoeo": {"targets": {"AAPL": {"enabled": True}}},
            "value_averaging": {"targets": {}},
            "rebalancing": {"assets": []},
        },
    )
    monkeypatch.setattr(
        execution_service.market_data,
        "fetch_price",
        lambda ticker: (_ for _ in ()).throw(
            AssertionError("holding cur_price should avoid REST price lookup")
        ),
    )

    holdings, prices = execution_service.get_market_data(force_refresh=True)

    assert holdings == {"AAPL": {"qty": 2, "cur_price": 160.0}}
    assert prices == {"AAPL": 160.0}


def test_get_market_data_fetches_missing_prices_in_batch(monkeypatch):
    requested = []
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_strategy_broker_name",
        lambda: "toss",
    )
    monkeypatch.setattr(
        "application.strategy_execution.get_portfolio_data",
        lambda force_refresh=False, scope="all": {
            "merged_data": {"AAPL": {"qty": 2, "cur_price": 0.0}},
        },
    )
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: {
            "raoeo": {"targets": {"AAPL": {"enabled": True}}},
            "value_averaging": {"targets": {"MSFT": {"enabled": True}}},
            "rebalancing": {"assets": []},
        },
    )
    monkeypatch.setattr(
        execution_service.market_data,
        "fetch_prices",
        lambda tickers: requested.append(set(tickers)) or {
            "AAPL": 160.0,
            "MSFT": 420.0,
        },
    )
    monkeypatch.setattr(
        execution_service.market_data,
        "fetch_price",
        lambda ticker: (_ for _ in ()).throw(
            AssertionError("single KIS price lookup should not be used first")
        ),
    )

    holdings, prices = execution_service.get_market_data(force_refresh=True)

    assert holdings == {"AAPL": {"qty": 2, "cur_price": 0.0}}
    assert prices == {"AAPL": 160.0, "MSFT": 420.0}
    assert requested == [{"AAPL", "MSFT"}]


def test_prepare_cash_funding_reuses_report_market_data(monkeypatch):
    report = {
        "pending_orders": [_buy_order()],
        "info": {
            "holdings": {"BIL": {"qty": 20, "cur_price": 100.0}},
            "current_prices": {"BIL": 100.0},
        },
    }
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_orderable_usd",
        lambda symbol, price: 100.0,
    )
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False, include_cash_ticker=False: (_ for _ in ()).throw(
            AssertionError("report market data should be reused")
        ),
    )
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: {"cash_ticker": "BIL"},
    )

    order, info = execution_service.prepare_raoeo_cash_funding(report)

    assert info["required"] is True
    assert order.symbol == "BIL"


def test_prepare_cash_funding_reuses_toss_usd_cash_as_orderable_usd(monkeypatch):
    report = {
        "pending_orders": [_buy_order()],
        "info": {
            "holdings": {
                "BIL": {"qty": 20, "cur_price": 100.0},
                "USD cash": {"type": "CASH", "qty": 100.0},
            },
            "current_prices": {"BIL": 100.0},
        },
    }
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_strategy_broker_name",
        lambda: "toss",
    )
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_orderable_usd",
        lambda symbol, price: (_ for _ in ()).throw(
            AssertionError("Toss USD cash should avoid a second buying-power call")
        ),
    )
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: {"cash_ticker": "BIL"},
    )

    order, info = execution_service.prepare_raoeo_cash_funding(report)

    assert info["orderable_usd"] == 100.0
    assert order.symbol == "BIL"


def test_execute_cash_funding_does_not_submit_strategy_orders_on_failure(monkeypatch):
    funding_order = StrategyOrder(
        symbol="BIL",
        side=OrderSide.SELL,
        quantity=10,
        price=99.0,
        reason="Fund RAOEO Buys",
    )
    monkeypatch.setattr(
        execution_service.StrategyExecutionRuntime,
        "prepare_cash_funding",
        lambda _self, report=None, context=None: (funding_order, {"required": True}),
    )
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "place_order",
        lambda order: (False, "rejected"),
    )
    slept = []
    monkeypatch.setattr(execution_service.time, "sleep", lambda seconds: slept.append(seconds))

    result, info = execution_service.execute_raoeo_cash_funding()

    assert result["success"] is False
    assert result["order"] is funding_order
    assert slept == []


def test_cash_funding_results_are_stored_separately_from_retry_orders(monkeypatch):
    saved = {}
    monkeypatch.setattr(
        execution_service,
        "_load_history",
        lambda: [{"date": "2026-05-27", "raoeo": {"orders": []}}],
    )
    monkeypatch.setattr(
        execution_service,
        "save_json",
        lambda file_type, data: saved.setdefault("history", data),
    )
    result = {
        "order": StrategyOrder("BIL", OrderSide.SELL, 2, 99.0, "cash funding"),
        "success": False,
        "message": "rejected",
    }

    execution_service.save_raoeo_cash_funding_result("2026-05-27", result)

    raoeo_history = saved["history"][0]["raoeo"]
    assert raoeo_history["orders"] == []
    assert raoeo_history["cash_funding_results"][0]["ticker"] == "BIL"
    assert raoeo_history["cash_funding_results"][0]["success"] is False


def test_strategy_history_update_preserves_manual_cash_funding_results(monkeypatch):
    existing_funding = [{"ticker": "BIL", "success": True}]
    saved = {}
    monkeypatch.setattr(
        execution_service,
        "_load_history",
        lambda: [{
            "date": "2026-05-27",
            "raoeo": {
                "orders": [],
                "cash_funding_results": existing_funding,
            },
        }],
    )
    monkeypatch.setattr(
        execution_service,
        "save_json",
        lambda file_type, data: saved.setdefault("history", data),
    )

    execution_service._save_strategy_to_history(
        "2026-05-27",
        "raoeo",
        {"orders": [{"ticker": "TQQQ"}]},
    )

    assert (
        saved["history"][0]["raoeo"]["cash_funding_results"]
        == existing_funding
    )


def test_run_raoeo_persists_skipped_buy_budget_history(monkeypatch):
    saved = {}
    config = {
        "raoeo": {
            "enabled": True,
            "targets": {
                "FAS": {
                    "enabled": True,
                    "seed": 10000,
                    "duration": 60,
                    "phase": [{"name": "defensive", "buy": [], "sell": []}],
                }
            },
        }
    }
    _open_market(monkeypatch)
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_strategy_broker_name",
        lambda: "toss",
    )
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(execution_service, "load_json", lambda file_type, default=None: config)
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False: ({}, {"FAS": 134.0}),
    )
    monkeypatch.setattr(
        execution_service.raoeo,
        "calculate_orders",
        lambda **kwargs: (
            [],
            {
                "ticker_info": {},
                "skipped_buy_budgets": {"FAS": 83.33},
            },
        ),
    )
    monkeypatch.setattr(
        execution_service,
        "save_json",
        lambda file_type, data: saved.setdefault("history", data),
    )

    report = execution_service.run_raoeo_strategy(execute=True)

    assert report["status"].value == "skipped"
    assert saved["history"][0]["raoeo"]["orders"] == []
    assert saved["history"][0]["raoeo"]["skipped_buy_budgets"] == {"FAS": 83.33}


def test_raoeo_history_does_not_retry_ambiguous_order(monkeypatch):
    report = {
        "status": StrategyStatus.PARTIAL,
        "orders": [],
        "succeeded_orders": [],
        "pending_orders": [],
        "info": {},
    }
    history = {
        "orders": [
            {
                "ticker": "TQQQ",
                "side": "BUY",
                "qty": 1,
                "price": 100.0,
                "success": False,
                "ambiguous": True,
                "message": "[AMBIGUOUS] broker timeout",
                "correlation_id": "order-1",
            }
        ]
    }

    execution_service._handle_raoeo_history(
        report,
        history,
        execute=True,
        market_status={"is_market_open": True},
        today_str="2026-07-12",
        order_report_service=execution_service.OrderReportService(
            execute_order=lambda _order: (_ for _ in ()).throw(
                AssertionError("ambiguous orders must not retry")
            )
        ),
        history_service=execution_service.StrategyHistoryService(
            load=lambda: [], save=lambda _history: True
        ),
    )

    assert report["status"] == StrategyStatus.ERROR
    assert report["pending_orders"] == []
    assert report["error"] == "Ambiguous order outcome requires reconciliation."


def test_retry_keeps_previously_succeeded_orders_in_report():
    succeeded = StrategyOrder("SOXL", OrderSide.BUY, 1, 10.0)
    failed = StrategyOrder("TQQQ", OrderSide.BUY, 1, 20.0)
    saved = []
    report = {
        "status": StrategyStatus.PARTIAL,
        "orders": [],
        "succeeded_orders": [],
        "pending_orders": [],
        "info": {},
    }

    execution_service._retry_failed_history_orders(
        report,
        "raoeo",
        "2026-07-11",
        [succeeded],
        [failed],
        history_service=execution_service.StrategyHistoryService(
            load=lambda: [],
            save=lambda history: saved.append(history) or True,
        ),
        order_report_service=execution_service.OrderReportService(
            execute_order=lambda _order: (True, "accepted")
        ),
    )

    assert report["succeeded_orders"] == [succeeded, failed]
    assert report["pending_orders"] == []
    assert saved[-1][0]["raoeo"]["orders"][0]["success"] is True


def test_run_va_with_all_targets_disabled_stops_before_history(monkeypatch):
    config = {
        "value_averaging": {
            "enabled": True,
            "targets": {
                "QLD": {"enabled": False},
                "TQQQ": {"enabled": False},
            },
        },
    }
    _open_market(monkeypatch)
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        execution_service,
        "_load_history",
        lambda: (_ for _ in ()).throw(
            AssertionError("disabled VA must not check history")
        ),
    )
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False: (_ for _ in ()).throw(
            AssertionError("disabled VA must not fetch market data")
        ),
    )

    report = execution_service.run_va_strategy(execute=False)

    assert report["status"].value == "disabled"


def test_run_va_reuses_empty_order_history_without_fetching_data(monkeypatch):
    class FrozenDateTime:
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 6, 17, 8, 12, 4, tzinfo=tz)

    config = {
        "value_averaging": {
            "enabled": True,
            "targets": {
                "QLD": {"enabled": True},
            },
        },
    }
    history = [{
        "date": "2026-06-17",
        "va": {
            "time": "08:12:04",
            "status": "skipped",
            "orders": [],
            "targets_context": {"QLD": {"day_count": 3}},
            },
        }]
    monkeypatch.setattr(execution_service, "datetime", FrozenDateTime)
    _open_market(monkeypatch)
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(execution_service, "_load_history", lambda: history)
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False: (_ for _ in ()).throw(
            AssertionError("VA history reuse must not fetch market data")
        ),
    )

    report = execution_service.run_va_strategy(execute=False)

    assert report["status"].value == "skipped"
    assert report["orders"] == []
    assert report["pending_orders"] == []
    assert report["info"]["targets_context"] == {"QLD": {"day_count": 3}}

def test_rebalancing_uses_orderable_usd_instead_of_portfolio_cash():
    config = {
        "seed": 2000,
        "assets": [
            {"ticker": "TQQQ", "target_weight": 0.5},
            {"ticker": "SCHD", "target_weight": 0.5},
        ],
        "rebalance_threshold": 0.05,
    }
    portfolio = {
        "TQQQ": {"qty": 10, "cur_price": 100.0, "avg_price": 100.0},
        "SCHD": {"qty": 0, "cur_price": 100.0, "avg_price": 0.0},
        "USD cash": {"qty": 0.0},
    }

    orders, info = rebalancing.calculate_orders(
        config=config,
        portfolio=portfolio,
        current_prices={"TQQQ": 100.0, "SCHD": 100.0},
        orderable_usd=1000.0,
    )

    assert any(order.symbol == "SCHD" for order in orders)
    assert info["orderable_usd"] == 1000.0


def test_run_raoeo_does_not_automatically_query_or_sell_cash_ticker(monkeypatch):
    config = {
        "cash_ticker": "BIL",
        "raoeo": {
            "enabled": True,
            "targets": {
                "TQQQ": {
                    "enabled": True,
                    "seed": 1000,
                    "duration": 1,
                    "phase": [{
                        "name": "initial",
                        "threshold": 1.0,
                        "buy": [{"type": "normal", "ratio": 1.0}],
                        "sell": [],
                    }],
                },
            },
        },
    }
    _open_market(monkeypatch)
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False: (
            {"BIL": {"qty": 100, "cur_price": 100.0}},
            {"TQQQ": 100.0, "BIL": 100.0},
        ),
    )
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_orderable_usd",
        lambda symbol, price: (_ for _ in ()).throw(
            AssertionError("automatic RAOEO execution must not fund cash")
        ),
    )

    report = execution_service.run_raoeo_strategy(execute=False)

    assert not any(
        order.symbol == "BIL" and order.side == OrderSide.SELL
        for order in report["orders"]
    )


def test_raoeo_reservation_ignores_buy_disabled_targets():
    config = {
        "raoeo": {
            "targets": {
                "TQQQ": {"enabled": True, "seed": 1000, "duration": 10},
                "SOXL": {
                    "enabled": {"buy": True, "sell": False},
                    "seed": 2000,
                    "duration": 10,
                },
                "FAS": {
                    "enabled": {"buy": False, "sell": True},
                    "seed": 3000,
                    "duration": 10,
                },
                "UPRO": {
                    "enabled": {"buy": False, "sell": False},
                    "seed": 4000,
                    "duration": 10,
                },
            }
        }
    }

    assert execution_service._calculate_raoeo_reserved_cash(config) == 300.0


def test_run_rebalancing_passes_api_orderable_usd_to_calculation(monkeypatch):
    config = {
        "raoeo": {"targets": {}},
        "rebalancing": {
            "enabled": True,
            "seed": 1000,
            "assets": [{"ticker": "TQQQ", "target_weight": 1.0}],
        },
    }
    received = {}
    _open_market(monkeypatch)
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False: ({}, {"TQQQ": 100.0}),
    )
    monkeypatch.setattr(
        execution_service.strategy_broker,
        "get_orderable_usd",
        lambda symbol, price: 3023.49,
    )

    def fake_calculate_orders(**kwargs):
        received.update(kwargs)
        return [], {}

    monkeypatch.setattr(
        execution_service.rebalancing,
        "calculate_orders",
        fake_calculate_orders,
    )

    execution_service.run_rebalancing_strategy(execute=False)

    assert received["orderable_usd"] == 3023.49


def test_run_va_strategy_can_reuse_market_snapshot(monkeypatch):
    config = {
        "value_averaging": {
            "enabled": True,
            "targets": {"AAPL": {"enabled": True}},
        },
    }
    received = {}
    _open_market(monkeypatch)
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        execution_service,
        "get_market_data",
        lambda force_refresh=False: (_ for _ in ()).throw(
            AssertionError("provided market snapshot should be reused")
        ),
    )

    def fake_calculate_orders(**kwargs):
        received.update(kwargs)
        return [], {"AAPL": {"day_count": 1}}

    monkeypatch.setattr(
        execution_service.value_averaging,
        "calculate_orders",
        fake_calculate_orders,
    )
    monkeypatch.setattr(
        execution_service,
        "_save_strategy_to_history",
        lambda *args, **kwargs: None,
    )

    execution_service.run_va_strategy(
        execute=False,
        market_snapshot=({"AAPL": {"qty": 2}}, {"AAPL": 160.0}),
    )

    assert received["portfolio"] == {"AAPL": {"qty": 2}}
    assert received["current_prices"] == {"AAPL": 160.0}


def test_run_strategy_suite_reuses_context_for_raoeo_and_va(monkeypatch):
    config = {
        "raoeo": {
            "enabled": True,
            "targets": {
                "AAPL": {
                    "enabled": True,
                    "seed": 1200,
                    "duration": 12,
                    "phase": [{
                        "name": "initial",
                        "threshold": 1.0,
                        "buy": [],
                        "sell": [],
                    }],
                },
            },
        },
        "value_averaging": {
            "enabled": True,
            "targets": {"MSFT": {"enabled": True}},
        },
    }
    portfolio_calls = []
    va_received = {}
    _open_market(monkeypatch)
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        "application.strategy_execution.get_portfolio_data",
        lambda force_refresh=False, scope="all": portfolio_calls.append(
            (force_refresh, scope)
        ) or {
            "merged_data": {
                "AAPL": {"qty": 0, "cur_price": 160.0, "avg_price": 0.0},
                "MSFT": {"qty": 0, "cur_price": 420.0, "avg_price": 0.0},
            },
        },
    )

    def fake_va_calculate_orders(**kwargs):
        va_received.update(kwargs)
        return [], {"MSFT": {"day_count": 1}}

    monkeypatch.setattr(
        execution_service.value_averaging,
        "calculate_orders",
        fake_va_calculate_orders,
    )
    monkeypatch.setattr(
        execution_service,
        "_save_strategy_to_history",
        lambda *args, **kwargs: None,
    )

    raoeo_report, va_report = execution_service.run_strategy_suite(execute=False)

    assert raoeo_report["info"]["holdings"] is va_received["portfolio"]
    assert raoeo_report["info"]["current_prices"] is va_received["current_prices"]
    assert va_report["status"] == StrategyStatus.SKIPPED
    assert len(portfolio_calls) == 1
    assert portfolio_calls[0][0] is True


def test_run_va_dry_run_does_not_persist_history(monkeypatch):
    config = {
        "value_averaging": {
            "enabled": True,
            "targets": {"AAPL": {"enabled": True}},
        },
    }
    saved = []
    _open_market(monkeypatch)
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        execution_service,
        "save_json",
        lambda _file, data: saved.append(data) or True,
    )
    preview_order = StrategyOrder(
        "AAPL",
        OrderSide.BUY,
        1,
        160.0,
        order_type=ORDER_TYPE_LOC,
    )
    monkeypatch.setattr(
        execution_service.value_averaging,
        "calculate_orders",
        lambda **_kwargs: ([preview_order], {"AAPL": {"day_count": 1}}),
    )

    dry_report = execution_service.run_va_strategy(
        execute=False,
        market_snapshot=({"AAPL": {"qty": 2}}, {"AAPL": 160.0}),
    )

    assert dry_report["status"] == StrategyStatus.SKIPPED
    assert dry_report["orders"] == [preview_order]
    assert saved == []


def test_run_va_execute_with_no_orders_persists_targets_context(monkeypatch):
    config = {
        "value_averaging": {
            "enabled": True,
            "targets": {"AAPL": {"enabled": True}},
        },
    }
    saved = []
    _open_market(monkeypatch)
    monkeypatch.setattr(execution_service, "_load_history", lambda: [])
    monkeypatch.setattr(
        execution_service,
        "load_json",
        lambda file_type, default=None: config,
    )
    monkeypatch.setattr(
        execution_service,
        "save_json",
        lambda _file, data: saved.append(data) or True,
    )
    monkeypatch.setattr(
        execution_service.value_averaging,
        "calculate_orders",
        lambda **_kwargs: ([], {"AAPL": {"day_count": 3}}),
    )

    report = execution_service.run_va_strategy(
        execute=True,
        market_snapshot=({"AAPL": {"qty": 2}}, {"AAPL": 160.0}),
    )

    assert report["status"] == StrategyStatus.SKIPPED
    assert len(saved) == 1
    assert saved[0][0]["va"]["targets_context"] == {"AAPL": {"day_count": 3}}
