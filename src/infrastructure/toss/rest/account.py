"""Toss Invest account, holdings, and transaction REST API helpers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Callable, cast
from urllib import parse, request

from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT
from infrastructure.toss.client import get_result

_TRANSACTION_TYPES = {
    "BUY",
    "SELL",
    "SECURITIES_TRANSFER_IN",
    "SECURITIES_TRANSFER_OUT",
    "DEPOSIT",
    "WITHDRAWAL",
    "EXCHANGE_IN",
    "EXCHANGE_OUT",
    "DIVIDEND",
    "INTEREST",
    "FEE",
}


def get_accounts(
    *,
    access_token: str,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> list[dict[str, object]]:
    """Return active brokerage accounts (`GET /api/v1/accounts`)."""
    url = f"{base_url.rstrip('/')}/api/v1/accounts"
    return cast(
        list[dict[str, object]],
        get_result(
            url=url,
            access_token=access_token,
            group="ACCOUNT",
            action_name="accounts",
            result_type=list,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_holdings(
    *,
    account_seq: int,
    access_token: str,
    symbol: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return account KR/US stock holdings and valuation summary (`GET /api/v1/holdings`)."""
    query = f"?{parse.urlencode({'symbol': symbol})}" if symbol else ""
    url = f"{base_url.rstrip('/')}/api/v1/holdings{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            account_seq=account_seq,
            group="ASSET",
            action_name="holdings",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def get_transactions(
    *,
    account_seq: int,
    access_token: str,
    transaction_types: Sequence[str] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    urlopen: Callable[..., object] = request.urlopen,
) -> dict[str, object]:
    """Return paginated KR/US account transactions (`GET /api/v1/transactions`)."""
    params: dict[str, object] = {}

    if transaction_types is not None:
        if isinstance(transaction_types, str):
            raise ValueError("transaction_types must be a sequence of transaction type names.")
        normalized_types: list[str] = []
        for raw_type in transaction_types:
            cleaned = str(raw_type).strip().upper()
            if not cleaned or cleaned not in _TRANSACTION_TYPES:
                raise ValueError(f"Unsupported transaction type: {raw_type!r}.")
            normalized_types.append(cleaned)
        if normalized_types:
            params["transactionTypes"] = ",".join(normalized_types)

    parsed_from = _parse_iso_date(date_from, "date_from")
    parsed_to = _parse_iso_date(date_to, "date_to")
    if parsed_from is not None and parsed_to is not None and parsed_from > parsed_to:
        raise ValueError("date_from must not be later than date_to.")
    if parsed_from is not None:
        params["from"] = parsed_from.isoformat()
    if parsed_to is not None:
        params["to"] = parsed_to.isoformat()

    if cursor:
        params["cursor"] = cursor
    if limit is not None:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100.")
        params["limit"] = limit

    query = f"?{parse.urlencode(params)}" if params else ""
    url = f"{base_url.rstrip('/')}/api/v1/transactions{query}"
    return cast(
        dict[str, object],
        get_result(
            url=url,
            access_token=access_token,
            account_seq=account_seq,
            group="TRANSACTION",
            action_name="transactions",
            result_type=dict,
            timeout=timeout,
            urlopen=urlopen,
        ),
    )


def _parse_iso_date(value: str | None, field_name: str) -> date | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO date (YYYY-MM-DD).") from exc
