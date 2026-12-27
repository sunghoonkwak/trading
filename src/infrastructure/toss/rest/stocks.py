"""Toss Invest stock universe, trading trends, rankings, and sector REST API helpers."""

from __future__ import annotations

import re
from typing import Callable, cast
from urllib import parse, request

from domain.portfolio.symbols import is_krx_symbol
from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT
from infrastructure.toss.client import get_result

_MARKETS = {"KOSPI", "KOSDAQ", "NYSE", "NASDAQ", "AMEX", "KR_ETC", "US_ETC"}
_STATUSES = {"SCHEDULED", "ACTIVE", "DELISTED"}
_SECURITY_TYPES = {
    "STOCK",
    "FOREIGN_STOCK",
    "DEPOSITARY_RECEIPT",
    "INFRASTRUCTURE_FUND",
    "REIT",
    "ETF",
    "FOREIGN_ETF",
    "ETN",
    "STOCK_WARRANTS",
}
_SYMBOL_PATTERN = re.compile(r"[A-Za-z0-9.\-]+")

_RANKING_TYPES = {
    "MARKET_TRADING_AMOUNT",
    "MARKET_TRADING_VOLUME",
    "TOP_GAINERS",
    "TOP_LOSERS",
    "TOSS_SECURITIES_TRADING_AMOUNT",
    "TOSS_SECURITIES_TRADING_VOLUME",
}
_RANKING_DURATIONS = {"realtime", "1d", "1w", "1mo", "3mo", "6mo", "1y"}

_SECTOR_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,40}")
_MARKET_COUNTRIES = {"KR", "US"}
_SECTOR_RANKING_TYPES = {"TOP_GAINERS", "MARKET_TRADING_AMOUNT"}
_SECTOR_DURATIONS = {"1d", "1w", "1mo", "3mo", "6mo", "1y"}


def list_stocks(
    *,
    market: str,
    access_token: str,
    status: str | None = None,
    security_type: str | None = None,
    common_share: bool | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> list[dict[str, object]]:
    """Return the tradeable stock universe for one market (`GET /api/v1/stocks/all`)."""
    market = market.strip().upper()
    if market not in _MARKETS:
        raise ValueError(f"market must be one of: {', '.join(sorted(_MARKETS))}.")

    params: dict[str, object] = {"market": market}
    if status is not None:
        status = status.strip().upper()
        if status not in _STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(_STATUSES))}.")
        params["status"] = status
    if security_type is not None:
        security_type = security_type.strip().upper()
        if security_type not in _SECURITY_TYPES:
            raise ValueError("Unsupported security_type.")
        params["securityType"] = security_type
    if common_share is not None:
        if not isinstance(common_share, bool):
            raise ValueError("common_share must be a boolean.")
        params["commonShare"] = str(common_share).lower()

    url = f"{base_url.rstrip('/')}/api/v1/stocks/all?{parse.urlencode(params)}"
    return cast(
        list[dict[str, object]],
        get_result(
            url=url,
            access_token=access_token,
            group="STOCK_ALL",
            action_name="stock universe",
            result_type=list,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_stock_warnings(
    *,
    symbol: str,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> list[dict[str, object]]:
    """Return active buy warnings and VI triggers (`GET /api/v1/stocks/{symbol}/warnings`)."""
    cleaned = symbol.strip()
    if not _SYMBOL_PATTERN.fullmatch(cleaned):
        raise ValueError("symbol must contain only letters, digits, '.', or '-'.")

    encoded_symbol = parse.quote(cleaned, safe="")
    url = f"{base_url.rstrip('/')}/api/v1/stocks/{encoded_symbol}/warnings"
    return cast(
        list[dict[str, object]],
        get_result(
            url=url,
            access_token=access_token,
            group="STOCK",
            action_name="stock warnings",
            result_type=list,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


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


def get_rankings(
    *,
    ranking_type: str,
    market_country: str,
    duration: str,
    access_token: str,
    exclude_investment_caution: bool | None = None,
    count: int | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return KR/US stock rankings (`GET /api/v1/rankings`)."""
    ranking_type = ranking_type.upper()
    market_country = market_country.upper()
    if ranking_type not in _RANKING_TYPES:
        raise ValueError("Unsupported ranking_type.")
    if market_country not in _MARKET_COUNTRIES:
        raise ValueError("market_country must be KR or US.")
    if duration not in _RANKING_DURATIONS:
        raise ValueError("Unsupported ranking duration.")
    if duration == "realtime" and ranking_type in {"TOP_GAINERS", "TOP_LOSERS"}:
        raise ValueError("TOP_GAINERS and TOP_LOSERS do not support realtime.")
    if count is not None and not 1 <= count <= 100:
        raise ValueError("count must be between 1 and 100.")

    params: dict[str, object] = {
        "type": ranking_type,
        "marketCountry": market_country,
        "duration": duration,
    }
    if exclude_investment_caution is not None:
        params["excludeInvestmentCaution"] = str(exclude_investment_caution).lower()
    if count is not None:
        params["count"] = count
    url = f"{base_url.rstrip('/')}/api/v1/rankings?{parse.urlencode(params)}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="RANKING",
            action_name="rankings",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_investor_trading_rankings(
    *,
    access_token: str,
    count: int | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return KR foreign, institutional, and individual net buy/sell rankings."""
    params: dict[str, object] = {}
    if count is not None:
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 100:
            raise ValueError("count must be an integer between 1 and 100.")
        params["count"] = count

    query = f"?{parse.urlencode(params)}" if params else ""
    url = f"{base_url.rstrip('/')}/api/v1/rankings/investor-trading{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="RANKING",
            action_name="investor trading rankings",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_sectors(
    *,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return the full Toss Invest sector hierarchy (`GET /api/v1/sectors`)."""
    url = f"{base_url.rstrip('/')}/api/v1/sectors"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="SECTOR",
            action_name="sectors",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_sector_detail(
    *,
    sector_id: str,
    market_country: str,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return sector metadata and market-scoped period change rates."""
    normalized_id = _validate_sector_id(sector_id)
    normalized_market = _validate_market_country(market_country)
    query = parse.urlencode({"marketCountry": normalized_market})
    url = f"{base_url.rstrip('/')}/api/v1/sectors/{normalized_id}?{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="SECTOR",
            action_name="sector detail",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_sector_stocks(
    *,
    sector_id: str,
    market_country: str,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return common stocks belonging to a sector (including child sectors)."""
    normalized_id = _validate_sector_id(sector_id)
    normalized_market = _validate_market_country(market_country)
    query = parse.urlencode({"marketCountry": normalized_market})
    url = f"{base_url.rstrip('/')}/api/v1/sectors/{normalized_id}/stocks?{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="SECTOR",
            action_name="sector stocks",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_sector_etfs(
    *,
    sector_id: str,
    market_country: str,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return ETFs classified under a sector (excluding child sectors)."""
    normalized_id = _validate_sector_id(sector_id)
    normalized_market = _validate_market_country(market_country)
    query = parse.urlencode({"marketCountry": normalized_market})
    url = f"{base_url.rstrip('/')}/api/v1/sectors/{normalized_id}/etfs?{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="SECTOR",
            action_name="sector etfs",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_sector_rankings(
    *,
    ranking_type: str,
    market_country: str,
    duration: str,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return top sector rankings by change rate or trading amount."""
    normalized_type = ranking_type.strip().upper()
    if normalized_type not in _SECTOR_RANKING_TYPES:
        raise ValueError("Unsupported sector ranking_type.")
    normalized_market = _validate_market_country(market_country)
    normalized_duration = duration.strip()
    if normalized_duration not in _SECTOR_DURATIONS:
        raise ValueError("Unsupported sector ranking duration.")

    query = parse.urlencode(
        {
            "type": normalized_type,
            "marketCountry": normalized_market,
            "duration": normalized_duration,
        }
    )
    url = f"{base_url.rstrip('/')}/api/v1/sectors/rankings?{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="SECTOR_RANKING",
            action_name="sector rankings",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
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
    if not is_krx_symbol(symbol):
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
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            group="STOCK_TRADING_TREND",
            action_name=name,
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def _validate_sector_id(sector_id: str) -> str:
    cleaned = sector_id.strip()
    if not _SECTOR_ID_PATTERN.fullmatch(cleaned):
        raise ValueError("sector_id must match ^[A-Za-z0-9_-]{1,40}$.")
    return cleaned


def _validate_market_country(market_country: str) -> str:
    cleaned = market_country.strip().upper()
    if cleaned not in _MARKET_COUNTRIES:
        raise ValueError("market_country must be KR or US.")
    return cleaned
