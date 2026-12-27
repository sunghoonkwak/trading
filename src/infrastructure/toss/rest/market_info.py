"""Toss Invest market-info and market-indicator REST API helpers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Callable, cast
from urllib import parse, request

from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT
from infrastructure.toss.client import get_result

_INDICATORS = {
    "KOSPI",
    "KOSDAQ",
    "KR_BOND_2Y",
    "KR_BOND_3Y",
    "KR_BOND_5Y",
    "KR_BOND_10Y",
    "KR_BOND_20Y",
    "KR_BOND_30Y",
}


def get_exchange_rate(
    *,
    base_currency: str,
    quote_currency: str,
    access_token: str,
    date_time: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return reference KRW/USD exchange rate (`GET /api/v1/exchange-rate`)."""
    params = {
        "baseCurrency": base_currency.upper(),
        "quoteCurrency": quote_currency.upper(),
    }
    if date_time:
        params["dateTime"] = date_time

    url = f"{base_url.rstrip('/')}/api/v1/exchange-rate?{parse.urlencode(params)}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_INFO",
            action_name="exchange-rate",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_kr_market_calendar(
    *,
    access_token: str,
    date: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return KR (KRX+NXT integrated) 3-business-day calendar (`GET /api/v1/market-calendar/KR`)."""
    query = f"?{parse.urlencode({'date': date})}" if date else ""
    url = f"{base_url.rstrip('/')}/api/v1/market-calendar/KR{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_INFO",
            action_name="KR market-calendar",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_us_market_calendar(
    *,
    access_token: str,
    date: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return US 3-business-day session calendar (`GET /api/v1/market-calendar/US`)."""
    query = f"?{parse.urlencode({'date': date})}" if date else ""
    url = f"{base_url.rstrip('/')}/api/v1/market-calendar/US{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_INFO",
            action_name="US market-calendar",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_market_indicator_prices(
    symbols: Sequence[str],
    *,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> list[dict[str, object]]:
    """Return prices for supported KR indices and government-bond yields."""
    cleaned = [symbol.strip().upper() for symbol in symbols if symbol.strip()]
    if not cleaned or any(symbol not in _INDICATORS for symbol in cleaned):
        raise ValueError("At least one supported market indicator symbol is required.")
    if len(cleaned) > 200:
        raise ValueError("Toss market indicators API supports up to 200 symbols.")
    url = (
        f"{base_url.rstrip('/')}/api/v1/market-indicators/prices?"
        f"{parse.urlencode({'symbols': ','.join(cleaned)})}"
    )
    return cast(
        list[dict[str, object]],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_INDICATOR",
            action_name="market indicator prices",
            result_type=list,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_market_indicator_candles(
    *,
    symbol: str,
    interval: str,
    access_token: str,
    count: int | None = None,
    before: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return newest-first candles for a supported market indicator."""
    symbol = symbol.strip().upper()
    if symbol not in _INDICATORS:
        raise ValueError("Unsupported market indicator symbol.")
    if interval not in {"1m", "1d"}:
        raise ValueError("interval must be 1m or 1d.")
    if symbol.startswith("KR_BOND_") and interval != "1d":
        raise ValueError("Korean bond indicators support only 1d candles.")
    if count is not None and not 1 <= count <= 200:
        raise ValueError("count must be between 1 and 200.")
    params: dict[str, object] = {"interval": interval}
    if count is not None:
        params["count"] = count
    if before:
        params["before"] = before
    encoded_symbol = parse.quote(symbol, safe="")
    url = (
        f"{base_url.rstrip('/')}/api/v1/market-indicators/{encoded_symbol}/candles?"
        f"{parse.urlencode(params)}"
    )
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_INDICATOR_CHART",
            action_name="market indicator candles",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_market_indicator_investor_trading(
    *,
    symbol: str,
    interval: str,
    access_token: str,
    count: int | None = None,
    until: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return KOSPI or KOSDAQ investor-trading turnover history."""
    symbol = symbol.strip().upper()
    if symbol not in {"KOSPI", "KOSDAQ"}:
        raise ValueError("Investor trading supports KOSPI or KOSDAQ.")
    if interval not in {"1d", "1w", "1mo", "1y"}:
        raise ValueError("Unsupported investor trading interval.")
    if count is not None and not 1 <= count <= 100:
        raise ValueError("count must be between 1 and 100.")
    params: dict[str, object] = {"interval": interval}
    if count is not None:
        params["count"] = count
    if until:
        params["until"] = until
    encoded_symbol = parse.quote(symbol, safe="")
    url = (
        f"{base_url.rstrip('/')}/api/v1/market-indicators/{encoded_symbol}/investor-trading?"
        f"{parse.urlencode(params)}"
    )
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_INDICATOR",
            action_name="market indicator investor trading",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )
