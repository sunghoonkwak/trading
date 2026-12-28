"""Regression tests for strategy-order lifecycle tracking and attribution."""

from __future__ import annotations

import copy
import sys
import threading
import time
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from application.order_lifecycle_service import (
    BrokerOrderEvent,
    OrderLifecycleService,
)
from application.order_report_service import OrderReportService
from application.strategy_run_service import StrategyHistoryService
from application.strategy_runners import build_base_report, submit_strategy_orders
from domain.strategy.base import OrderSide, StrategyOrder


class _MemoryHistoryStore:
    def __init__(self, initial=None):
        self.data = copy.deepcopy(initial) if initial is not None else []
        self.saves = 0

    def load(self):
        return copy.deepcopy(self.data)

    def save(self, updated):
        self.data = copy.deepcopy(updated)
        self.saves += 1
        return True


def _sample_v2_history():
    return [
        {
            "date": "2026-12-28",
            "brokers": {
                "toss": {
                    "raoeo": {
                        "time": "09:30:00",
                        "status": "executed",
                        "orders": [
                            {
                                "ticker": "SOXL",
                                "side": "BUY",
                                "qty": 10,
                                "price": 25.4,
                                "order_type": "LOC",
                                "reason": "RAOEO Buy",
                                "success": True,
                                "message": "Success",
                                "ambiguous": False,
                                "correlation_id": "corr-toss-1",
                                "broker_order_id": "toss-ord-abc123",
                                "execution_status": "SUBMITTED",
                            }
                        ],
                        "cash_funding_results": [
                            {
                                "ticker": "TLTW",
                                "side": "SELL",
                                "qty": 4,
                                "price": 23.0,
                                "order_type": "LIMIT",
                                "reason": "RAOEO Cash Funding",
                                "success": True,
                                "message": "Success",
                                "ambiguous": False,
                                "correlation_id": "corr-fund-1",
                                "broker_order_id": "toss-fund-xyz",
                                "execution_status": "SUBMITTED",
                            }
                        ],
                    }
                },
                "kis": {
                    "va": {
                        "time": "09:30:00",
                        "status": "executed",
                        "orders": [
                            {
                                "ticker": "QQQM",
                                "side": "BUY",
                                "qty": 10,
                                "price": 200.0,
                                "order_type": "LOC",
                                "reason": "VA Buy",
                                "success": True,
                                "message": "Success",
                                "ambiguous": False,
                                "correlation_id": "corr-kis-1",
                                "broker_order_id": "0030123456",
                                "execution_status": "SUBMITTED",
                            }
                        ],
                    }
                },
            },
        }
    ]


def test_toss_cumulative_lifecycle_open_partial_fill_and_manual_distinction():
    store = _MemoryHistoryStore(_sample_v2_history())
    service = OrderLifecycleService(
        load=store.load,
        save=store.save,
        now_provider=lambda: "2026-12-28T23:31:00+09:00",
    )

    # Unmatched manual order returns None and does not write
    manual = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="manual-order-999",
            event_type="FILL",
            filled_qty=5,
            filled_price=100.0,
            is_cumulative=True,
        )
    )
    assert manual is None
    assert store.saves == 0

    # Strategy OPEN -> PARTIAL_FILL -> FILL
    open_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-ord-abc123",
            event_type="OPEN",
            filled_qty=0,
            is_cumulative=True,
            event_time="2026-12-28T23:30:01+09:00",
        )
    )
    assert open_attr is not None
    assert open_attr.label == "RAOEO"
    assert open_attr.execution_status == "OPEN"

    partial_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-ord-abc123",
            event_type="PARTIAL_FILL",
            filled_qty=4,
            filled_price=25.20,
            is_cumulative=True,
            filled_amount=100.8,
            commission=0.1,
            tax=0.0,
            event_time="2026-12-28T23:35:00+09:00",
        )
    )
    assert partial_attr is not None
    assert partial_attr.execution_status == "PARTIAL_FILLED"

    fill_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-ord-abc123",
            event_type="FILL",
            filled_qty=10,
            filled_price=25.35,
            is_cumulative=True,
            filled_amount=253.5,
            commission=0.25,
            tax=0.0,
            event_time="2026-12-29T06:00:01+09:00",
        )
    )
    assert fill_attr is not None
    assert fill_attr.execution_status == "FILLED"

    order_record = store.data[0]["brokers"]["toss"]["raoeo"]["orders"][0]
    assert order_record["execution_status"] == "FILLED"
    assert order_record["filled_qty"] == 10
    assert order_record["avg_filled_price"] == 25.35
    assert order_record["filled_amount"] == 253.5
    assert order_record["commission"] == 0.25
    assert order_record["tax"] == 0
    assert order_record["filled_at"] == "2026-12-29T06:00:01+09:00"

    # Out-of-order stale OPEN does not regress FILLED
    stale_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-ord-abc123",
            event_type="OPEN",
            filled_qty=0,
            is_cumulative=True,
        )
    )
    assert stale_attr is not None
    assert stale_attr.execution_status == "FILLED"
    assert store.data[0]["brokers"]["toss"]["raoeo"]["orders"][0]["filled_qty"] == 10


def test_toss_partial_fill_then_cancel_preserves_partial_fill_metrics():
    store = _MemoryHistoryStore(_sample_v2_history())
    service = OrderLifecycleService(load=store.load, save=store.save)

    service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-ord-abc123",
            event_type="PARTIAL_FILL",
            filled_qty=3,
            filled_price=25.10,
            is_cumulative=True,
        )
    )
    cancel_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-ord-abc123",
            event_type="CANCELED",
            filled_qty=3,
            filled_price=25.10,
            is_cumulative=True,
            canceled_at="2026-12-29T06:00:05+09:00",
        )
    )

    assert cancel_attr is not None
    assert cancel_attr.execution_status == "CANCELED"
    order_record = store.data[0]["brokers"]["toss"]["raoeo"]["orders"][0]
    assert order_record["filled_qty"] == 3
    assert order_record["avg_filled_price"] == 25.1
    assert order_record["canceled_at"] == "2026-12-29T06:00:05+09:00"


def test_cash_funding_order_is_attributed_to_cash_funding():
    store = _MemoryHistoryStore(_sample_v2_history())
    service = OrderLifecycleService(load=store.load, save=store.save)

    attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-fund-xyz",
            event_type="FILL",
            filled_qty=4,
            filled_price=23.15,
            is_cumulative=True,
            filled_amount=92.6,
        )
    )

    assert attr is not None
    assert attr.strategy_key == "cash_funding"
    assert attr.label == "CASH_FUNDING"
    funding = store.data[0]["brokers"]["toss"]["raoeo"]["cash_funding_results"][0]
    assert funding["execution_status"] == "FILLED"
    assert funding["avg_filled_price"] == 23.15


def test_kis_incremental_fills_normalize_order_id_deduplicate_and_average_price():
    store = _MemoryHistoryStore(_sample_v2_history())
    service = OrderLifecycleService(load=store.load, save=store.save)

    # First partial fill (without leading zeros!)
    first = service.record_broker_event(
        BrokerOrderEvent(
            broker="kis",
            order_id="30123456",
            event_type="FILL",
            filled_qty=3,
            filled_price=25.0,
            is_cumulative=False,
            event_time="2026-12-28T23:31:00+09:00",
            fill_key="0030123456:103100:3:25.0",
        )
    )
    assert first is not None
    assert first.label == "VA"
    assert first.execution_status == "PARTIAL_FILLED"

    # Duplicate fill_key is ignored (no double counting)
    service.record_broker_event(
        BrokerOrderEvent(
            broker="kis",
            order_id="0030123456",
            event_type="FILL",
            filled_qty=3,
            filled_price=25.0,
            is_cumulative=False,
            event_time="2026-12-28T23:31:00+09:00",
            fill_key="0030123456:103100:3:25.0",
        )
    )
    order_record = store.data[0]["brokers"]["kis"]["va"]["orders"][0]
    assert order_record["filled_qty"] == 3
    assert len(order_record["fills"]) == 1

    # Second fill completes all 10 shares: (3*25 + 7*26) / 10 = 25.7
    second = service.record_broker_event(
        BrokerOrderEvent(
            broker="kis",
            order_id="0030123456",
            event_type="FILL",
            filled_qty=7,
            filled_price=26.0,
            is_cumulative=False,
            event_time="2026-12-28T23:32:00+09:00",
            fill_key="0030123456:103200:7:26.0",
        )
    )
    assert second is not None
    assert second.execution_status == "FILLED"
    order_record = store.data[0]["brokers"]["kis"]["va"]["orders"][0]
    assert order_record["filled_qty"] == 10
    assert order_record["avg_filled_price"] == 25.7
    assert order_record["filled_amount"] == 257
    assert len(order_record["fills"]) == 2


def test_kis_ooder_no_links_externally_modified_order_and_tracks_subsequent_fill():
    store = _MemoryHistoryStore(_sample_v2_history())
    service = OrderLifecycleService(load=store.load, save=store.save)

    mod_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="kis",
            order_id="0030999999",
            original_order_id="0030123456",
            event_type="REPLACED",
        )
    )
    assert mod_attr is not None
    assert mod_attr.label == "VA"

    # Subsequent fill arrives under the new modified order number
    fill_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="kis",
            order_id="0030999999",
            event_type="FILL",
            filled_qty=10,
            filled_price=199.5,
            is_cumulative=False,
            fill_key="0030999999:110000:10:199.5",
        )
    )
    assert fill_attr is not None
    assert fill_attr.execution_status == "FILLED"
    order_record = store.data[0]["brokers"]["kis"]["va"]["orders"][0]
    assert order_record["broker_order_id"] == "0030999999"
    assert order_record["previous_broker_order_ids"] == ["0030123456"]
    assert order_record["avg_filled_price"] == 199.5


def test_link_replaced_order_tracks_toss_modify_new_order_id():
    store = _MemoryHistoryStore(_sample_v2_history())
    service = OrderLifecycleService(load=store.load, save=store.save)

    linked = service.link_replaced_order("toss", "toss-ord-abc123", "toss-ord-new789")
    assert linked is not None
    assert linked.label == "RAOEO"

    fill_attr = service.record_broker_event(
        BrokerOrderEvent(
            broker="toss",
            order_id="toss-ord-new789",
            event_type="FILL",
            filled_qty=10,
            filled_price=25.0,
            is_cumulative=True,
        )
    )
    assert fill_attr is not None
    assert fill_attr.execution_status == "FILLED"
    order_record = store.data[0]["brokers"]["toss"]["raoeo"]["orders"][0]
    assert order_record["broker_order_id"] == "toss-ord-new789"
    assert order_record["previous_broker_order_ids"] == ["toss-ord-abc123"]


def test_submit_strategy_orders_persists_broker_id_before_sell_wait_and_preserves_ws_fill():
    store = _MemoryHistoryStore([])
    history_service = StrategyHistoryService(
        load=store.load,
        save=store.save,
        broker_name="toss",
    )
    lifecycle = OrderLifecycleService(load=store.load, save=store.save)

    sell = StrategyOrder("TLTW", OrderSide.SELL, 5, 23.0, reason="RAOEO Sell")
    buy = StrategyOrder("SOXL", OrderSide.BUY, 10, 25.0, reason="RAOEO Buy")

    def fake_execute(order: StrategyOrder):
        if order.symbol == "TLTW":
            order.broker_order_id = "toss-sell-1"
        else:
            order.broker_order_id = "toss-buy-2"
        return True, "Success"

    ws_attribution_during_sleep = []

    def fake_sleep(_seconds: int):
        # Simulate WS FILL arriving during sell_wait_seconds!
        attr = lifecycle.record_broker_event(
            BrokerOrderEvent(
                broker="toss",
                order_id="toss-sell-1",
                event_type="FILL",
                filled_qty=5,
                filled_price=23.25,
                is_cumulative=True,
                filled_amount=116.25,
            )
        )
        ws_attribution_during_sleep.append(attr)

    report = build_base_report("2026-12-28", {"is_market_open": True})
    submit_strategy_orders(
        report=report,
        strategy_key="raoeo",
        today_str="2026-12-28",
        orders=[buy, sell],
        history_service=history_service,
        order_report_service=OrderReportService(
            execute_order=fake_execute,
            sleep=fake_sleep,
        ),
        sell_first=True,
        sell_wait_seconds=5,
    )

    assert len(ws_attribution_during_sleep) == 1
    assert ws_attribution_during_sleep[0] is not None
    assert ws_attribution_during_sleep[0].label == "RAOEO"

    saved_orders = store.data[0]["brokers"]["toss"]["raoeo"]["orders"]
    sell_record = next(o for o in saved_orders if o["ticker"] == "TLTW")
    buy_record = next(o for o in saved_orders if o["ticker"] == "SOXL")
    # Final save_strategy must preserve the FILLED status recorded during sell_wait_seconds!
    assert sell_record["broker_order_id"] == "toss-sell-1"
    assert sell_record["execution_status"] == "FILLED"
    assert sell_record["filled_qty"] == 5
    assert sell_record["avg_filled_price"] == 23.25
    assert buy_record["broker_order_id"] == "toss-buy-2"
    assert buy_record["execution_status"] == "SUBMITTED"


def test_list_unresolved_and_reconcile_orders():
    store = _MemoryHistoryStore(_sample_v2_history())
    service = OrderLifecycleService(load=store.load, save=store.save)

    unresolved_toss = service.list_unresolved_orders("toss")
    assert {o["broker_order_id"] for o in unresolved_toss} == {
        "toss-ord-abc123",
        "toss-fund-xyz",
    }

    updated = service.reconcile_orders(
        "toss",
        lambda items: [
            BrokerOrderEvent(
                broker="toss",
                order_id="toss-ord-abc123",
                event_type="CANCELED",
                filled_qty=0,
                is_cumulative=True,
                canceled_at="2026-12-29T06:00:00+09:00",
            )
        ],
    )
    assert updated == 1
    remaining = service.list_unresolved_orders("toss")
    assert [o["broker_order_id"] for o in remaining] == ["toss-fund-xyz"]


def test_ws_event_arriving_before_rest_response_waits_and_attributes_strategy():
    store_lock = threading.Lock()
    store = _MemoryHistoryStore([])
    history_service = StrategyHistoryService(
        load=store.load,
        save=store.save,
        broker_name="toss",
        lock=lambda: store_lock,
    )
    lifecycle = OrderLifecycleService(
        load=store.load,
        save=store.save,
        lock=lambda: store_lock,
        in_flight_wait_seconds=2.0,
    )

    order = StrategyOrder("SOXL", OrderSide.BUY, 6, 45.11, reason="Buy Average")
    ws_started = threading.Event()
    ws_result = []

    def simulate_ws_pending():
        ws_started.set()
        attr = lifecycle.record_broker_event(
            BrokerOrderEvent(
                broker="toss",
                order_id="toss-race-order-1",
                event_type="OPEN",
                filled_qty=0,
                is_cumulative=True,
                event_time="2026-12-28T19:10:59+09:00",
            )
        )
        ws_result.append(attr)

    ws_thread = threading.Thread(target=simulate_ws_pending)

    def fake_execute(submitted: StrategyOrder):
        # WS frame arrives BEFORE HTTP response returns and before broker_order_id is saved.
        ws_thread.start()
        assert ws_started.wait(timeout=1.0)
        time.sleep(0.05)
        submitted.broker_order_id = "toss-race-order-1"
        return True, "Success"

    report = build_base_report("2026-12-28", {"is_market_open": True})
    submit_strategy_orders(
        report=report,
        strategy_key="raoeo",
        today_str="2026-12-28",
        orders=[order],
        history_service=history_service,
        order_report_service=OrderReportService(
            execute_order=fake_execute,
            track_submission=lambda: lifecycle.track_submission("toss"),
        ),
    )
    ws_thread.join(timeout=2.0)

    assert not ws_thread.is_alive()
    assert len(ws_result) == 1
    assert ws_result[0] is not None
    assert ws_result[0].label == "RAOEO"
    assert ws_result[0].execution_status == "OPEN"
    saved = store.data[0]["brokers"]["toss"]["raoeo"]["orders"][0]
    assert saved["broker_order_id"] == "toss-race-order-1"
    assert saved["execution_status"] == "OPEN"


def test_manual_order_during_in_flight_submission_still_returns_none():
    store_lock = threading.Lock()
    store = _MemoryHistoryStore([])
    history_service = StrategyHistoryService(
        load=store.load,
        save=store.save,
        broker_name="toss",
        lock=lambda: store_lock,
    )
    lifecycle = OrderLifecycleService(
        load=store.load,
        save=store.save,
        lock=lambda: store_lock,
        in_flight_wait_seconds=2.0,
    )

    order = StrategyOrder("FAS", OrderSide.SELL, 16, 167.79, reason="Sell LOC")
    ws_started = threading.Event()
    manual_result = []

    def simulate_manual_ws():
        ws_started.set()
        attr = lifecycle.record_broker_event(
            BrokerOrderEvent(
                broker="toss",
                order_id="manual-user-order-999",
                event_type="OPEN",
                filled_qty=0,
                is_cumulative=True,
            )
        )
        manual_result.append(attr)

    ws_thread = threading.Thread(target=simulate_manual_ws)

    def fake_execute(submitted: StrategyOrder):
        ws_thread.start()
        assert ws_started.wait(timeout=1.0)
        time.sleep(0.03)
        submitted.broker_order_id = "toss-strat-order-1"
        return True, "Success"

    report = build_base_report("2026-12-28", {"is_market_open": True})
    submit_strategy_orders(
        report=report,
        strategy_key="raoeo",
        today_str="2026-12-28",
        orders=[order],
        history_service=history_service,
        order_report_service=OrderReportService(
            execute_order=fake_execute,
            track_submission=lambda: lifecycle.track_submission("toss"),
        ),
    )
    ws_thread.join(timeout=2.0)

    assert not ws_thread.is_alive()
    assert manual_result == [None]


def test_in_flight_wait_is_bounded_and_broker_scoped():
    store = _MemoryHistoryStore([])
    lifecycle = OrderLifecycleService(
        load=store.load,
        save=store.save,
        in_flight_wait_seconds=0.05,
    )

    with lifecycle.track_submission("toss"):
        # Different broker does not wait for toss's in-flight submission
        t0 = time.monotonic()
        kis_attr = lifecycle.record_broker_event(
            BrokerOrderEvent(
                broker="kis",
                order_id="999999",
                event_type="OPEN",
            )
        )
        kis_elapsed = time.monotonic() - t0
        assert kis_attr is None
        assert kis_elapsed < 0.04

        # Same broker waits up to in_flight_wait_seconds then returns None
        t1 = time.monotonic()
        toss_attr = lifecycle.record_broker_event(
            BrokerOrderEvent(
                broker="toss",
                order_id="unknown-order",
                event_type="OPEN",
            )
        )
        toss_elapsed = time.monotonic() - t1
        assert toss_attr is None
        assert 0.04 <= toss_elapsed < 0.5
