"""Toss Invest per-stock Korean trading-trend query helpers."""

from __future__ import annotations

import re
from typing import Callable
from urllib import parse, request

from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT
from infrastructure.toss.get_orderbook import _get_payload

_KR_SYMBOL_PATTERN = re.compile(r"(?=.*[0-9])[A-Za-z0-9]{6}")


def get_stock_investor_trading(
    *,
    symbol: str,
    access_token: str,
    count: int | None = None,
    until: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return daily investor trading volumes for a Korean stock."""
    return _get_stock_trading_trend(
        symbol=symbol,
        endpoint="investor-trading",
        name="stock investor trading",
        access_token=access_token,
        count=count,
        until=until,
        base_url=base_url,
        timeout=timeout,
        urlopen=urlopen,
    )


def get_stock_program_trades(
    *,
    symbol: str,
    access_token: str,
    count: int | None = None,
    until: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return daily program-trading volumes for a Korean stock."""
    return _get_stock_trading_trend(
        symbol=symbol,
        endpoint="program-trades",
        name="stock program trades",
        access_token=access_token,
        count=count,
        until=until,
        base_url=base_url,
        timeout=timeout,
        urlopen=urlopen,
    )


def get_stock_short_selling(
    *,
    symbol: str,
    access_token: str,
    count: int | None = None,
    until: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return daily short-selling data for a Korean stock."""
    return _get_stock_trading_trend(
        symbol=symbol,
        endpoint="short-selling",
        name="stock short selling",
        access_token=access_token,
        count=count,
        until=until,
        base_url=base_url,
        timeout=timeout,
        urlopen=urlopen,
    )


def get_stock_credit_trades(
    *,
    symbol: str,
    access_token: str,
    count: int | None = None,
    until: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return daily credit-trade data for a Korean stock."""
    return _get_stock_trading_trend(
        symbol=symbol,
        endpoint="credit-trades",
        name="stock credit trades",
        access_token=access_token,
        count=count,
        until=until,
        base_url=base_url,
        timeout=timeout,
        urlopen=urlopen,
    )


def get_stock_securities_lending(
    *,
    symbol: str,
    access_token: str,
    count: int | None = None,
    until: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return daily securities-lending data for a Korean stock."""
    return _get_stock_trading_trend(
        symbol=symbol,
        endpoint="securities-lending",
        name="stock securities lending",
        access_token=access_token,
        count=count,
        until=until,
        base_url=base_url,
        timeout=timeout,
        urlopen=urlopen,
    )


def _get_stock_trading_trend(
    *,
    symbol: str,
    endpoint: str,
    name: str,
    access_token: str,
    count: int | None,
    until: str | None,
    base_url: str,
    timeout: float,
    urlopen: Callable[..., object],
) -> dict[str, object]:
    symbol = symbol.strip()
    if not _KR_SYMBOL_PATTERN.fullmatch(symbol):
        raise ValueError("symbol must be a six-character KRX stock code.")
    if count is not None:
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 100:
            raise ValueError("count must be an integer between 1 and 100.")

    params: dict[str, object] = {}
    if count is not None:
        params["count"] = count
    if until is not None:
        params["until"] = until
    query = f"?{parse.urlencode(params)}" if params else ""
    encoded_symbol = parse.quote(symbol, safe="")
    url = f"{base_url.rstrip('/')}/api/v1/stocks/{encoded_symbol}/{endpoint}{query}"
    return _get_payload(
        url=url,
        access_token=access_token,
        timeout=timeout,
        urlopen=urlopen,
        result_type=dict,
        name=name,
        group="STOCK_TRADING_TREND",
    )
