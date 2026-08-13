"""Toss Invest market stock-universe query helper."""

from __future__ import annotations

from typing import Callable
from urllib import parse, request

from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT
from infrastructure.toss.get_orderbook import _get_payload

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
    """Return the tradeable stock universe for one market."""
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
    return _get_payload(
        url=url,
        access_token=access_token,
        timeout=timeout,
        urlopen=urlopen,
        result_type=list,
        name="stock universe",
        group="STOCK_ALL",
    )
