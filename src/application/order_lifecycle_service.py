# -*- coding: utf-8 -*-
"""Strategy-order lifecycle tracking, attribution, and broker reconciliation."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ContextManager
from zoneinfo import ZoneInfo

from domain.order_formatting import normalize_broker_order_id

_KST = ZoneInfo("Asia/Seoul")
_DEFAULT_IN_FLIGHT_WAIT_SECONDS = 3.0

TERMINAL_EXECUTION_STATUSES = frozenset({"FILLED", "CANCELED", "REJECTED", "EXPIRED"})

ORDER_LIFECYCLE_FIELDS = (
    "broker_order_id",
    "previous_broker_order_ids",
    "execution_status",
    "filled_qty",
    "avg_filled_price",
    "filled_amount",
    "commission",
    "tax",
    "fills",
    "filled_at",
    "canceled_at",
    "last_event_at",
    "reject_reason",
)

_STATUS_RANK = {
    "": 0,
    "SUBMITTED": 1,
    "OPEN": 2,
    "REPLACED": 2,
    "PARTIAL_FILLED": 3,
    "CANCELED": 4,
    "EXPIRED": 4,
    "REJECTED": 4,
    "FILLED": 5,
}

_STRATEGY_LABELS = {
    "raoeo": "RAOEO",
    "va": "VA",
    "rebalancing": "REBALANCING",
    "cash_funding": "CASH_FUNDING",
}


@dataclass(frozen=True)
class BrokerOrderEvent:
    """Broker-neutral order lifecycle update from WebSocket or REST reconciliation."""

    broker: str
    order_id: str
    event_type: str
    original_order_id: str | None = None
    filled_qty: float | None = None
    filled_price: float | None = None
    is_cumulative: bool = False
    filled_amount: float | None = None
    commission: float | None = None
    tax: float | None = None
    event_time: str | None = None
    filled_at: str | None = None
    canceled_at: str | None = None
    reason: str | None = None
    fill_key: str | None = None


@dataclass(frozen=True)
class OrderAttribution:
    """Strategy attribution resolved for a broker order."""

    broker: str
    date: str
    strategy_key: str
    label: str
    reason: str
    correlation_id: str | None
    execution_status: str


def strategy_label_for_key(strategy_key: str) -> str:
    """Return a concise uppercase badge for a strategy history key."""
    key = str(strategy_key or "").strip().lower()
    return _STRATEGY_LABELS.get(key, key.upper() or "STRATEGY")


def _compact_number(value: float) -> int | float:
    rounded = round(float(value), 6)
    if rounded.is_integer():
        return int(rounded)
    return rounded


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return None if parsed != parsed else parsed


def _now_iso() -> str:
    return datetime.now(_KST).isoformat(timespec="seconds")


def merge_order_lifecycle_fields(
    previous: Mapping[str, Any],
    updated: dict[str, Any],
) -> dict[str, Any]:
    """Preserve recorded execution lifecycle state when rewriting strategy history."""
    merged = dict(updated)

    prev_status = str(previous.get("execution_status") or "").strip().upper()
    new_status = str(merged.get("execution_status") or "").strip().upper()
    if _STATUS_RANK.get(prev_status, 0) > _STATUS_RANK.get(new_status, 0):
        merged["execution_status"] = prev_status

    for field in ORDER_LIFECYCLE_FIELDS:
        if field == "execution_status":
            continue
        prev_val = previous.get(field)
        if prev_val is None:
            continue
        if field == "previous_broker_order_ids":
            combined: list[str] = []
            for candidate in (*(prev_val or ()), *(merged.get(field) or ())):
                text = str(candidate).strip()
                if text and text not in combined:
                    combined.append(text)
            if combined:
                merged[field] = combined
        elif field == "filled_qty":
            prev_num = _to_float(prev_val) or 0.0
            new_num = _to_float(merged.get(field)) or 0.0
            if prev_num > new_num or field not in merged:
                merged[field] = prev_val
        elif field not in merged or merged[field] in (None, "", []):
            merged[field] = prev_val

    return merged


def _iter_broker_order_records(
    history: list[Any],
    broker: str,
    *,
    max_dates: int | None = None,
) -> Iterable[tuple[str, str, dict[str, Any]]]:
    """Yield ``(date, strategy_key, order_dict)`` for one broker newest-first."""
    broker_key = str(broker or "").strip().lower()
    seen_dates = 0

    for entry in history:
        if not isinstance(entry, dict):
            continue
        if max_dates is not None and seen_dates >= max_dates:
            break
        date_str = str(entry.get("date") or "")
        brokers = entry.get("brokers")
        if isinstance(brokers, dict):
            container = brokers.get(broker_key)
            if not isinstance(container, dict):
                continue
        else:
            container = entry
        seen_dates += 1

        raoeo_data = container.get("raoeo")
        if isinstance(raoeo_data, dict):
            for order in raoeo_data.get("orders", []):
                if isinstance(order, dict):
                    yield date_str, "raoeo", order
            for order in raoeo_data.get("cash_funding_results", []):
                if isinstance(order, dict):
                    yield date_str, "cash_funding", order

        for strategy_key in ("va", "rebalancing"):
            strat_data = container.get(strategy_key)
            if isinstance(strat_data, dict):
                for order in strat_data.get("orders", []):
                    if isinstance(order, dict):
                        yield date_str, strategy_key, order


def _order_matches_id(broker: str, order: Mapping[str, Any], target_norm: str) -> bool:
    if not target_norm:
        return False
    current_norm = normalize_broker_order_id(broker, order.get("broker_order_id"))
    if current_norm and current_norm == target_norm:
        return True
    previous_ids = order.get("previous_broker_order_ids")
    if isinstance(previous_ids, list):
        for prev_id in previous_ids:
            if normalize_broker_order_id(broker, prev_id) == target_norm:
                return True
    return False


def _find_matching_order(
    history: list[Any],
    broker: str,
    order_id: str,
    original_order_id: str | None = None,
) -> tuple[str, str, dict[str, Any], bool] | None:
    """Find a strategy order matching ``order_id`` or fallback ``original_order_id``.

    Returns ``(date, strategy_key, order_dict, matched_via_original)`` or ``None``.
    """
    norm_id = normalize_broker_order_id(broker, order_id)
    if norm_id:
        for date_str, strategy_key, order in _iter_broker_order_records(history, broker):
            if _order_matches_id(broker, order, norm_id):
                return date_str, strategy_key, order, False

    norm_orig = normalize_broker_order_id(broker, original_order_id)
    if norm_orig and norm_orig != "0":
        for date_str, strategy_key, order in _iter_broker_order_records(history, broker):
            if _order_matches_id(broker, order, norm_orig):
                return date_str, strategy_key, order, True

    return None


def _record_previous_order_id(order: dict[str, Any], broker: str, order_id: str) -> bool:
    text = str(order_id or "").strip()
    if not text:
        return False
    norm = normalize_broker_order_id(broker, text)
    if not norm or norm == "0":
        return False
    previous = order.get("previous_broker_order_ids")
    if not isinstance(previous, list):
        previous = []
    if any(normalize_broker_order_id(broker, existing) == norm for existing in previous):
        return False
    previous.append(text)
    order["previous_broker_order_ids"] = previous
    return True


def _apply_status(order: dict[str, Any], next_status: str) -> bool:
    current = str(order.get("execution_status") or "").strip().upper()
    if next_status == current:
        return False

    if next_status == "OPEN":
        if current in {"", "SUBMITTED", "REPLACED"}:
            order["execution_status"] = "OPEN"
            return True
        return False

    if next_status == "REPLACED":
        if current not in TERMINAL_EXECUTION_STATUSES:
            order["execution_status"] = "REPLACED"
            return True
        return False

    if next_status == "PARTIAL_FILLED":
        if current not in {"FILLED", "CANCELED", "EXPIRED"}:
            order["execution_status"] = "PARTIAL_FILLED"
            return True
        return False

    if next_status == "FILLED":
        order["execution_status"] = "FILLED"
        return True

    if next_status in {"CANCELED", "EXPIRED", "REJECTED"}:
        if current != "FILLED":
            order["execution_status"] = next_status
            return True
        return False

    return False


def _apply_cumulative_fill_metrics(
    order: dict[str, Any],
    event: BrokerOrderEvent,
) -> bool:
    changed = False
    existing_qty = _to_float(order.get("filled_qty"))
    event_qty = _to_float(event.filled_qty)
    event_price = _to_float(event.filled_price)
    event_amount = _to_float(event.filled_amount)

    if event_qty is not None and event_qty >= 0:
        if existing_qty is None or event_qty > existing_qty or (
            event_qty == existing_qty and "filled_qty" not in order
        ):
            compact_qty = _compact_number(event_qty)
            if order.get("filled_qty") != compact_qty:
                order["filled_qty"] = compact_qty
                changed = True

    effective_qty = _to_float(order.get("filled_qty")) or 0.0
    if effective_qty > 0 and event_price is not None and event_price > 0:
        compact_price = _compact_number(event_price)
        if order.get("avg_filled_price") != compact_price:
            order["avg_filled_price"] = compact_price
            changed = True

    if effective_qty > 0:
        if event_amount is not None and event_amount > 0:
            compact_amount = _compact_number(event_amount)
            if order.get("filled_amount") != compact_amount:
                order["filled_amount"] = compact_amount
                changed = True
        elif order.get("avg_filled_price") is not None and "filled_amount" not in order:
            computed = _compact_number(effective_qty * float(order["avg_filled_price"]))
            order["filled_amount"] = computed
            changed = True

    for attr, field in (("commission", "commission"), ("tax", "tax")):
        val = _to_float(getattr(event, attr))
        if val is not None and val >= 0:
            compact_val = _compact_number(val)
            if order.get(field) != compact_val:
                order[field] = compact_val
                changed = True

    return changed


def _apply_incremental_fill(
    order: dict[str, Any],
    event: BrokerOrderEvent,
    timestamp: str,
) -> tuple[bool, str]:
    """Append one incremental fill slice (KIS WS) and recompute totals."""
    slice_qty = _to_float(event.filled_qty)
    slice_price = _to_float(event.filled_price)
    if slice_qty is None or slice_qty <= 0:
        return False, "PARTIAL_FILLED"

    fills = order.get("fills")
    if not isinstance(fills, list):
        fills = []

    fill_key = str(event.fill_key or "").strip()
    if fill_key and any(isinstance(item, dict) and item.get("key") == fill_key for item in fills):
        existing_qty = _to_float(order.get("filled_qty")) or 0.0
        ordered_qty = _to_float(order.get("qty")) or 0.0
        target_status = (
            "FILLED"
            if (ordered_qty > 0 and existing_qty >= ordered_qty)
            else "PARTIAL_FILLED"
        )
        return False, target_status

    fill_entry: dict[str, Any] = {
        "qty": _compact_number(slice_qty),
        "price": _compact_number(slice_price) if slice_price is not None else 0,
        "time": event.event_time or timestamp,
    }
    if fill_key:
        fill_entry["key"] = fill_key
    fills.append(fill_entry)
    order["fills"] = fills

    total_qty = sum((_to_float(item.get("qty")) or 0.0) for item in fills if isinstance(item, dict))
    total_notional = sum(
        (_to_float(item.get("qty")) or 0.0) * (_to_float(item.get("price")) or 0.0)
        for item in fills
        if isinstance(item, dict)
    )

    existing_qty = _to_float(order.get("filled_qty")) or 0.0
    if total_qty >= existing_qty:
        order["filled_qty"] = _compact_number(total_qty)
        if total_qty > 0 and total_notional > 0:
            order["filled_amount"] = _compact_number(total_notional)
            order["avg_filled_price"] = _compact_number(total_notional / total_qty)

    effective_qty = _to_float(order.get("filled_qty")) or total_qty
    ordered_qty = _to_float(order.get("qty")) or 0.0
    if ordered_qty > 0 and effective_qty < ordered_qty:
        return True, "PARTIAL_FILLED"
    return True, "FILLED"


class OrderLifecycleService:
    """Track strategy order fills, cancels, and replacements in strategy_history.json."""

    def __init__(
        self,
        *,
        load: Callable[[], list[dict[str, Any]]],
        save: Callable[[list[dict[str, Any]]], bool],
        lock: Callable[[], ContextManager[Any]] = nullcontext,
        now_provider: Callable[[], str] = _now_iso,
        in_flight_wait_seconds: float = _DEFAULT_IN_FLIGHT_WAIT_SECONDS,
    ) -> None:
        self._load = load
        self._save = save
        self._lock = lock
        self._now = now_provider
        self._in_flight_wait_seconds = max(0.0, float(in_flight_wait_seconds))
        self._in_flight_cond = threading.Condition()
        self._in_flight_counts: dict[str, int] = {}
        self._submission_generations: dict[str, int] = {}

    @contextmanager
    def track_submission(self, broker: str) -> Iterator[None]:
        """Mark a broker order submission in flight until its broker ID is persisted."""
        broker_key = str(broker or "").strip().lower()
        if not broker_key:
            yield
            return
        with self._in_flight_cond:
            self._in_flight_counts[broker_key] = (
                self._in_flight_counts.get(broker_key, 0) + 1
            )
        try:
            yield
        finally:
            with self._in_flight_cond:
                remaining = self._in_flight_counts.get(broker_key, 1) - 1
                if remaining <= 0:
                    self._in_flight_counts.pop(broker_key, None)
                else:
                    self._in_flight_counts[broker_key] = remaining
                self._submission_generations[broker_key] = (
                    self._submission_generations.get(broker_key, 0) + 1
                )
                self._in_flight_cond.notify_all()

    def _safe_load(self) -> list[dict[str, Any]]:
        history = self._load()
        return history if isinstance(history, list) else []

    def lookup(
        self,
        broker: str,
        order_id: str,
        *,
        original_order_id: str | None = None,
    ) -> OrderAttribution | None:
        """Resolve strategy attribution for a broker order without mutating history."""
        with self._lock():
            history = self._safe_load()
            found = _find_matching_order(history, broker, order_id, original_order_id)
            if found is None:
                return None
            date_str, strategy_key, order, _ = found
            return OrderAttribution(
                broker=str(broker).strip().lower(),
                date=date_str,
                strategy_key=strategy_key,
                label=strategy_label_for_key(strategy_key),
                reason=str(order.get("reason") or ""),
                correlation_id=order.get("correlation_id"),
                execution_status=str(order.get("execution_status") or "SUBMITTED"),
            )

    def link_replaced_order(
        self,
        broker: str,
        old_order_id: str,
        new_order_id: str,
    ) -> OrderAttribution | None:
        """Attach a replacement broker order ID after a modify action."""
        broker_key = str(broker or "").strip().lower()
        new_clean = str(new_order_id or "").strip()
        if not new_clean:
            return None

        with self._lock():
            history = self._safe_load()
            found = _find_matching_order(history, broker_key, old_order_id)
            if found is None:
                return None
            date_str, strategy_key, order, _ = found
            changed = False
            current_id = str(order.get("broker_order_id") or "").strip()
            if normalize_broker_order_id(broker_key, current_id) != normalize_broker_order_id(
                broker_key, new_clean
            ):
                if current_id:
                    _record_previous_order_id(order, broker_key, current_id)
                order["broker_order_id"] = new_clean
                changed = True
            if _apply_status(order, "OPEN"):
                changed = True
            if changed:
                order["last_event_at"] = self._now()
                self._save(history)
            return OrderAttribution(
                broker=broker_key,
                date=date_str,
                strategy_key=strategy_key,
                label=strategy_label_for_key(strategy_key),
                reason=str(order.get("reason") or ""),
                correlation_id=order.get("correlation_id"),
                execution_status=str(order.get("execution_status") or "OPEN"),
            )

    def record_broker_event(self, event: BrokerOrderEvent) -> OrderAttribution | None:
        """Update a matched strategy order's lifecycle state and return its attribution.

        Returns ``None`` when the order does not belong to any recorded strategy
        order (indicating a manual order). If a strategy submission is currently
        in flight for the same broker, waits briefly for it to persist its
        ``broker_order_id`` before classifying an unmatched event as manual.
        """
        broker_key = str(event.broker or "").strip().lower()
        event_type = str(event.event_type or "").strip().upper()
        if not broker_key or not event_type:
            return None

        deadline: float | None = None
        while True:
            with self._in_flight_cond:
                gen_before = self._submission_generations.get(broker_key, 0)

            attribution = self._record_broker_event_once(broker_key, event_type, event)
            if attribution is not None:
                return attribution

            if self._in_flight_wait_seconds <= 0:
                return None

            with self._in_flight_cond:
                while (
                    self._submission_generations.get(broker_key, 0) == gen_before
                    and self._in_flight_counts.get(broker_key, 0) > 0
                ):
                    if deadline is None:
                        deadline = time.monotonic() + self._in_flight_wait_seconds
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                    self._in_flight_cond.wait(timeout=remaining)
                if self._submission_generations.get(broker_key, 0) == gen_before:
                    return None

    def _record_broker_event_once(
        self,
        broker_key: str,
        event_type: str,
        event: BrokerOrderEvent,
    ) -> OrderAttribution | None:
        with self._lock():
            history = self._safe_load()
            found = _find_matching_order(
                history,
                broker_key,
                event.order_id,
                event.original_order_id,
            )
            if found is None:
                return None

            date_str, strategy_key, order, matched_via_original = found
            changed = False
            timestamp = event.event_time or self._now()

            # Track order-number chains (e.g. KIS OODER_NO on modify/cancel)
            event_id_clean = str(event.order_id or "").strip()
            current_id = str(order.get("broker_order_id") or "").strip()
            if (
                matched_via_original
                and event_id_clean
                and normalize_broker_order_id(broker_key, event_id_clean)
                != normalize_broker_order_id(broker_key, current_id)
            ):
                if event_type in {"OPEN", "REPLACED", "PARTIAL_FILL", "FILL"}:
                    if current_id:
                        _record_previous_order_id(order, broker_key, current_id)
                    order["broker_order_id"] = event_id_clean
                    changed = True
                else:
                    if _record_previous_order_id(order, broker_key, event_id_clean):
                        changed = True

            if event_type in {"FILL", "PARTIAL_FILL"}:
                if event.is_cumulative:
                    if _apply_cumulative_fill_metrics(order, event):
                        changed = True
                    target_status = "FILLED" if event_type == "FILL" else "PARTIAL_FILLED"
                else:
                    fill_changed, target_status = _apply_incremental_fill(
                        order, event, timestamp
                    )
                    if fill_changed:
                        changed = True
                if _apply_status(order, target_status):
                    changed = True
                fill_ts = event.filled_at or timestamp
                if target_status == "FILLED" and order.get("filled_at") != fill_ts:
                    order["filled_at"] = fill_ts
                    changed = True
            elif event_type == "OPEN":
                if event.is_cumulative and _apply_cumulative_fill_metrics(order, event):
                    changed = True
                if _apply_status(order, "OPEN"):
                    changed = True
            elif event_type == "CANCELED":
                if event.is_cumulative and _apply_cumulative_fill_metrics(order, event):
                    changed = True
                if _apply_status(order, "CANCELED"):
                    changed = True
                cancel_ts = event.canceled_at or timestamp
                if order.get("execution_status") == "CANCELED" and not order.get("canceled_at"):
                    order["canceled_at"] = cancel_ts
                    changed = True
            elif event_type == "EXPIRED":
                if event.is_cumulative and _apply_cumulative_fill_metrics(order, event):
                    changed = True
                if _apply_status(order, "EXPIRED"):
                    changed = True
            elif event_type == "REJECTED":
                if _apply_status(order, "REJECTED"):
                    changed = True
                if event.reason and order.get("reject_reason") != event.reason:
                    order["reject_reason"] = event.reason
                    changed = True
            elif event_type == "REPLACED":
                if _apply_status(order, "REPLACED"):
                    changed = True

            if changed:
                order["last_event_at"] = timestamp
                self._save(history)

            return OrderAttribution(
                broker=broker_key,
                date=date_str,
                strategy_key=strategy_key,
                label=strategy_label_for_key(strategy_key),
                reason=str(order.get("reason") or ""),
                correlation_id=order.get("correlation_id"),
                execution_status=str(order.get("execution_status") or "SUBMITTED"),
            )

    def list_unresolved_orders(
        self,
        broker: str,
        *,
        max_dates: int = 10,
    ) -> list[dict[str, Any]]:
        """Return recent accepted strategy orders that have not reached a terminal state."""
        broker_key = str(broker or "").strip().lower()
        unresolved: list[dict[str, Any]] = []
        with self._lock():
            history = self._safe_load()
            for date_str, strategy_key, order in _iter_broker_order_records(
                history, broker_key, max_dates=max_dates
            ):
                if not order.get("success", False):
                    continue
                order_id = str(order.get("broker_order_id") or "").strip()
                if not order_id:
                    continue
                status = str(order.get("execution_status") or "SUBMITTED").strip().upper()
                if status in TERMINAL_EXECUTION_STATUSES:
                    continue
                unresolved.append(
                    {
                        "date": date_str,
                        "broker": broker_key,
                        "strategy_key": strategy_key,
                        "broker_order_id": order_id,
                        "previous_broker_order_ids": list(
                            order.get("previous_broker_order_ids") or []
                        ),
                        "ticker": order.get("ticker", ""),
                        "side": order.get("side", ""),
                        "order_type": order.get("order_type", ""),
                        "qty": order.get("qty", 0),
                        "execution_status": status,
                    }
                )
        return unresolved

    def reconcile_orders(
        self,
        broker: str,
        fetch_events: Callable[[list[dict[str, Any]]], list[BrokerOrderEvent]],
        *,
        max_dates: int = 10,
    ) -> int:
        """Reconcile unresolved strategy orders against broker REST snapshots."""
        unresolved = self.list_unresolved_orders(broker, max_dates=max_dates)
        if not unresolved:
            return 0
        events = fetch_events(unresolved)
        updated = 0
        for event in events:
            if self.record_broker_event(event) is not None:
                updated += 1
        return updated
