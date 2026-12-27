"""Toss Invest market-data REST API helpers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Callable, cast
from urllib import parse, request

from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT
from infrastructure.toss.client import get_result


def get_prices(
    symbols: Sequence[str],
    *,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> list[dict[str, object]]:
    """Return latest prices for up to 200 symbols (`GET /api/v1/prices`)."""
    cleaned_symbols = [symbol.strip() for symbol in symbols if symbol.strip()]
    if not cleaned_symbols:
        raise ValueError("At least one symbol is required.")
    if len(cleaned_symbols) > 200:
        raise ValueError("Toss prices API supports up to 200 symbols per request.")

    query = parse.urlencode({"symbols": ",".join(cleaned_symbols)})
    url = f"{base_url.rstrip('/')}/api/v1/prices?{query}"
    return cast(
        list[dict[str, object]],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_DATA",
            action_name="prices",
            result_type=list,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_orderbook(
    *,
    symbol: str,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return bid/ask orderbook quotes for one symbol (`GET /api/v1/orderbook`)."""
    query = parse.urlencode({"symbol": symbol.strip()})
    url = f"{base_url.rstrip('/')}/api/v1/orderbook?{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_DATA",
            action_name="orderbook",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_trades(
    *,
    symbol: str,
    access_token: str,
    count: int | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> list[dict[str, object]]:
    """Return up to 50 recent trades for one symbol (`GET /api/v1/trades`)."""
    params: dict[str, object] = {"symbol": symbol.strip()}
    if count is not None:
        if count < 1 or count > 50:
            raise ValueError("count must be between 1 and 50.")
        params["count"] = count

    url = f"{base_url.rstrip('/')}/api/v1/trades?{parse.urlencode(params)}"
    return cast(
        list[dict[str, object]],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_DATA",
            action_name="trades",
            result_type=list,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_price_limit(
    *,
    symbol: str,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return daily upper and lower price limits (`GET /api/v1/price-limits`)."""
    query = parse.urlencode({"symbol": symbol.strip()})
    url = f"{base_url.rstrip('/')}/api/v1/price-limits?{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_DATA",
            action_name="price-limits",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_candles(
    *,
    symbol: str,
    interval: str,
    access_token: str,
    count: int | None = None,
    before: str | None = None,
    adjusted: bool | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return up to 200 newest-first OHLCV candles (`GET /api/v1/candles`)."""
    if interval not in {"1m", "1d"}:
        raise ValueError("interval must be 1m or 1d.")

    params: dict[str, object] = {"symbol": symbol.strip(), "interval": interval}
    if count is not None:
        if count < 1 or count > 200:
            raise ValueError("count must be between 1 and 200.")
        params["count"] = count
    if before:
        params["before"] = before
    if adjusted is not None:
        params["adjusted"] = "true" if adjusted else "false"

    url = f"{base_url.rstrip('/')}/api/v1/candles?{parse.urlencode(params)}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="MARKET_DATA_CHART",
            action_name="candles",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )
