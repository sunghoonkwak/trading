"""Unit tests for Toss Invest WebSocket client and personal:order event handler."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from infrastructure.portfolio.avg_price_cache import compute_portfolio_avg_prices
from infrastructure.toss.ws import (
    MAX_SUBSCRIPTIONS_PER_CONNECTION,
    TossEventHandler,
    TossQuoteTracker,
    TossWebSocketClient,
    build_declaration_payload,
    extract_daily_baseline,
    filter_rejected_subscriptions,
    parse_order_event,
)
from infrastructure.toss.ws import client as toss_ws_client_module
from infrastructure.toss.ws.event_handler import _OpenOrderSyncCoordinator
from interfaces.telegram.notification_formatter import format_operator_notification


class _FakeWebSocket:
    """Scripted async WebSocket double for deterministic protocol tests."""

    def __init__(self, incoming_frames: list[str | dict], *, on_send=None):
        self._incoming = list(incoming_frames)
        self._on_send = on_send
        self.sent: list[str] = []
        self.closed = False
        self._waiter: asyncio.Event = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    async def send(self, payload: str):
        self.sent.append(payload)
        if self._on_send is not None:
            self._on_send(self, payload)

    async def close(self):
        self.closed = True
        self._waiter.set()

    def push(self, frame: str | dict) -> None:
        self._incoming.append(frame)
        self._waiter.set()

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        while not self._incoming:
            if self.closed:
                raise StopAsyncIteration
            self._waiter.clear()
            await self._waiter.wait()
            if self.closed and not self._incoming:
                raise StopAsyncIteration
        item = self._incoming.pop(0)
        if isinstance(item, dict):
            return json.dumps(item, ensure_ascii=False)
        return item


def _sample_order_frame(
    *,
    event: str = "FILL",
    status: str = "FILLED",
    order_id: str = "toss-order-1234567890abcdef",
    symbol: str = "SOXL",
    side: str = "BUY",
    order_type: str = "LIMIT",
    time_in_force: str = "CLS",
    price: str | None = "25.40",
    quantity: str = "10",
    order_amount: str | None = None,
    currency: str = "USD",
    filled_quantity: str = "10",
    average_filled_price: str | None = "25.35",
    filled_amount: str | None = "253.5",
    canceled_at: str | None = None,
) -> dict:
    return {
        "type": "message",
        "topic": "personal:order:3",
        "data": {
            "event": event,
            "accountSeq": "3",
            "order": {
                "orderId": order_id,
                "symbol": symbol,
                "side": side,
                "orderType": order_type,
                "timeInForce": time_in_force,
                "status": status,
                "price": price,
                "quantity": quantity,
                "orderAmount": order_amount,
                "currency": currency,
                "orderedAt": "2026-12-27T23:30:00.000+09:00",
                "canceledAt": canceled_at,
                "execution": {
                    "filledQuantity": filled_quantity,
                    "averageFilledPrice": average_filled_price,
                    "filledAmount": filled_amount,
                    "commission": "0.25",
                    "tax": "0",
                    "settlementDate": "2026-12-29",
                },
            },
        },
    }


# ---------------------------------------------------------------------------
# Subscription payload & rejection helpers
# ---------------------------------------------------------------------------


def test_build_declaration_payload_deduplicates_and_includes_request_id():
    payload = build_declaration_payload(
        [
            ("personal:order", ["3", "3"]),
            ("trade:us", ["AAPL", "TSLA", "AAPL"]),
        ],
        request_id="req-1",
    )

    assert payload == [
        {"id": "req-1"},
        {"type": "personal:order", "codes": ["3"]},
        {"type": "trade:us", "codes": ["AAPL", "TSLA"]},
    ]


def test_build_declaration_payload_enforces_100_topic_limit():
    codes = [f"SYM{i}" for i in range(MAX_SUBSCRIPTIONS_PER_CONNECTION + 1)]

    with pytest.raises(ValueError, match="at most 100"):
        build_declaration_payload([("trade:us", codes)])


def test_filter_rejected_subscriptions_removes_rejected_targets():
    filtered, rejected_pairs = filter_rejected_subscriptions(
        [
            ("personal:order", ["3", "99"]),
            ("trade:us", ["AAPL", "NOPE"]),
        ],
        [
            {"target": "personal:order:99", "code": "account-not-found", "message": "not found"},
            {"target": "trade:us:NOPE", "code": "stock-not-found", "message": "not found"},
        ],
    )

    assert filtered == [
        ("personal:order", ["3"]),
        ("trade:us", ["AAPL"]),
    ]
    assert rejected_pairs == {("personal:order", "99"), ("trade:us", "NOPE")}


# ---------------------------------------------------------------------------
# TossWebSocketClient protocol, auth refresh, keepalive, reconnect
# ---------------------------------------------------------------------------


def test_ws_client_rejects_non_tls_url():
    with pytest.raises(ValueError, match="wss://"):
        TossWebSocketClient(
            on_message=lambda _frame: None,
            ws_url="ws://openapi-ws.tossinvest.com/ws/v1",
        )


def test_ws_client_connects_declares_dispatches_and_pings(caplog):
    caplog.set_level(logging.INFO)
    received: list[dict] = []
    viewer_logs: list[tuple[str, str, str]] = []
    states: list[tuple[str, str | None]] = []
    connect_calls: list[dict] = []
    sockets: list[_FakeWebSocket] = []
    ping_seen = threading.Event()

    def on_send(ws: _FakeWebSocket, payload: str):
        if payload == "PING":
            ws.push({"type": "pong"})
            ping_seen.set()
        elif payload.startswith("["):
            ws.push({"type": "subscriptions", "id": "toss-ws-1", "subscribed": ["personal:order:3"], "rejected": []})
            ws.push(_sample_order_frame())

    def fake_connect(url, **kwargs):
        connect_calls.append({"url": url, "kwargs": kwargs})
        ws = _FakeWebSocket([], on_send=on_send)
        sockets.append(ws)
        return ws

    client = TossWebSocketClient(
        on_message=received.append,
        token_provider=lambda: "secret-access-token-value",
        token_refresher=lambda _old: "refreshed-token",
        token_expiry_provider=lambda: None,
        subscription_provider=lambda _token: [("personal:order", ["3"])],
        on_state_change=lambda s, err: states.append((s, err)),
        emit_viewer=lambda t, lvl, msg: viewer_logs.append((t, lvl, msg)),
        ping_interval=0.05,
        pong_timeout=0.5,
        connect_fn=fake_connect,
    )

    assert client.start() is True
    assert ping_seen.wait(timeout=2.0)
    client.stop(timeout=2.0)

    assert not client.is_alive()
    assert connect_calls[0]["kwargs"]["additional_headers"] == {
        "Authorization": "Bearer secret-access-token-value"
    }
    assert sockets[0].closed is True
    assert json.loads(sockets[0].sent[0])[1] == {"type": "personal:order", "codes": ["3"]}
    assert "PING" in sockets[0].sent
    assert ("SYS", "INFO", "[TOSS] PONG received") in viewer_logs
    assert len(received) == 1
    assert received[0]["topic"] == "personal:order:3"
    assert ("connected", None) in states
    assert ("disconnected", None) in states
    # Ensure access token and accountSeq are not leaked into logs
    assert "secret-access-token-value" not in caplog.text
    assert "personal:order:3" not in caplog.text
    assert "personal:order:***" in caplog.text


def test_ws_client_refreshes_token_on_auth_revoked_and_resyncs_on_reconnect(monkeypatch):
    monkeypatch.setattr(toss_ws_client_module, "GRACEFUL_RECONNECT_DELAY_SECONDS", 0.01)
    tokens_used: list[str] = []
    reconnected = threading.Event()
    refresh_calls: list[str | None] = []
    attempt = {"count": 0}

    def fake_refresh(old_token: str | None) -> str:
        refresh_calls.append(old_token)
        return "fresh-token-2"

    def fake_connect(url, **kwargs):
        attempt["count"] += 1
        tokens_used.append(kwargs["additional_headers"]["Authorization"])
        if attempt["count"] == 1:
            return _FakeWebSocket(
                [
                    {"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []},
                    {
                        "type": "error",
                        "error": {"code": "auth-revoked", "message": "token invalid"},
                    },
                ]
            )
        return _FakeWebSocket(
            [
                {"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []},
            ]
        )

    client = TossWebSocketClient(
        on_message=lambda _frame: None,
        token_provider=lambda: "initial-token-1",
        token_refresher=fake_refresh,
        token_expiry_provider=lambda: None,
        subscription_provider=lambda _token: [("personal:order", ["3"])],
        on_reconnected=reconnected.set,
        ping_interval=10.0,
        connect_fn=fake_connect,
    )

    client.start()
    assert reconnected.wait(timeout=2.0)
    client.stop(timeout=2.0)

    assert refresh_calls == ["initial-token-1"]
    assert tokens_used[:2] == ["Bearer initial-token-1", "Bearer fresh-token-2"]


def test_ws_client_handles_server_shutdown_without_failure_notifications(monkeypatch):
    monkeypatch.setattr(toss_ws_client_module, "GRACEFUL_RECONNECT_DELAY_SECONDS", 0.01)
    reconnected = threading.Event()
    notifications: list[str] = []
    attempt = {"count": 0}

    def fake_connect(url, **kwargs):
        attempt["count"] += 1
        if attempt["count"] == 1:
            return _FakeWebSocket(
                [
                    {"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []},
                    {
                        "type": "error",
                        "error": {"code": "server-shutdown", "message": "deploying"},
                    },
                ]
            )
        return _FakeWebSocket(
            [
                {"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []},
            ]
        )

    client = TossWebSocketClient(
        on_message=lambda _frame: None,
        token_provider=lambda: "tok-1",
        token_refresher=lambda _old: "tok-2",
        token_expiry_provider=lambda: None,
        subscription_provider=lambda _token: [("personal:order", ["3"])],
        on_reconnected=reconnected.set,
        on_notification=notifications.append,
        ping_interval=10.0,
        connect_fn=fake_connect,
    )

    client.start()
    assert reconnected.wait(timeout=2.0)
    client.stop(timeout=2.0)

    assert attempt["count"] >= 2
    assert notifications == []


def test_ws_client_redeclares_after_rate_limit_exceeded(monkeypatch):
    monkeypatch.setattr(toss_ws_client_module, "RATE_LIMIT_RETRY_DELAY_SECONDS", 0.01)
    redeclared = threading.Event()
    send_count = {"n": 0}

    def on_send(ws: _FakeWebSocket, payload: str):
        if payload.startswith("["):
            send_count["n"] += 1
            if send_count["n"] == 1:
                ws.push(
                    {
                        "type": "error",
                        "error": {"code": "rate-limit-exceeded", "message": "too fast"},
                    }
                )
            else:
                ws.push(
                    {"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []}
                )
                redeclared.set()

    client = TossWebSocketClient(
        on_message=lambda _frame: None,
        token_provider=lambda: "tok-1",
        token_refresher=lambda _old: "tok-2",
        token_expiry_provider=lambda: None,
        subscription_provider=lambda _token: [("personal:order", ["3"])],
        ping_interval=10.0,
        connect_fn=lambda _url, **_kw: _FakeWebSocket([], on_send=on_send),
    )

    client.start()
    assert redeclared.wait(timeout=2.0)
    client.stop(timeout=2.0)

    assert send_count["n"] == 2


def test_ws_client_handles_handshake_401_and_notifies_after_threshold(monkeypatch):
    monkeypatch.setattr(toss_ws_client_module, "GRACEFUL_RECONNECT_DELAY_SECONDS", 0.01)
    notifications: list[str] = []
    recovered = threading.Event()
    refresh_calls: list[str | None] = []
    attempt = {"count": 0}

    class _Handshake401Error(RuntimeError):
        def __init__(self):
            super().__init__("HTTP 401")
            self.response = SimpleNamespace(status_code=401)

    def fake_connect(url, **kwargs):
        attempt["count"] += 1
        if attempt["count"] <= 3:
            raise _Handshake401Error()
        recovered.set()
        return _FakeWebSocket(
            [{"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []}]
        )

    client = TossWebSocketClient(
        on_message=lambda _frame: None,
        token_provider=lambda: "expired-tok",
        token_refresher=lambda old: refresh_calls.append(old) or f"refreshed-{len(refresh_calls)}",
        token_expiry_provider=lambda: None,
        subscription_provider=lambda _token: [("personal:order", ["3"])],
        on_notification=notifications.append,
        ping_interval=10.0,
        backoff_base=0.01,
        backoff_max=0.02,
        connect_fn=fake_connect,
    )

    client.start()
    assert recovered.wait(timeout=3.0)
    client.stop(timeout=2.0)

    assert len(refresh_calls) >= 2
    assert any("Reconnection Failed" in str(msg) for msg in notifications)
    assert any("WebSocket Reconnected" in str(msg) for msg in notifications)


def test_ws_client_proactively_refreshes_expiring_token(monkeypatch):
    monkeypatch.setattr(toss_ws_client_module, "GRACEFUL_RECONNECT_DELAY_SECONDS", 0.01)
    reconnected = threading.Event()
    refresh_calls: list[str | None] = []
    attempt = {"count": 0}

    def expiry_provider():
        if attempt["count"] <= 1:
            return datetime.now(timezone.utc) + timedelta(seconds=10)
        return datetime.now(timezone.utc) + timedelta(hours=12)

    def fake_connect(url, **kwargs):
        attempt["count"] += 1
        return _FakeWebSocket(
            [{"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []}]
        )

    client = TossWebSocketClient(
        on_message=lambda _frame: None,
        token_provider=lambda: "soon-expiring-token",
        token_refresher=lambda old: refresh_calls.append(old) or "fresh-proactive-token",
        token_expiry_provider=expiry_provider,
        subscription_provider=lambda _token: [("personal:order", ["3"])],
        on_reconnected=reconnected.set,
        ping_interval=0.05,
        proactive_refresh_margin=60.0,
        connect_fn=fake_connect,
    )

    client.start()
    assert reconnected.wait(timeout=2.0)
    client.stop(timeout=2.0)

    assert refresh_calls == ["soon-expiring-token"]


def test_ws_client_prunes_rejected_targets_before_next_reconnect(monkeypatch):
    monkeypatch.setattr(toss_ws_client_module, "GRACEFUL_RECONNECT_DELAY_SECONDS", 0.01)
    second_connect = threading.Event()
    sent_declarations: list[list[dict]] = []
    attempt = {"count": 0}

    def on_send(ws: _FakeWebSocket, payload: str):
        if payload.startswith("["):
            sent_declarations.append(json.loads(payload))
            if attempt["count"] == 1:
                ws.push(
                    {
                        "type": "subscriptions",
                        "subscribed": ["personal:order:3"],
                        "rejected": [
                            {
                                "target": "personal:order:99",
                                "code": "account-not-found",
                                "message": "invalid account",
                            }
                        ],
                    }
                )
                ws.push(
                    {
                        "type": "error",
                        "error": {"code": "server-shutdown", "message": "restart"},
                    }
                )
            else:
                ws.push(
                    {"type": "subscriptions", "subscribed": ["personal:order:3"], "rejected": []}
                )
                second_connect.set()

    def fake_connect(url, **kwargs):
        attempt["count"] += 1
        return _FakeWebSocket([], on_send=on_send)

    client = TossWebSocketClient(
        on_message=lambda _frame: None,
        token_provider=lambda: "tok-1",
        token_refresher=lambda _old: "tok-2",
        token_expiry_provider=lambda: None,
        subscription_provider=lambda _token: [("personal:order", ["3", "99"])],
        ping_interval=10.0,
        connect_fn=fake_connect,
    )

    client.start()
    assert second_connect.wait(timeout=2.0)
    client.stop(timeout=2.0)

    assert sent_declarations[0][1] == {"type": "personal:order", "codes": ["3", "99"]}
    assert sent_declarations[1][1] == {"type": "personal:order", "codes": ["3"]}


# ---------------------------------------------------------------------------
# TossEventHandler parsing, dedup, formatting, non-blocking worker
# ---------------------------------------------------------------------------


def _build_handler_with_capture(stock_info=None):
    effects: dict = {"alerts": [], "notifications": [], "removed": [], "syncs": 0}

    def fake_sync():
        effects["syncs"] += 1

    handler = TossEventHandler(
        notification_sender=lambda msg: effects["notifications"].append(
            format_operator_notification(msg)
        ),
        alert_publisher=lambda msg, level="INFO": effects["alerts"].append((msg, level)),
        order_remover=effects["removed"].append,
        open_order_sync=fake_sync,
        stock_info_lookup=lambda sym: (stock_info or {}).get(sym, {}),
    )
    # Run open-order sync synchronously in unit tests unless testing async specifically
    handler._sync_coordinator.schedule = fake_sync  # type: ignore[method-assign]
    return handler, effects


def test_parse_and_handle_us_fill_event_and_suppress_duplicates():
    handler, effects = _build_handler_with_capture()
    frame = _sample_order_frame()

    assert handler.process_frame(frame) is True
    assert handler.process_frame(frame) is True  # Duplicate suppressed

    assert len(effects["alerts"]) == 1
    assert effects["alerts"][0] == ("[TOSS][EXE] LOC Buy SOXL 10 @ $25.35", "INFO")
    assert len(effects["notifications"]) == 1
    assert "✅ <b>[TOSS] EXE</b> LOC Buy SOXL" in effects["notifications"][0]
    assert "Qty: 10 @ $25.35" in effects["notifications"][0]
    assert effects["removed"] == ["toss-order-1234567890abcdef"]
    assert effects["syncs"] == 1


def test_partial_fills_keep_distinct_filled_quantities_and_do_not_remove_order():
    handler, effects = _build_handler_with_capture()

    handler.process_frame(
        _sample_order_frame(
            event="PARTIAL_FILL",
            status="PARTIAL_FILLED",
            filled_quantity="3",
            quantity="10",
            average_filled_price="25.10",
        )
    )
    handler.process_frame(
        _sample_order_frame(
            event="PARTIAL_FILL",
            status="PARTIAL_FILLED",
            filled_quantity="7",
            quantity="10",
            average_filled_price="25.20",
        )
    )

    assert len(effects["notifications"]) == 2
    assert "🟡 <b>[TOSS] PARTIAL</b> LOC Buy SOXL\nQty: 3/10 @ $25.10" in effects["notifications"][0]
    assert "Qty: 7/10 @ $25.20" in effects["notifications"][1]
    assert effects["removed"] == []
    assert effects["syncs"] == 2


def test_fractional_market_buy_normalizes_partial_fill_and_displays_filled_amount():
    handler, effects = _build_handler_with_capture()

    # Price rose -> Toss WS sends PARTIAL_FILL because filledQuantity < estimated quantity
    handler.process_frame(
        _sample_order_frame(
            event="PARTIAL_FILL",
            status="PARTIAL_FILLED",
            order_id="ord-nvda-frac-1",
            symbol="NVDA",
            side="BUY",
            order_type="MARKET",
            time_in_force="DAY",
            price=None,
            quantity="0.268333",
            order_amount=None,
            filled_quantity="0.267388",
            average_filled_price="138.487699",
            filled_amount="37.029949",
        )
    )
    # Same price -> Toss WS sends FILL; filled_amount missing falls back to qty * price
    handler.process_frame(
        _sample_order_frame(
            event="FILL",
            status="FILLED",
            order_id="ord-qld-frac-2",
            symbol="QLD",
            side="BUY",
            order_type="MARKET",
            time_in_force="DAY",
            price=None,
            quantity="0.485197",
            order_amount=None,
            filled_quantity="0.485197",
            average_filled_price="76.34",
            filled_amount=None,
        )
    )
    # Price dropped -> filledQuantity > estimated quantity
    handler.process_frame(
        _sample_order_frame(
            event="FILL",
            status="FILLED",
            order_id="ord-nvda-frac-3",
            symbol="NVDA",
            side="BUY",
            order_type="MARKET",
            time_in_force="DAY",
            price=None,
            quantity="0.260243",
            order_amount="37.22",
            filled_quantity="0.262908",
            average_filled_price="141.57",
            filled_amount="37.219886",
        )
    )

    assert effects["alerts"] == [
        ("[TOSS][EXE] Market Buy NVDA 0.267388 @ $138.49 ($37.03)", "INFO"),
        ("[TOSS][EXE] Market Buy QLD 0.485197 @ $76.34 ($37.04)", "INFO"),
        ("[TOSS][EXE] Market Buy NVDA 0.262908 @ $141.57 ($37.22)", "INFO"),
    ]
    assert effects["notifications"] == [
        "✅ <b>[TOSS] EXE</b> Market Buy NVDA\nQty: 0.267388 @ $138.49 ($37.03)",
        "✅ <b>[TOSS] EXE</b> Market Buy QLD\nQty: 0.485197 @ $76.34 ($37.04)",
        "✅ <b>[TOSS] EXE</b> Market Buy NVDA\nQty: 0.262908 @ $141.57 ($37.22)",
    ]
    assert effects["removed"] == ["ord-nvda-frac-1", "ord-qld-frac-2", "ord-nvda-frac-3"]


def test_fractional_market_sell_partial_fill_remains_partial():
    handler, effects = _build_handler_with_capture()

    handler.process_frame(
        _sample_order_frame(
            event="PARTIAL_FILL",
            status="PARTIAL_FILLED",
            order_id="ord-aapl-sell-1",
            symbol="AAPL",
            side="SELL",
            order_type="MARKET",
            time_in_force="DAY",
            price=None,
            quantity="1.5",
            order_amount=None,
            filled_quantity="0.5",
            average_filled_price="200.00",
            filled_amount="100.00",
        )
    )

    assert effects["notifications"] == [
        "🟡 <b>[TOSS] PARTIAL</b> Market Sell AAPL\nQty: 0.5/1.5 @ $200.00"
    ]
    assert effects["removed"] == []


def test_kr_order_and_alphanumeric_krx_symbol_formatting():
    handler, effects = _build_handler_with_capture(
        stock_info={"0101N0": {"name": "KRX ETN"}}
    )

    handler.process_frame(
        _sample_order_frame(
            event="PENDING",
            status="PENDING",
            symbol="0101N0",
            side="SELL",
            order_type="LIMIT",
            time_in_force="DAY",
            price="12500",
            quantity="5",
            currency="KRW",
            filled_quantity="0",
            average_filled_price=None,
        )
    )

    assert effects["alerts"] == [("[TOSS][ODR] Sell 0101N0 5 @ 12,500", "INFO")]
    assert "📝 <b>[TOSS] ODR</b> Sell KRX ETN (0101N0)\nQty: 5 @ 12,500" == effects["notifications"][0]
    assert effects["removed"] == []
    assert effects["syncs"] == 1


def test_intermediate_canceling_and_replacing_events_do_not_spam_telegram():
    handler, effects = _build_handler_with_capture()

    assert handler.process_frame(_sample_order_frame(event="CANCELING", status="PENDING_CANCEL")) is True
    assert handler.process_frame(_sample_order_frame(event="REPLACING", status="PENDING_REPLACE")) is True

    assert effects["alerts"] == []
    assert effects["notifications"] == []
    assert effects["removed"] == []
    assert effects["syncs"] == 0


def test_rejected_and_canceled_events_set_proper_levels_and_escape_html():
    handler, effects = _build_handler_with_capture(
        stock_info={"005930": {"name": "Samsung <Test> & Co"}}
    )

    handler.process_frame(
        _sample_order_frame(
            event="REJECTED",
            status="REJECTED",
            order_id="ord-rej-1",
            symbol="005930",
            side="BUY",
            order_type="MARKET",
            time_in_force="DAY",
            price=None,
            quantity="2",
            currency="KRW",
            filled_quantity="0",
            average_filled_price=None,
        )
    )
    handler.process_frame(
        _sample_order_frame(
            event="CANCELED",
            status="CANCELED",
            order_id="ord-can-2",
            symbol="AAPL",
            side="SELL",
            order_type="MARKET",
            time_in_force="CLS",
            price=None,
            quantity="1.5",
            currency="USD",
            filled_quantity="0",
            average_filled_price=None,
            canceled_at="2026-12-27T23:45:00.000+09:00",
        )
    )

    assert effects["alerts"][0][1] == "ERROR"
    assert "Samsung &lt;Test&gt; &amp; Co (005930)" in effects["notifications"][0]
    assert "Qty: 2 @ Market" in effects["notifications"][0]
    assert "❌ <b>[TOSS] CAN</b> MOC Sell AAPL\nQty: 1.5 @ Market" == effects["notifications"][1]
    assert effects["removed"] == ["ord-rej-1", "ord-can-2"]


def test_unknown_enum_values_are_tolerated_without_error():
    frame = _sample_order_frame(
        event="FUTURE_EVENT",
        status="FUTURE_STATUS",
        order_type="ICEBERG",
        time_in_force="IOC",
        currency="EUR",
    )
    parsed = parse_order_event(frame)
    assert parsed is not None
    assert parsed.event == "FUTURE_EVENT"
    assert parsed.currency == "EUR"

    handler, effects = _build_handler_with_capture()
    assert handler.process_frame(frame) is True
    assert len(effects["notifications"]) == 1
    assert "FUTURE_EVENT" in effects["notifications"][0]


def test_malformed_frame_has_no_side_effects():
    handler, effects = _build_handler_with_capture()

    assert handler.process_frame({"type": "message", "topic": "personal:order:3", "data": {}}) is False
    assert handler.process_frame({"type": "message", "topic": "trade:us:AAPL", "data": {}}) is False
    assert effects == {"alerts": [], "notifications": [], "removed": [], "syncs": 0}


def test_handle_frame_is_non_blocking_on_slow_notification_sender():
    entered_sender = threading.Event()
    release_sender = threading.Event()
    done_sender = threading.Event()

    def slow_sender(_msg: str) -> None:
        entered_sender.set()
        release_sender.wait(timeout=2.0)
        done_sender.set()

    handler = TossEventHandler(
        notification_sender=slow_sender,
        alert_publisher=lambda *_args, **_kwargs: None,
        order_remover=lambda _order_id: None,
        open_order_sync=lambda: None,
        stock_info_lookup=lambda _sym: {},
    )
    handler.start()
    try:
        # Must return immediately even though slow_sender blocks until release_sender is set
        handler.handle_frame(_sample_order_frame())
        assert entered_sender.wait(timeout=1.0)
        release_sender.set()
        assert done_sender.wait(timeout=1.0)
    finally:
        handler.stop(timeout=2.0)


def test_open_order_sync_coordinator_coalesces_burst_without_dropping_late_update():
    first_started = threading.Event()
    allow_first_finish = threading.Event()
    second_done = threading.Event()
    calls = {"count": 0}

    def sync_fn():
        calls["count"] += 1
        if calls["count"] == 1:
            first_started.set()
            allow_first_finish.wait(timeout=2.0)
        elif calls["count"] == 2:
            second_done.set()

    coordinator = _OpenOrderSyncCoordinator(sync_fn)
    coordinator.schedule()
    assert first_started.wait(timeout=1.0)

    # Burst of 3 triggers while sync #1 is running -> must coalesce into exactly 1 follow-up run
    coordinator.schedule()
    coordinator.schedule()
    coordinator.schedule()
    allow_first_finish.set()

    assert second_done.wait(timeout=1.0)
    assert calls["count"] == 2


# ---------------------------------------------------------------------------
# TossQuoteTracker & trade stream coalescing
# ---------------------------------------------------------------------------


def test_extract_daily_baseline_handles_regular_premarket_overnight_and_weekend():
    candles = [
        {
            "timestamp": "2026-12-25T00:00:00-05:00",
            "lowPrice": "24.50",
            "highPrice": "25.90",
            "closePrice": "25.40",
        },
        {
            "timestamp": "2026-12-24T00:00:00-05:00",
            "lowPrice": "23.00",
            "highPrice": "24.80",
            "closePrice": "24.20",
        },
    ]

    # Regular session on Fri Dec 25 (11:00 ET) -> prev_close=Dec 24, range=Dec 25
    regular_now = datetime(2026, 12, 25, 11, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert extract_daily_baseline(candles, is_kr=False, now=regular_now) == (24.2, 24.5, 25.9)

    # Friday 21:00 ET (Saturday weekend closed) -> preserves Friday's change & range
    fri_night = datetime(2026, 12, 25, 21, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert extract_daily_baseline(candles, is_kr=False, now=fri_night) == (24.2, 24.5, 25.9)

    # Sunday 10:00 ET (weekend closed) -> Friday's change & range preserved
    weekend_now = datetime(2026, 12, 27, 10, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert extract_daily_baseline(candles, is_kr=False, now=weekend_now) == (24.2, 24.5, 25.9)

    # Sunday 20:30 ET (Monday 10:30 KST, US day-market open!) -> Monday session against Friday close
    sun_daymarket = datetime(2026, 12, 27, 20, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert extract_daily_baseline(candles, is_kr=False, now=sun_daymarket) == (25.4, None, None)

    # Next weekday pre-market (Monday Dec 28, 06:00 ET) -> prev_close=Dec 25, range reset
    premarket_now = datetime(2026, 12, 28, 6, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert extract_daily_baseline(candles, is_kr=False, now=premarket_now) == (25.4, None, None)

    # Weekday overnight (Thursday Dec 24, 21:00 ET -> Friday session) -> prev_close=Dec 24 close
    thu_candles = [candles[1], {"timestamp": "2026-12-23T00:00:00-05:00", "closePrice": "23.00"}]
    thu_overnight = datetime(2026, 12, 24, 21, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert extract_daily_baseline(thu_candles, is_kr=False, now=thu_overnight) == (24.2, None, None)


def test_compute_portfolio_avg_prices_weights_across_accounts():
    portfolio = {
        "holdings": [
            {"ticker": "SOXL", "qty": 10, "avg_price": 20.0},
            {"ticker": "soxl", "qty": 30, "avg_price": 24.0},
            {"ticker": "005930", "qty": 5, "avg_price": 70000},
            {"ticker": "ZERO", "qty": 0, "avg_price": 100.0},
        ]
    }

    avg_prices = compute_portfolio_avg_prices(portfolio)

    assert avg_prices["SOXL"] == pytest.approx(23.0)
    assert avg_prices["005930"] == pytest.approx(70000.0)
    assert "ZERO" not in avg_prices


def test_quote_tracker_warm_up_and_live_trade_updates_with_pnl_and_range():
    emitted: list[tuple[str, str, str, str | None]] = []

    def fake_prices(symbols, *, access_token):
        assert access_token == "tok-1"
        return [
            {
                "symbol": "SOXL",
                "lastPrice": "25.00",
                "currency": "USD",
                "timestamp": "2026-12-25T23:30:00.000+09:00",
            },
            {
                "symbol": "0101N0",
                "lastPrice": "12500",
                "currency": "KRW",
                "timestamp": "2026-12-25T14:00:00.000+09:00",
            },
        ]

    def fake_candles(*, symbol, interval, count, access_token):
        assert interval == "1d"
        assert count == 2
        if symbol == "SOXL":
            return {
                "candles": [
                    {
                        "timestamp": "2026-12-25T00:00:00-05:00",
                        "lowPrice": "24.50",
                        "highPrice": "25.20",
                        "closePrice": "25.00",
                        "currency": "USD",
                    },
                    {
                        "timestamp": "2026-12-24T00:00:00-05:00",
                        "lowPrice": "23.50",
                        "highPrice": "24.20",
                        "closePrice": "24.00",
                        "currency": "USD",
                    },
                ]
            }
        return {
            "candles": [
                {
                    "timestamp": "2026-12-25T00:00:00+09:00",
                    "lowPrice": "12000",
                    "highPrice": "12600",
                    "closePrice": "12500",
                    "currency": "KRW",
                },
                {
                    "timestamp": "2026-12-24T00:00:00+09:00",
                    "lowPrice": "11800",
                    "highPrice": "12100",
                    "closePrice": "12000",
                    "currency": "KRW",
                },
            ]
        }

    fixed_now = datetime(2026, 12, 25, 11, 0, tzinfo=timezone(timedelta(hours=-5)))
    tracker = TossQuoteTracker(
        stock_info_lookup=lambda sym: {
            "SOXL": {"name": "DIREXION SEMI 3X"},
            "0101N0": {"name": "KRX ETN"},
        }.get(sym, {}),
        emit_viewer=lambda t, lvl, msg, time_str=None: emitted.append((t, lvl, msg, time_str)),
        fetch_prices_fn=fake_prices,
        fetch_candles_fn=fake_candles,
        token_provider=lambda: "tok-1",
        avg_price_provider=lambda sym: 23.0 if sym == "SOXL" else None,
        now_fn=lambda: fixed_now,
    )

    tracker.warm_up(["SOXL", "0101N0"], access_token="tok-1")

    # Now push a live trade higher than previous day_high (25.20 -> 26.00)
    assert (
        tracker.handle_trade_frame(
            {
                "type": "message",
                "topic": "trade:us:SOXL",
                "data": {
                    "price": "26.00",
                    "volume": "150",
                    "timestamp": "2026-12-26T01:05:10.000+09:00",
                    "currency": "USD",
                },
            }
        )
        is True
    )

    last_msg = emitted[-1][2]
    parts = [p.strip() for p in last_msg.split("|")]
    assert parts[1] == "SOXL"
    assert parts[2] == "26.00(150)"
    assert parts[3] == "+2.00(+8.33%)"
    assert parts[4] == "24.50~26.00"
    assert parts[5] == "+13.04%"

    snapshots = {snap["ticker"]: snap["data"] for snap in tracker.get_snapshots()}
    assert "SOXL" in snapshots
    assert "0101N0" in snapshots
    kr_parts = [p.strip() for p in snapshots["0101N0"].split("|")]
    assert kr_parts[2] == "12,500"
    assert kr_parts[3] == "+500(+4.17%)"
    assert kr_parts[4] == "12,000~12,600"
    assert kr_parts[5] == "-"


def test_event_handler_routes_trades_to_separate_coalescing_worker():
    seen_trades: list[str] = []
    seen_orders: list[str] = []
    trade_done = threading.Event()
    order_done = threading.Event()
    block_trade = threading.Event()

    def on_trade(frame):
        price = frame["data"]["price"]
        seen_trades.append(price)
        if price == "100.00":
            block_trade.wait(timeout=2.0)
        if price == "103.00":
            trade_done.set()

    handler = TossEventHandler(
        notification_sender=lambda msg: seen_orders.append(msg) or order_done.set(),
        alert_publisher=lambda *_args, **_kwargs: None,
        order_remover=lambda _order_id: None,
        open_order_sync=lambda: None,
        stock_info_lookup=lambda _sym: {},
        trade_handler=on_trade,
    )
    handler.start()
    try:
        # First trade starts processing and blocks the trade worker
        handler.handle_frame(
            {
                "type": "message",
                "topic": "trade:us:AAPL",
                "data": {"price": "100.00", "volume": "1", "currency": "USD"},
            }
        )
        # Order event must NOT be blocked by slow trade worker
        handler.handle_frame(_sample_order_frame())
        assert order_done.wait(timeout=1.0)
        assert len(seen_orders) == 1

        # Burst of trades while blocked coalesces to latest ("103.00")
        for p in ("101.00", "102.00", "103.00"):
            handler.handle_frame(
                {
                    "type": "message",
                    "topic": "trade:us:AAPL",
                    "data": {"price": p, "volume": "1", "currency": "USD"},
                }
            )
        block_trade.set()
        assert trade_done.wait(timeout=1.0)
        assert "103.00" in seen_trades
    finally:
        block_trade.set()
        handler.stop(timeout=2.0)


def test_toss_event_handler_tags_strategy_vs_manual_and_forwards_execution_metrics():
    from application.ports.contracts import OrderAttribution

    recorded = []
    notifications = []
    alerts = []

    def fake_recorder(event):
        recorded.append(event)
        if event.order_id == "toss-strat-1":
            return OrderAttribution(
                broker="toss",
                date="2026-12-28",
                strategy_key="raoeo",
                label="RAOEO",
                reason="RAOEO Buy",
                correlation_id="corr-1",
                execution_status="FILLED",
            )
        return None

    handler = TossEventHandler(
        notification_sender=notifications.append,
        alert_publisher=lambda msg, level="INFO": alerts.append((msg, level)),
        order_remover=lambda _order_id: None,
        open_order_sync=lambda: None,
        stock_info_lookup=lambda _sym: {},
        order_event_recorder=fake_recorder,
    )
    handler._sync_coordinator.schedule = lambda: None  # type: ignore[method-assign]

    assert handler.process_frame(_sample_order_frame(order_id="toss-strat-1")) is True
    assert handler.process_frame(_sample_order_frame(order_id="toss-manual-2")) is True

    assert len(recorded) == 2
    assert recorded[0].broker == "toss"
    assert recorded[0].is_cumulative is True
    assert recorded[0].filled_qty == 10.0
    assert recorded[0].filled_price == 25.35
    assert recorded[0].filled_amount == 253.5
    assert recorded[0].commission == 0.25
    assert recorded[0].tax == 0.0
    assert "✅ <b>[TOSS][RAOEO] EXE</b> LOC Buy SOXL" in format_operator_notification(
        notifications[0]
    )
    assert "✅ <b>[TOSS][MANUAL] EXE</b> LOC Buy SOXL" in format_operator_notification(
        notifications[1]
    )
    assert alerts[0][0].startswith("[TOSS][RAOEO][EXE]")
    assert alerts[1][0].startswith("[TOSS][MANUAL][EXE]")
