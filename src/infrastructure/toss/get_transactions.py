"""토스증권 거래내역 조회 API 래퍼.

GET /api/v1/transactions로 계좌의 매매·입출금·환전·배당·이자·수수료·증권입출고
내역을 커서 기반으로 조회한다. 계좌 헤더가 필요하며 Rate Limits Group은
TRANSACTION이다.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Callable
from urllib import parse, request

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infrastructure.toss.account_cache import get_default_account_seq
from infrastructure.toss.auth import DEFAULT_BASE_URL, DEFAULT_TIMEOUT, load_access_token
from infrastructure.toss.client import request_json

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
    """Return paginated account transactions for KR and US markets."""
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
    api_request = request.Request(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "X-Tossinvest-Account": str(account_seq),
        },
        method="GET",
    )

    payload = request_json(
        api_request,
        group="TRANSACTION",
        action_name="transactions",
        timeout=timeout,
        urlopen=urlopen,
    )

    result = payload.get("result")
    if not isinstance(result, dict):
        raise RuntimeError("Toss transactions response does not contain result object.")
    return result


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


def main() -> None:
    parser = argparse.ArgumentParser(description="Get Toss Invest account transactions.")
    parser.add_argument("--account-seq", type=int, help="Toss accountSeq from get_accounts.py")
    parser.add_argument(
        "--types",
        help="Comma-separated transaction types, e.g. BUY,SELL,DIVIDEND",
    )
    parser.add_argument("--from", dest="date_from", help="Settlement start date inclusive (YYYY-MM-DD)")
    parser.add_argument("--to", dest="date_to", help="Settlement end date inclusive (YYYY-MM-DD)")
    parser.add_argument("--cursor", help="Pagination cursor from nextCursor")
    parser.add_argument("--limit", type=int, help="Page size, 1-100")
    args = parser.parse_args()

    access_token = load_access_token()
    account_seq = args.account_seq or get_default_account_seq(access_token)
    types = [item.strip() for item in args.types.split(",")] if args.types else None
    result = get_transactions(
        account_seq=account_seq,
        access_token=access_token,
        transaction_types=types,
        date_from=args.date_from,
        date_to=args.date_to,
        cursor=args.cursor,
        limit=args.limit,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
