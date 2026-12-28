"""Non-blocking Toss WebSocket order event handler (`personal:order`).

Decouples WebSocket frame ingestion from blocking I/O (Telegram notifications
and REST open-order synchronization) so the Toss WebSocket receive loop never
hits the 2-second LOSSLESS backpressure disconnect limit.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from application.ports.contracts import (
    BrokerOrderEvent,
    OperatorNotification,
    OrderAttribution,
)
from application.ports.order_normalization import format_toss_side_label
from domain.order_formatting import (
    format_iso_order_time,
    format_order_quantity,
    mask_order_id,
)
from domain.portfolio.symbols import is_krx_symbol
from infrastructure import trading_configuration as trading_config
from infrastructure.display import add_alert, remove_order_state

_MAX_RECENT_ORDER_EVENTS = 1_000
_EVENT_QUEUE_SIZE = 1_000
_QUEUE_WARNING_INTERVAL_SECONDS = 5.0

_TERMINAL_EVENTS = frozenset({"FILL", "CANCELED", "REJECTED", "REPLACED"})
_INTERMEDIATE_EVENTS = frozenset({"CANCELING", "REPLACING"})

_EVENT_TAG_AND_EMOJI: dict[str, tuple[str, str]] = {
    "PENDING": ("ODR", "📝"),
    "PARTIAL_FILL": ("PARTIAL", "🟡"),
    "FILL": ("EXE", "✅"),
    "CANCELED": ("CAN", "❌"),
    "REPLACED": ("COR", "✏️"),
    "REJECTED": ("REJ", "🚫"),
    "CANCEL_REJECTED": ("CAN_REJ", "🚫"),
    "REPLACE_REJECTED": ("COR_REJ", "🚫"),
}

_TOSS_WS_EVENT_TO_LIFECYCLE: dict[str, str] = {
    "PENDING": "OPEN",
    "PARTIAL_FILL": "PARTIAL_FILL",
    "FILL": "FILL",
    "CANCELED": "CANCELED",
    "REJECTED": "REJECTED",
    "REPLACED": "REPLACED",
}

_notification_sender: Optional[Callable[[str], None]] = None


def configure_notification_sender(sender: Optional[Callable[[str], None]]) -> None:
    """Inject Telegram notification delivery from the composition root."""
    global _notification_sender
    _notification_sender = sender


@dataclass(frozen=True)
class ParsedTossOrderEvent:
    """Normalized representation of a ``personal:order`` event payload."""

    event: str
    order_id: str
    symbol: str
    side: str
    order_type: str
    time_in_force: str
    status: str
    quantity: str
    price: Optional[str]
    order_amount: Optional[str]
    currency: str
    ordered_at: str
    canceled_at: Optional[str]
    filled_quantity: str
    average_filled_price: Optional[str]
    filled_amount: Optional[str] = None
    commission: Optional[str] = None
    tax: Optional[str] = None

    @property
    def dedup_key(self) -> tuple[str, ...]:
        return (
            self.order_id,
            self.event,
            self.status,
            self.filled_quantity,
            self.quantity,
            self.price or "",
            self.average_filled_price or "",
            self.canceled_at or "",
        )


_mask_order_id = mask_order_id
_format_decimal_qty = format_order_quantity


def _parse_positive_float(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    text = str(raw).replace(",", "").strip()
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    if not math.isfinite(parsed) or parsed <= 0:
        return None
    return parsed


def _format_amount(amount: float, *, currency: str) -> str:
    code = currency.upper()
    if code == "KRW":
        return f"{amount:,.0f} KRW"
    if code == "USD":
        return f"${amount:,.2f}"
    return f"{amount:,.2f} {code}"


def _is_fractional_market_buy(event: ParsedTossOrderEvent) -> bool:
    """Return True for Toss amount-based / fractional market buy orders."""
    if event.order_type != "MARKET" or event.side != "BUY":
        return False
    if _parse_positive_float(event.order_amount) is not None:
        return True
    return "." in event.quantity or "." in event.filled_quantity


def _resolve_effective_event(event: ParsedTossOrderEvent) -> str:
    """Normalize completed fractional market buys that Toss WS emits as PARTIAL_FILL."""
    if event.event == "PARTIAL_FILL":
        if event.status == "FILLED":
            return "FILL"
        if (
            _is_fractional_market_buy(event)
            and _parse_positive_float(event.filled_quantity) is not None
        ):
            return "FILL"
    return event.event


def _format_filled_amount_suffix(event: ParsedTossOrderEvent) -> str:
    """Format `` ($37.03)`` execution amount suffix for fractional market buys."""
    if not _is_fractional_market_buy(event):
        return ""
    amount = _parse_positive_float(event.filled_amount)
    if amount is None:
        qty = _parse_positive_float(event.filled_quantity)
        price = _parse_positive_float(event.average_filled_price)
        if qty is not None and price is not None:
            amount = qty * price
    if amount is None:
        return ""
    return f" ({_format_amount(amount, currency=event.currency)})"


def _format_price(
    raw_price: Optional[str],
    *,
    currency: str,
    order_type: str,
    order_amount: Optional[str],
) -> str:
    if raw_price is not None and str(raw_price).strip():
        try:
            parsed = float(str(raw_price).replace(",", ""))
            if parsed > 0:
                if currency.upper() == "KRW":
                    return f"{parsed:,.0f}"
                if currency.upper() == "USD":
                    return f"${parsed:,.2f}"
                return f"{parsed:,.2f} {currency.upper()}"
        except ValueError:
            return str(raw_price).strip()

    if order_amount is not None and str(order_amount).strip():
        try:
            amount = float(str(order_amount).replace(",", ""))
            if amount > 0:
                if currency.upper() == "USD":
                    return f"Market (${amount:,.2f})"
                return f"Market ({amount:,.0f} {currency.upper()})"
        except ValueError:
            pass

    if order_type.upper() == "MARKET":
        return "Market"
    return "0"


def _format_side_label(side: str, order_type: str, time_in_force: str) -> str:
    return format_toss_side_label(
        side,
        order_type,
        time_in_force,
        include_market=True,
    )


def _format_event_time(ordered_at: str, canceled_at: Optional[str]) -> str:
    for candidate in (canceled_at, ordered_at):
        formatted = format_iso_order_time(candidate)
        if formatted:
            return formatted
    return datetime.now().strftime("%H:%M:%S")


def parse_order_event(frame: Mapping[str, Any]) -> Optional[ParsedTossOrderEvent]:
    """Parse a Toss ``personal:order`` message frame.

    Returns ``None`` if the frame is not a valid ``personal:order`` message.
    Unknown enum values are preserved as strings per AsyncAPI forward-compat rules.
    """
    if frame.get("type") != "message":
        return None

    topic = str(frame.get("topic", "")).strip()
    if not topic.startswith("personal:order:"):
        return None

    data = frame.get("data")
    if not isinstance(data, Mapping):
        return None

    order = data.get("order")
    if not isinstance(order, Mapping):
        return None

    order_id = str(order.get("orderId", "")).strip()
    symbol = str(order.get("symbol", "")).strip()
    event = str(data.get("event", "")).strip().upper()
    if not order_id or not symbol or not event:
        return None

    execution = order.get("execution")
    exec_map = execution if isinstance(execution, Mapping) else {}

    def _opt_str(value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    return ParsedTossOrderEvent(
        event=event,
        order_id=order_id,
        symbol=symbol,
        side=str(order.get("side", "")).strip().upper() or "UNKNOWN",
        order_type=str(order.get("orderType", "")).strip().upper() or "UNKNOWN",
        time_in_force=str(order.get("timeInForce", "")).strip().upper() or "DAY",
        status=str(order.get("status", "")).strip().upper() or "UNKNOWN",
        quantity=_format_decimal_qty(order.get("quantity")),
        price=_opt_str(order.get("price")),
        order_amount=_opt_str(order.get("orderAmount")),
        currency=str(order.get("currency", "")).strip().upper()
        or ("KRW" if is_krx_symbol(symbol) else "USD"),
        ordered_at=str(order.get("orderedAt", "")).strip(),
        canceled_at=_opt_str(order.get("canceledAt")),
        filled_quantity=_format_decimal_qty(exec_map.get("filledQuantity")),
        average_filled_price=_opt_str(exec_map.get("averageFilledPrice")),
        filled_amount=_opt_str(exec_map.get("filledAmount")),
        commission=_opt_str(exec_map.get("commission")),
        tax=_opt_str(exec_map.get("tax")),
    )


class _OpenOrderSyncCoordinator:
    """Coalesces asynchronous open-order REST sync requests without dropping updates."""

    def __init__(self, sync_fn: Callable[[], Any]) -> None:
        self._sync_fn = sync_fn
        self._lock = threading.Lock()
        self._running = False
        self._pending = False

    def schedule(self) -> None:
        with self._lock:
            self._pending = True
            if self._running:
                return
            self._running = True

        try:
            threading.Thread(
                target=self._run,
                daemon=True,
                name="TossOpenOrderSyncThread",
            ).start()
        except Exception as exc:
            with self._lock:
                self._running = False
                self._pending = False
            logging.error("[TossWS] Failed to start open-order sync thread: %s", exc)

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    self._running = False
                    return
                self._pending = False

            try:
                self._sync_fn()
            except Exception as exc:
                logging.error("[TossWS] Open-order sync failed: %s", exc)


class TossEventHandler:
    """Handles Toss WebSocket frames on a dedicated non-blocking worker thread."""

    def __init__(
        self,
        *,
        notification_sender: Optional[Callable[[str], None]] = None,
        alert_publisher: Callable[..., Any] = add_alert,
        order_remover: Callable[[str], Any] = remove_order_state,
        open_order_sync: Optional[Callable[[], Any]] = None,
        stock_info_lookup: Callable[[str], Mapping[str, Any]] = trading_config.get_stock_info,
        trade_handler: Optional[Callable[[Mapping[str, Any]], Any]] = None,
        order_event_recorder: Optional[
            Callable[[BrokerOrderEvent], Optional[OrderAttribution]]
        ] = None,
        queue_size: int = _EVENT_QUEUE_SIZE,
    ) -> None:
        self._notification_sender = notification_sender
        self._alert_publisher = alert_publisher
        self._order_remover = order_remover
        self._stock_info_lookup = stock_info_lookup
        self._trade_handler = trade_handler
        self._order_event_recorder = order_event_recorder
        self._sync_coordinator = (
            _OpenOrderSyncCoordinator(open_order_sync)
            if open_order_sync is not None
            else None
        )

        self._recent_order_events: OrderedDict[tuple[str, ...], None] = OrderedDict()
        self._dedup_lock = threading.Lock()
        self._queue: queue.Queue[Optional[dict[str, Any]]] = queue.Queue(maxsize=queue_size)
        self._trade_lock = threading.Lock()
        self._pending_trades: dict[str, dict[str, Any]] = {}
        self._trade_wake = threading.Event()
        self._worker_lock = threading.Lock()
        self._worker_thread: Optional[threading.Thread] = None
        self._trade_worker_thread: Optional[threading.Thread] = None
        self._running = False
        self._last_queue_warning = 0.0

    def start(self) -> None:
        """Start the background event processing workers."""
        with self._worker_lock:
            self._running = True
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._worker_thread = threading.Thread(
                    target=self._worker_loop,
                    daemon=True,
                    name="TossWSEventWorker",
                )
                self._worker_thread.start()
            if self._trade_handler is not None and (
                self._trade_worker_thread is None or not self._trade_worker_thread.is_alive()
            ):
                self._trade_worker_thread = threading.Thread(
                    target=self._trade_worker_loop,
                    daemon=True,
                    name="TossWSTradeWorker",
                )
                self._trade_worker_thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        """Drain sentinels and stop background event processing workers."""
        with self._worker_lock:
            self._running = False
            thread = self._worker_thread
            trade_thread = self._trade_worker_thread
        if thread is not None and thread.is_alive():
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass
            thread.join(timeout=timeout)
        if trade_thread is not None and trade_thread.is_alive():
            self._trade_wake.set()
            trade_thread.join(timeout=timeout)
        with self._worker_lock:
            self._worker_thread = None
            self._trade_worker_thread = None

    def handle_frame(self, frame: dict[str, Any]) -> None:
        """Enqueue a WebSocket message frame without blocking the receive loop.

        ``trade:*`` frames are coalesced by topic on a separate worker so high
        market-data volume can never backpressure LOSSLESS ``personal:order`` events.
        """
        if not self._running:
            self.start()
        topic = str(frame.get("topic", "")).strip()
        if topic.startswith("trade:"):
            if self._trade_handler is None:
                return
            with self._trade_lock:
                self._pending_trades[topic] = frame
            self._trade_wake.set()
            return
        try:
            self._queue.put_nowait(frame)
        except queue.Full:
            now = time.monotonic()
            if (now - self._last_queue_warning) >= _QUEUE_WARNING_INTERVAL_SECONDS:
                logging.warning("[TossWS] Event queue full; scheduling open-order resync")
                self._last_queue_warning = now
            self.schedule_open_order_sync()

    def _trade_worker_loop(self) -> None:
        while self._running:
            self._trade_wake.wait(timeout=0.5)
            self._trade_wake.clear()
            if not self._running:
                break
            with self._trade_lock:
                batch = list(self._pending_trades.values())
                self._pending_trades.clear()
            if self._trade_handler is None:
                continue
            for frame in batch:
                if not self._running:
                    break
                try:
                    self._trade_handler(frame)
                except Exception as exc:
                    logging.error("[TossWS] Error processing trade frame: %s", exc)

    def schedule_open_order_sync(self) -> None:
        """Trigger a coalesced asynchronous REST open-order synchronization."""
        if self._sync_coordinator is not None:
            self._sync_coordinator.schedule()

    def _worker_loop(self) -> None:
        while self._running:
            try:
                frame = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if frame is None:
                break
            try:
                self.process_frame(frame)
            except Exception as exc:
                logging.error("[TossWS] Error processing frame: %s", exc)

    def _send_notification(self, message: str) -> None:
        sender = self._notification_sender or _notification_sender
        if sender is None:
            return
        try:
            sender(message)
        except Exception as exc:
            logging.warning("[TossWS] Notification send failed: %s", exc)

    def _is_duplicate_order_event(self, parsed: ParsedTossOrderEvent) -> bool:
        key = parsed.dedup_key
        with self._dedup_lock:
            if key in self._recent_order_events:
                self._recent_order_events.move_to_end(key)
                return True
            self._recent_order_events[key] = None
            if len(self._recent_order_events) > _MAX_RECENT_ORDER_EVENTS:
                self._recent_order_events.popitem(last=False)
            return False

    def process_frame(self, frame: Mapping[str, Any]) -> bool:
        """Process a single parsed WebSocket message frame synchronously."""
        topic = str(frame.get("topic", "")).strip()
        if topic.startswith("trade:"):
            if self._trade_handler is None:
                return False
            return bool(self._trade_handler(frame))
        if not topic.startswith("personal:order:"):
            logging.debug("[TossWS] Unhandled message topic=%s", topic)
            return False

        parsed = parse_order_event(frame)
        if parsed is None:
            logging.warning("[TossWS] Malformed personal:order frame received")
            return False

        if self._is_duplicate_order_event(parsed):
            logging.info(
                "[TossWS] Skipping duplicate order event event=%s order=%s",
                parsed.event,
                _mask_order_id(parsed.order_id),
            )
            return True

        self._handle_order_event(parsed)
        return True

    def _record_order_event(
        self,
        event: ParsedTossOrderEvent,
        *,
        effective_event: Optional[str] = None,
    ) -> tuple[bool, Optional[OrderAttribution]]:
        if self._order_event_recorder is None:
            return False, None
        lifecycle_type = _TOSS_WS_EVENT_TO_LIFECYCLE.get(effective_event or event.event)
        if not lifecycle_type:
            return True, None

        def _parse_num(raw: Optional[str]) -> Optional[float]:
            if raw is None:
                return None
            text = str(raw).replace(",", "").strip()
            if not text:
                return None
            try:
                parsed = float(text)
            except ValueError:
                return None
            return None if parsed != parsed else parsed

        broker_event = BrokerOrderEvent(
            broker="toss",
            order_id=event.order_id,
            event_type=lifecycle_type,
            filled_qty=_parse_num(event.filled_quantity),
            filled_price=_parse_num(event.average_filled_price),
            is_cumulative=True,
            filled_amount=_parse_num(event.filled_amount),
            commission=_parse_num(event.commission),
            tax=_parse_num(event.tax),
            event_time=event.canceled_at or event.ordered_at or None,
            canceled_at=event.canceled_at,
        )
        try:
            return True, self._order_event_recorder(broker_event)
        except Exception as exc:
            logging.warning(
                "[TossWS] Failed to record order lifecycle event for %s: %s",
                _mask_order_id(event.order_id),
                exc,
            )
            return True, None

    def _handle_order_event(self, event: ParsedTossOrderEvent) -> None:
        effective_event = _resolve_effective_event(event)
        time_str = _format_event_time(event.ordered_at, event.canceled_at)
        side_label = _format_side_label(event.side, event.order_type, event.time_in_force)

        if effective_event in {"FILL", "PARTIAL_FILL"}:
            price_text = _format_price(
                event.average_filled_price or event.price,
                currency=event.currency,
                order_type=event.order_type,
                order_amount=event.order_amount,
            )
            amount_suffix = _format_filled_amount_suffix(event)
        else:
            price_text = _format_price(
                event.price,
                currency=event.currency,
                order_type=event.order_type,
                order_amount=event.order_amount,
            )
            amount_suffix = ""

        if effective_event == "PARTIAL_FILL":
            qty_text = f"{event.filled_quantity}/{event.quantity}"
        elif effective_event == "FILL" and event.filled_quantity != "0":
            qty_text = event.filled_quantity
        else:
            qty_text = event.quantity

        price_display = f"{price_text}{amount_suffix}"

        stock_info = self._stock_info_lookup(event.symbol) or {}
        stock_name = str(stock_info.get("name", "")).strip()
        is_kr = event.currency == "KRW" or is_krx_symbol(event.symbol)
        display_target = (
            f"{stock_name} ({event.symbol})" if is_kr and stock_name else event.symbol
        )

        recorder_enabled, attribution = self._record_order_event(
            event,
            effective_event=effective_event,
        )
        origin_badge = (
            f"[{attribution.label}]"
            if attribution is not None
            else ("[MANUAL]" if recorder_enabled else "")
        )

        event_log_label = (
            f"{effective_event}(raw={event.event},status={event.status})"
            if effective_event != event.event
            else effective_event
        )
        logging.info(
            "[TossWS] %s|%s|%s|%s%s|Qty:%s|Prc:%s|No:%s",
            time_str,
            side_label,
            event_log_label,
            f"{origin_badge}|" if origin_badge else "",
            event.symbol,
            qty_text,
            price_display,
            _mask_order_id(event.order_id),
        )

        if effective_event in _INTERMEDIATE_EVENTS:
            return

        tag, emoji = _EVENT_TAG_AND_EMOJI.get(
            effective_event,
            (effective_event or "OTH", "📌"),
        )
        alert_level = "ERROR" if "REJ" in tag else "INFO"

        self._alert_publisher(
            f"[TOSS]{origin_badge}[{tag}] {side_label} {event.symbol} {qty_text} @ {price_display}",
            level=alert_level,
        )

        self._send_notification(
            OperatorNotification(
                emoji=emoji,
                title=f"[TOSS]{origin_badge} {tag}",
                header_suffix=f"{side_label} {display_target}",
                body_lines=(f"Qty: {qty_text} @ {price_display}",),
            )
        )

        if effective_event in _TERMINAL_EVENTS:
            self._order_remover(event.order_id)

        self.schedule_open_order_sync()
