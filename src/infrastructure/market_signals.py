# -*- coding: utf-8 -*-
"""External market-calendar and sentiment adapter."""

import logging
import threading
import time
from datetime import datetime, timedelta
from datetime import time as dt_time
from typing import Callable, Dict, Optional, Tuple, Union, cast

import pytz

try:
    import fear_and_greed
    FG_AVAILABLE = True
except ImportError:
    fear_and_greed = None
    FG_AVAILABLE = False

try:
    import pandas_market_calendars as mcal
except ImportError:
    mcal = None


_fg_cache = {"value": 50.0, "last_update": 0.0}
_DEFAULT_US_REBALANCING_WINDOW = ("09:40", "15:40")
_us_rebalancing_window_cache: Dict[str, Optional[Tuple[str, str]]] = {}
_us_rebalancing_window_lock = threading.Lock()


def clear_us_rebalancing_window_cache() -> None:
    """Clear the cached Toss US market-calendar rebalancing windows."""
    with _us_rebalancing_window_lock:
        _us_rebalancing_window_cache.clear()


def _fetch_toss_us_calendar(us_date: str) -> dict[str, object]:
    from infrastructure.toss.auth import load_access_token
    from infrastructure.toss.rest.market_info import get_us_market_calendar

    access_token = load_access_token()
    return get_us_market_calendar(access_token=access_token, date=us_date)


def _parse_iso_datetime(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing ISO datetime string in market calendar")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Market calendar timestamp must include timezone offset")
    return parsed


def _fallback_us_rebalancing_window(us_date: str) -> Optional[Tuple[str, str]]:
    try:
        parsed_date = datetime.strptime(us_date, "%Y-%m-%d")
    except ValueError:
        return _DEFAULT_US_REBALANCING_WINDOW
    if parsed_date.weekday() >= 5:
        return None
    if not _has_market_session("NYSE", parsed_date):
        return None
    return _DEFAULT_US_REBALANCING_WINDOW


def get_us_rebalancing_window(
    us_date: str,
    *,
    fetch_calendar: Optional[Callable[[str], dict[str, object]]] = None,
    open_offset_minutes: int = 10,
    close_offset_minutes: int = 20,
) -> Optional[Tuple[str, str]]:
    """Return daily-cached ET (start, end) rebalancing window for a US date.

    Uses Toss ``GET /api/v1/market-calendar/US`` to detect holidays and early
    closes (e.g. 13:00 ET -> 09:40..12:40). Falls back safely on API errors.
    """
    with _us_rebalancing_window_lock:
        if us_date in _us_rebalancing_window_cache:
            return _us_rebalancing_window_cache[us_date]

    loader = fetch_calendar or _fetch_toss_us_calendar
    try:
        calendar = loader(us_date)
        today = calendar.get("today") if isinstance(calendar, dict) else None
        if not isinstance(today, dict):
            raise ValueError("Toss US market calendar response missing 'today'")

        regular = today.get("regularMarket")
        if regular is None:
            window: Optional[Tuple[str, str]] = None
        else:
            if not isinstance(regular, dict):
                raise ValueError("Invalid regularMarket entry in US market calendar")
            tz_et = pytz.timezone("US/Eastern")
            start_et = _parse_iso_datetime(regular.get("startTime")).astimezone(tz_et)
            end_et = _parse_iso_datetime(regular.get("endTime")).astimezone(tz_et)
            window_start = start_et + timedelta(minutes=open_offset_minutes)
            window_end = end_et - timedelta(minutes=close_offset_minutes)
            if window_start > window_end:
                window = None
            else:
                window = (
                    window_start.strftime("%H:%M"),
                    window_end.strftime("%H:%M"),
                )
    except Exception as error:
        logging.warning(
            "[MarketUtils] Failed to fetch Toss US market calendar for %s: %s; "
            "using fallback window",
            us_date,
            error,
        )
        return _fallback_us_rebalancing_window(us_date)

    with _us_rebalancing_window_lock:
        if len(_us_rebalancing_window_cache) >= 30:
            oldest_key = next(iter(_us_rebalancing_window_cache))
            _us_rebalancing_window_cache.pop(oldest_key, None)
        _us_rebalancing_window_cache[us_date] = window
    return window


def get_us_market_status(date: Optional[Union[str, datetime]] = None) -> Dict:
    """Return the established US trading-window status mapping."""
    tz_et = pytz.timezone("US/Eastern")
    now_et = datetime.now(tz_et)
    check_date = date or now_et
    if isinstance(check_date, str):
        date_text = check_date
        for fmt in ("%Y%m%d", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(date_text, fmt)
                check_date = tz_et.localize(parsed.replace(
                    hour=now_et.hour,
                    minute=now_et.minute,
                    second=now_et.second,
                ))
                break
            except ValueError:
                continue
    check_datetime = cast(datetime, check_date)
    if check_datetime.weekday() >= 5:
        return {"is_market_open": False, "message": "Market closed (Weekend)"}
    if not _has_market_session("NYSE", check_datetime):
        return {"is_market_open": False, "message": "Market closed (Holiday)"}
    current_time = now_et.time()
    start_time = dt_time(5, 0)
    end_time = dt_time(16, 0)
    if start_time <= current_time <= end_time:
        return {"is_market_open": True, "message": "Trading Allowed"}
    return {
        "is_market_open": False,
        "message": f"Trading not allowed (Current ET: {now_et.strftime('%H:%M')})",
    }


def get_fear_and_greed() -> float:
    """Fetch the external Fear & Greed index with its existing cache policy."""
    global _fg_cache
    if not FG_AVAILABLE:
        return 50.0
    try:
        now = time.time()
        if now - _fg_cache["last_update"] > 600:
            data = fear_and_greed.get()
            _fg_cache["value"] = float(data.value)
            _fg_cache["last_update"] = now
    except Exception as error:
        logging.warning("[MarketUtils] Failed to fetch F&G index: %s", error)
    return _fg_cache["value"]


def _has_market_session(name: str = "NYSE", date: Optional[datetime] = None) -> bool:
    if mcal is None:
        logging.warning(
            "[MarketUtils] pandas_market_calendars not found. "
            "Market session check disabled."
        )
        return True
    if date is None:
        date = datetime.utcnow()
    elif isinstance(date, str):
        for fmt in ("%Y%m%d", "%Y-%m-%d"):
            try:
                date = datetime.strptime(date, fmt)
                break
            except ValueError:
                continue
        if isinstance(date, str):
            return True
    try:
        calendar = mcal.get_calendar(name)
        schedule = calendar.schedule(start_date=date, end_date=date)
        return not schedule.empty
    except Exception as error:
        logging.error("[MarketUtils] Error checking %s market session: %s", name, error)
        return True
