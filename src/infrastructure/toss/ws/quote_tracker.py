"""Real-time Toss quote tracker for the web dashboard Quotes panel.

Enriches Toss ``trade:us`` / ``trade:kr`` frames with:
- Previous close & daily change/rate (from ``GET /api/v1/candles?interval=1d``)
- Intraday low~high range (seeded from daily candle and updated live on every trade)
- Real-time personal PnL% (from cached ``portfolio.json`` weighted average price)
- Initial price warm-up (from batch ``GET /api/v1/prices``) so the dashboard fills immediately
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Optional
from zoneinfo import ZoneInfo

from domain.portfolio.symbols import is_krx_symbol
from infrastructure import trading_configuration as trading_config
from infrastructure.config import ConfigFile, _get_config_path, load_json
from infrastructure.event_pipe import print_viewer
from infrastructure.text_format import get_fixed_width
from infrastructure.toss.auth import load_access_token
from infrastructure.toss.rest.market_data import get_candles, get_prices

_ET_ZONE = ZoneInfo("America/New_York")
_KST_ZONE = ZoneInfo("Asia/Seoul")
_PORTFOLIO_MTIME_CHECK_INTERVAL_SECONDS = 10.0


@dataclass
class _SymbolQuoteState:
    symbol: str
    currency: str
    price: Optional[float] = None
    volume: Optional[float] = None
    time_str: str = "--:--:--"
    prev_close: Optional[float] = None
    day_low: Optional[float] = None
    day_high: Optional[float] = None
    candle_market_date: Optional[date] = None
    formatted_message: Optional[str] = None


def _to_positive_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        parsed = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _to_non_negative_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        parsed = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _format_volume(volume: Optional[float]) -> str:
    if volume is None or volume <= 0:
        return ""
    try:
        dec = Decimal(str(volume))
        if dec == dec.to_integral_value():
            return format(int(dec), ",")
        return format(dec.normalize(), "f")
    except (InvalidOperation, ValueError):
        return f"{volume:,.0f}"


def _format_price_value(value: float, currency: str) -> str:
    if currency.upper() == "KRW":
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def _format_signed_diff(diff: float, currency: str) -> str:
    sign = "+" if diff > 0 else "-" if diff < 0 else ""
    abs_val = abs(diff)
    if currency.upper() == "KRW":
        return f"{sign}{abs_val:,.0f}"
    return f"{sign}{abs_val:,.2f}"


def _format_signed_percent(rate: float, *, decimals: int = 2) -> str:
    rounded = round(rate, decimals)
    if rounded == 0:
        return f"{0.0:.{decimals}f}%"
    sign = "+" if rounded > 0 else "-"
    return f"{sign}{abs(rounded):.{decimals}f}%"


def _format_timestamp_hms(raw_timestamp: Any) -> str:
    if isinstance(raw_timestamp, str) and raw_timestamp.strip():
        try:
            parsed = datetime.fromisoformat(raw_timestamp.strip().replace("Z", "+00:00"))
            return parsed.astimezone(_KST_ZONE).strftime("%H:%M:%S")
        except ValueError:
            pass
    return datetime.now(_KST_ZONE).strftime("%H:%M:%S")


def _parse_candle_date(candle: Mapping[str, Any]) -> Optional[date]:
    raw = candle.get("timestamp")
    if not isinstance(raw, str) or len(raw.strip()) < 10:
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def _market_now(is_kr: bool, now: Optional[datetime] = None) -> datetime:
    zone = _KST_ZONE if is_kr else _ET_ZONE
    if now is None:
        return datetime.now(zone)
    if now.tzinfo is None:
        return now.replace(tzinfo=_KST_ZONE).astimezone(zone)
    return now.astimezone(zone)


def _market_session_dt(is_kr: bool, now: Optional[datetime] = None) -> datetime:
    """Return market-local datetime aligned to the session rollover boundary.

    KR sessions roll over at 00:00 KST. US overnight/day-market sessions begin
    at 20:00 ET (10:00 KST in EST / 09:00 KST in EDT), so shifting US time by
    +4 hours aligns every US session rollover to midnight of the trading day.
    """
    market_dt = _market_now(is_kr, now)
    if is_kr:
        return market_dt
    return market_dt + timedelta(hours=4)


def extract_daily_baseline(
    candles: Sequence[Mapping[str, Any]],
    *,
    is_kr: bool,
    now: Optional[datetime] = None,
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Derive ``(prev_close, day_low, day_high)`` from newest-first daily candles.

    Handles regular, after-hours, pre-market, US overnight/day-market (20:00 ET
    session boundary), and weekend sessions cleanly without extra REST calls.
    """
    if not candles:
        return None, None, None

    latest = candles[0]
    latest_date = _parse_candle_date(latest)
    latest_close = _to_positive_float(latest.get("closePrice"))
    latest_low = _to_positive_float(latest.get("lowPrice"))
    latest_high = _to_positive_float(latest.get("highPrice"))
    prior_close = (
        _to_positive_float(candles[1].get("closePrice")) if len(candles) >= 2 else None
    )

    session_dt = _market_session_dt(is_kr, now)
    session_today = session_dt.date()

    if latest_date == session_today:
        return prior_close or latest_close, latest_low, latest_high

    if latest_date is not None and latest_date < session_today:
        # Weekday session before regular candle opens (US day-market / pre-market).
        if session_dt.weekday() < 5:
            return latest_close, None, None
        # Weekend when market is closed: show Friday's completed session change & range.
        return prior_close or latest_close, latest_low, latest_high

    return prior_close or latest_close, latest_low, latest_high


def compute_portfolio_avg_prices(portfolio_payload: Mapping[str, Any]) -> dict[str, float]:
    """Compute weighted average entry price per symbol from ``portfolio.json``."""
    holdings = portfolio_payload.get("holdings")
    if not isinstance(holdings, list):
        return {}

    totals: dict[str, tuple[float, float]] = {}
    for item in holdings:
        if not isinstance(item, Mapping):
            continue
        ticker = str(item.get("ticker", "")).strip().upper()
        if not ticker:
            continue
        qty = _to_positive_float(item.get("qty"))
        avg_price = _to_positive_float(item.get("avg_price"))
        if qty is None or avg_price is None:
            continue
        prev_invest, prev_qty = totals.get(ticker, (0.0, 0.0))
        totals[ticker] = (prev_invest + avg_price * qty, prev_qty + qty)

    return {
        ticker: invest / qty
        for ticker, (invest, qty) in totals.items()
        if qty > 0 and invest > 0
    }


class _PortfolioAvgPriceCache:
    """Lazily reloads weighted average entry prices when ``portfolio.json`` changes."""

    def __init__(
        self,
        *,
        portfolio_path_fn: Callable[[], str] = lambda: _get_config_path(ConfigFile.PORTFOLIO),
        portfolio_loader: Callable[[], Any] = lambda: load_json(ConfigFile.PORTFOLIO, default={}),
        check_interval: float = _PORTFOLIO_MTIME_CHECK_INTERVAL_SECONDS,
    ) -> None:
        self._portfolio_path_fn = portfolio_path_fn
        self._portfolio_loader = portfolio_loader
        self._check_interval = check_interval
        self._lock = threading.Lock()
        self._last_checked = 0.0
        self._last_mtime: Optional[float] = None
        self._avg_prices: dict[str, float] = {}

    def get_avg_price(self, symbol: str) -> Optional[float]:
        now = time.monotonic()
        with self._lock:
            needs_check = (now - self._last_checked) >= self._check_interval
        if needs_check:
            self._refresh_if_changed(now)
        with self._lock:
            return self._avg_prices.get(symbol.upper())

    def _refresh_if_changed(self, now: float) -> None:
        path = self._portfolio_path_fn()
        try:
            mtime = os.path.getmtime(path) if os.path.exists(path) else None
        except OSError:
            mtime = None

        with self._lock:
            self._last_checked = now
            if mtime is not None and mtime == self._last_mtime:
                return
            if mtime is None and self._last_mtime is None and not self._avg_prices:
                return

        payload = self._portfolio_loader()
        avg_prices = (
            compute_portfolio_avg_prices(payload) if isinstance(payload, Mapping) else {}
        )
        with self._lock:
            self._last_mtime = mtime
            self._avg_prices = avg_prices


class TossQuoteTracker:
    """Maintains enriched real-time quotes from Toss WS trades and REST baselines."""

    def __init__(
        self,
        *,
        stock_info_lookup: Callable[[str], Mapping[str, Any]] = trading_config.get_stock_info,
        emit_viewer: Callable[..., Any] = print_viewer,
        fetch_prices_fn: Callable[..., list[dict[str, object]]] = get_prices,
        fetch_candles_fn: Callable[..., dict[str, object]] = get_candles,
        token_provider: Callable[[], str] = load_access_token,
        avg_price_provider: Optional[Callable[[str], Optional[float]]] = None,
        now_fn: Callable[[], datetime] = lambda: datetime.now(_KST_ZONE),
    ) -> None:
        self._stock_info_lookup = stock_info_lookup
        self._emit_viewer = emit_viewer
        self._fetch_prices = fetch_prices_fn
        self._fetch_candles = fetch_candles_fn
        self._token_provider = token_provider
        self._avg_price_cache = _PortfolioAvgPriceCache() if avg_price_provider is None else None
        self._avg_price_provider = avg_price_provider or self._avg_price_cache.get_avg_price  # type: ignore[union-attr]
        self._now_fn = now_fn

        self._lock = threading.Lock()
        self._quotes: dict[str, _SymbolQuoteState] = {}
        self._refreshing_candles: set[str] = set()
        self._warm_up_lock = threading.Lock()
        self._warm_up_running = False

    def handle_trade_frame(self, frame: Mapping[str, Any]) -> bool:
        """Process a Toss ``trade:us`` or ``trade:kr`` WebSocket message frame."""
        if frame.get("type") != "message":
            return False

        topic = str(frame.get("topic", "")).strip()
        if not (topic.startswith("trade:us:") or topic.startswith("trade:kr:")):
            return False

        parts = topic.split(":", 2)
        if len(parts) != 3 or not parts[2]:
            return False
        market_tag = parts[1].lower()
        symbol = parts[2].strip().upper()

        data = frame.get("data")
        if not isinstance(data, Mapping):
            return False

        price = _to_positive_float(data.get("price"))
        if price is None:
            return False

        volume = _to_non_negative_float(data.get("volume"))
        currency = str(data.get("currency", "")).strip().upper() or (
            "KRW" if market_tag == "kr" or is_krx_symbol(symbol) else "USD"
        )
        time_str = _format_timestamp_hms(data.get("timestamp"))

        is_kr = currency == "KRW" or is_krx_symbol(symbol)
        market_today = _market_session_dt(is_kr, self._now_fn()).date()
        needs_candle_refresh = False

        with self._lock:
            state = self._quotes.get(symbol)
            if state is None:
                state = _SymbolQuoteState(symbol=symbol, currency=currency)
                self._quotes[symbol] = state

            if state.candle_market_date is not None and state.candle_market_date < market_today:
                # Reset intraday low/high on a new trading day and refresh daily baseline.
                state.day_low = price
                state.day_high = price
                needs_candle_refresh = symbol not in self._refreshing_candles
            else:
                state.day_low = price if state.day_low is None else min(state.day_low, price)
                state.day_high = price if state.day_high is None else max(state.day_high, price)

            state.currency = currency
            state.price = price
            state.volume = volume
            state.time_str = time_str
            msg = self._format_quote_message(state)
            state.formatted_message = msg

        self._emit_viewer("MKT", "INFO", msg, time_str=time_str)

        if needs_candle_refresh:
            self._schedule_symbol_candle_refresh(symbol)
        return True

    def schedule_warm_up(
        self,
        symbols: Sequence[str],
        *,
        access_token: Optional[str] = None,
    ) -> None:
        """Warm up prices and daily candle baselines asynchronously without blocking WS."""
        cleaned = [str(sym).strip().upper() for sym in symbols if str(sym).strip()]
        if not cleaned:
            return
        with self._warm_up_lock:
            if self._warm_up_running:
                return
            self._warm_up_running = True

        threading.Thread(
            target=self._run_warm_up,
            args=(cleaned, access_token),
            daemon=True,
            name="TossQuoteWarmUpThread",
        ).start()

    def _run_warm_up(
        self,
        symbols: list[str],
        access_token: Optional[str],
    ) -> None:
        try:
            self.warm_up(symbols, access_token=access_token)
        except Exception as exc:
            logging.warning("[TossWS] Quote warm-up failed: %s", exc)
        finally:
            with self._warm_up_lock:
                self._warm_up_running = False

    def warm_up(
        self,
        symbols: Sequence[str],
        *,
        access_token: Optional[str] = None,
    ) -> None:
        """Seed initial prices (batch REST) and daily prev_close/range baselines."""
        cleaned = list(dict.fromkeys(str(s).strip().upper() for s in symbols if str(s).strip()))
        if not cleaned:
            return

        token = access_token or self._token_provider()

        # 1. Batch current prices (1 REST call for up to 200 symbols)
        try:
            for start in range(0, len(cleaned), 200):
                batch = cleaned[start : start + 200]
                price_items = self._fetch_prices(batch, access_token=token)
                for item in price_items:
                    if not isinstance(item, Mapping):
                        continue
                    symbol = str(item.get("symbol", "")).strip().upper()
                    price = _to_positive_float(item.get("lastPrice"))
                    if not symbol or price is None:
                        continue
                    currency = str(item.get("currency", "")).strip().upper() or (
                        "KRW" if is_krx_symbol(symbol) else "USD"
                    )
                    time_str = _format_timestamp_hms(item.get("timestamp"))
                    with self._lock:
                        state = self._quotes.get(symbol)
                        if state is None:
                            state = _SymbolQuoteState(symbol=symbol, currency=currency)
                            self._quotes[symbol] = state
                        if state.price is None:
                            state.price = price
                            state.time_str = time_str
                        state.currency = currency
                        msg = self._format_quote_message(state)
                        state.formatted_message = msg
                    self._emit_viewer("MKT", "INFO", msg, time_str=time_str)
        except Exception as exc:
            logging.warning("[TossWS] Initial batch price warm-up failed: %s", exc)

        # 2. Per-symbol daily candles for prev_close and intraday low~high
        for symbol in cleaned:
            self._refresh_symbol_candle(symbol, access_token=token)

    def _schedule_symbol_candle_refresh(self, symbol: str) -> None:
        with self._lock:
            if symbol in self._refreshing_candles:
                return
            self._refreshing_candles.add(symbol)

        def worker() -> None:
            try:
                token = self._token_provider()
                self._refresh_symbol_candle(symbol, access_token=token)
            except Exception as exc:
                logging.warning("[TossWS] Candle refresh failed for %s: %s", symbol, exc)
            finally:
                with self._lock:
                    self._refreshing_candles.discard(symbol)

        threading.Thread(
            target=worker,
            daemon=True,
            name=f"TossCandleRefresh-{symbol}",
        ).start()

    def _refresh_symbol_candle(self, symbol: str, *, access_token: str) -> None:
        try:
            result = self._fetch_candles(
                symbol=symbol,
                interval="1d",
                count=2,
                access_token=access_token,
            )
        except Exception as exc:
            logging.warning("[TossWS] Daily candle fetch failed for %s: %s", symbol, exc)
            return

        candles_raw = result.get("candles") if isinstance(result, Mapping) else None
        if not isinstance(candles_raw, list) or not candles_raw:
            return
        candles = [c for c in candles_raw if isinstance(c, Mapping)]
        if not candles:
            return

        is_kr = is_krx_symbol(symbol)
        now = self._now_fn()
        prev_close, day_low, day_high = extract_daily_baseline(candles, is_kr=is_kr, now=now)
        market_today = _market_session_dt(is_kr, now).date()

        emit_payload: Optional[tuple[str, str]] = None
        with self._lock:
            state = self._quotes.get(symbol)
            if state is None:
                currency = str(candles[0].get("currency", "")).strip().upper() or (
                    "KRW" if is_kr else "USD"
                )
                state = _SymbolQuoteState(symbol=symbol, currency=currency)
                self._quotes[symbol] = state

            if prev_close is not None:
                state.prev_close = prev_close
            if day_low is not None:
                state.day_low = (
                    day_low if state.day_low is None else min(state.day_low, day_low)
                )
            if day_high is not None:
                state.day_high = (
                    day_high if state.day_high is None else max(state.day_high, day_high)
                )
            if state.price is not None:
                state.day_low = (
                    state.price if state.day_low is None else min(state.day_low, state.price)
                )
                state.day_high = (
                    state.price if state.day_high is None else max(state.day_high, state.price)
                )
            state.candle_market_date = market_today

            if state.price is not None:
                msg = self._format_quote_message(state)
                state.formatted_message = msg
                emit_payload = (msg, state.time_str)

        if emit_payload is not None:
            self._emit_viewer("MKT", "INFO", emit_payload[0], time_str=emit_payload[1])

    def _format_quote_message(self, state: _SymbolQuoteState) -> str:
        """Format 6-column Simple Account quote line:
        ``Name|Ticker|Last(Vol)|Diff(Rate%)|Low~High|MyPnL%``
        """
        cfg = self._stock_info_lookup(state.symbol) or {}
        name = str(cfg.get("name", "")).strip() or state.symbol
        fixed_name = get_fixed_width(name, 20)

        if state.price is not None and state.price > 0:
            price_str = _format_price_value(state.price, state.currency)
            vol_str = _format_volume(state.volume)
            last_col = f"{price_str}({vol_str})" if vol_str else price_str
        else:
            last_col = "---"

        if state.price is not None and state.prev_close is not None and state.prev_close > 0:
            diff = state.price - state.prev_close
            rate = (diff / state.prev_close) * 100.0
            diff_col = f"{_format_signed_diff(diff, state.currency)}({_format_signed_percent(rate)})"
        else:
            diff_col = "---"

        if state.day_low is not None and state.day_high is not None:
            low_s = _format_price_value(state.day_low, state.currency)
            high_s = _format_price_value(state.day_high, state.currency)
            range_col = f"{low_s}~{high_s}"
        else:
            range_col = "---"

        avg_price = self._avg_price_provider(state.symbol)
        if state.price is not None and avg_price is not None and avg_price > 0:
            pnl_rate = ((state.price - avg_price) / avg_price) * 100.0
            pnl_col = _format_signed_percent(pnl_rate, decimals=2)
        else:
            pnl_col = "-"

        return (
            f"{fixed_name}|{state.symbol:<6}|"
            f"{last_col}|{diff_col}|{range_col}|{pnl_col}"
        )

    def get_snapshots(self) -> list[dict[str, str]]:
        """Return latest formatted quote snapshots for newly connected web clients."""
        with self._lock:
            return [
                {
                    "ticker": state.symbol,
                    "data": state.formatted_message,
                    "time": state.time_str,
                }
                for state in self._quotes.values()
                if state.formatted_message
            ]
