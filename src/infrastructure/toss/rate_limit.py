from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from datetime import time as dt_time
from typing import Any, Callable, Mapping, cast

KST = timezone(timedelta(hours=9))
_ORDER_INFO_PEAK_START = dt_time(9, 0)
_ORDER_INFO_PEAK_END = dt_time(9, 10)
_ORDER_INFO_PEAK_LIMIT = 3.0

DEFAULT_GROUP_LIMITS: dict[str, int] = {
    "AUTH": 5,
    "ACCOUNT": 1,
    "ASSET": 5,
    "TRANSACTION": 5,
    "STOCK": 5,
    "STOCK_ALL": 1,
    "STOCK_TRADING_TREND": 10,
    "MARKET_INFO": 3,
    "MARKET_DATA": 15,
    "MARKET_DATA_CHART": 20,
    "RANKING": 5,
    "MARKET_INDICATOR_PRICE": 10,
    "MARKET_INDICATOR": 10,
    "MARKET_INDICATOR_CHART": 5,
    "SECTOR": 5,
    "SECTOR_RANKING": 5,
    "ORDER": 10,
    "ORDER_HISTORY": 5,
    "ORDER_INFO": 6,
    "CONDITIONAL_ORDER": 5,
    "CONDITIONAL_ORDER_HISTORY": 10,
}


@dataclass
class _Bucket:
    limit: float
    tokens: float
    updated_at: float
    server_limit: float | None = None
    blocked_until: float = 0.0


class TossRateLimitManager:
    """Client-side token bucket for Toss Invest rate-limit groups."""

    def __init__(
        self,
        *,
        default_limits: Mapping[str, int] = DEFAULT_GROUP_LIMITS,
        min_request_interval: float = 0.0,
        sleep_func: Callable[[float], None] = time.sleep,
        monotonic_func: Callable[[], float] = time.monotonic,
        jitter_func: Callable[[float, float], float] = random.uniform,
        now_kst_func: Callable[[], datetime] | None = None,
    ):
        self._default_limits = dict(default_limits)
        self._min_request_interval = max(0.0, min_request_interval)
        self._sleep = sleep_func
        self._monotonic = monotonic_func
        self._jitter = jitter_func
        self._now_kst = now_kst_func or (lambda: datetime.now(KST))
        self._buckets: dict[str, _Bucket] = {}
        self._next_request_at = 0.0
        self._lock = threading.RLock()

    def wait(self, group: str) -> None:
        normalized = group.upper()
        while True:
            with self._lock:
                bucket = self._bucket_for(normalized)
                effective_limit = self._effective_limit(normalized, bucket)
                now = self._monotonic()
                if bucket.blocked_until > now:
                    wait_seconds = bucket.blocked_until - now
                else:
                    if bucket.blocked_until > 0.0:
                        bucket.blocked_until = 0.0
                        bucket.tokens = max(bucket.tokens, 1.0)
                        bucket.updated_at = now
                    self._refill(bucket, effective_limit)
                    if bucket.tokens >= 1.0:
                        bucket.tokens -= 1.0
                        now = self._monotonic()
                        if self._min_request_interval > 0.0:
                            request_at = max(now, self._next_request_at)
                            self._next_request_at = request_at + self._min_request_interval
                            wait_seconds = max(0.0, request_at - now)
                        else:
                            wait_seconds = 0.0
                        break
                    wait_seconds = max(0.0, (1.0 - bucket.tokens) / effective_limit)
            if wait_seconds > 0.0:
                self._sleep(wait_seconds)
        if wait_seconds > 0.0:
            self._sleep(wait_seconds)

    def update_from_headers(self, group: str, headers: Mapping[str, object]) -> None:
        normalized = group.upper()
        with self._lock:
            bucket = self._bucket_for(normalized)
            limit = _positive_float(_get_header(headers, "X-RateLimit-Limit"))
            remaining = _non_negative_float(_get_header(headers, "X-RateLimit-Remaining"))
            reset = _non_negative_float(_get_header(headers, "X-RateLimit-Reset"))

            if limit is not None:
                bucket.server_limit = limit
                bucket.limit = limit
            effective_limit = self._effective_limit(normalized, bucket)
            bucket.tokens = min(bucket.tokens, effective_limit)
            now = self._monotonic()
            if remaining is not None:
                bucket.tokens = min(remaining, effective_limit)
                bucket.updated_at = now
                if remaining > 0:
                    bucket.blocked_until = 0.0
            if reset is not None and remaining == 0:
                bucket.blocked_until = max(bucket.blocked_until, now + reset)

    def retry_delay(self, headers: Mapping[str, object], attempt: int) -> float:
        retry_after = _non_negative_float(_get_header(headers, "Retry-After"))
        if retry_after is not None:
            return retry_after

        reset = _non_negative_float(_get_header(headers, "X-RateLimit-Reset"))
        if reset is not None:
            return reset

        backoff = min(2.0**attempt, 30.0)
        return backoff + self._jitter(0.0, min(0.25 * backoff, 1.0))

    def sleep(self, seconds: float) -> None:
        self._sleep(max(0.0, seconds))

    def _bucket_for(self, normalized: str) -> _Bucket:
        bucket = self._buckets.get(normalized)
        if bucket is not None:
            return bucket

        limit = float(self._default_limits.get(normalized, 1))
        bucket = _Bucket(limit=limit, tokens=limit, updated_at=self._monotonic())
        self._buckets[normalized] = bucket
        return bucket

    def _effective_limit(self, normalized: str, bucket: _Bucket) -> float:
        base_limit = (
            bucket.server_limit
            if bucket.server_limit is not None
            else float(self._default_limits.get(normalized, bucket.limit))
        )
        if normalized == "ORDER_INFO" and self._is_order_info_peak():
            return min(base_limit, _ORDER_INFO_PEAK_LIMIT)
        return base_limit

    def _is_order_info_peak(self) -> bool:
        now = self._now_kst()
        if now.tzinfo is not None:
            now = now.astimezone(KST)
        current_time = now.time()
        return _ORDER_INFO_PEAK_START <= current_time < _ORDER_INFO_PEAK_END

    def _refill(self, bucket: _Bucket, effective_limit: float) -> None:
        now = self._monotonic()
        elapsed = max(0.0, now - bucket.updated_at)
        bucket.tokens = min(effective_limit, bucket.tokens + elapsed * effective_limit)
        bucket.updated_at = now


def _get_header(headers: Mapping[str, object], name: str) -> object:
    value = headers.get(name)
    if value is not None:
        return value
    target = name.lower()
    for key, candidate in headers.items():
        if str(key).lower() == target:
            return candidate
    return None


def _positive_float(value: object) -> float | None:
    parsed = _non_negative_float(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def _non_negative_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(cast(Any, value))
    except (TypeError, ValueError):
        return None
    if parsed < 0:
        return None
    return parsed


DEFAULT_RATE_LIMIT_MANAGER = TossRateLimitManager()
