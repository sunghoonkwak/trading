"""Toss Invest sector classification and ranking query helpers."""

from __future__ import annotations

import re
from typing import Callable, cast
from urllib import parse, request

from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT
from infrastructure.toss.get_orderbook import _get_payload

_SECTOR_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,40}")
_MARKET_COUNTRIES = {"KR", "US"}
_SECTOR_RANKING_TYPES = {"TOP_GAINERS", "MARKET_TRADING_AMOUNT"}
_SECTOR_DURATIONS = {"1d", "1w", "1mo", "3mo", "6mo", "1y"}


def get_sectors(
    *,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return the full Toss Invest sector hierarchy."""
    url = f"{base_url.rstrip('/')}/api/v1/sectors"
    return cast(
        dict[str, object],
        _get_payload(
            url=url,
            access_token=access_token,
            timeout=timeout,
            urlopen=urlopen,
            result_type=dict,
            name="sectors",
            group="SECTOR",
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
        _get_payload(
            url=url,
            access_token=access_token,
            timeout=timeout,
            urlopen=urlopen,
            result_type=dict,
            name="sector detail",
            group="SECTOR",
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
        _get_payload(
            url=url,
            access_token=access_token,
            timeout=timeout,
            urlopen=urlopen,
            result_type=dict,
            name="sector stocks",
            group="SECTOR",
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
        _get_payload(
            url=url,
            access_token=access_token,
            timeout=timeout,
            urlopen=urlopen,
            result_type=dict,
            name="sector etfs",
            group="SECTOR",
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
        _get_payload(
            url=url,
            access_token=access_token,
            timeout=timeout,
            urlopen=urlopen,
            result_type=dict,
            name="sector rankings",
            group="SECTOR_RANKING",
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
