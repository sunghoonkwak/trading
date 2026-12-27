# -*- coding: utf-8 -*-
"""Application-owned facade for Toss portfolio retrieval."""

from typing import Any, Dict, Optional, Tuple

from domain.portfolio.scope import TOSS_ACCOUNT_NAME, empty_portfolio_source
from infrastructure.toss.client import parse_toss_float

TOSS_ACCOUNT_KEY = TOSS_ACCOUNT_NAME

_empty_source = empty_portfolio_source
_to_float = parse_toss_float


def _toss_market(country: str, currency: str) -> str:
    if country in {"KR", "US"}:
        return country
    return "KR" if currency == "KRW" else "US"


def fetch_toss_portfolio(
    account_seq: Optional[int] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Fetch Toss holdings and buying power in the standard source format."""
    from infrastructure.toss.account_cache import get_default_account_seq
    from infrastructure.toss.auth import load_access_token
    from infrastructure.toss.rest.account import get_holdings
    from infrastructure.toss.rest.orders import get_buying_power

    access_token = load_access_token()
    if account_seq is None:
        account_seq = get_default_account_seq(access_token)
    holdings_result = get_holdings(
        account_seq=account_seq,
        access_token=access_token,
    )

    toss_data = _empty_source()
    toss_data["accounts"][TOSS_ACCOUNT_KEY] = {
        "name": TOSS_ACCOUNT_NAME,
    }

    for item in holdings_result.get("items", []):
        ticker = str(item.get("symbol", "")).strip()
        if not ticker:
            continue

        qty = _to_float(item.get("quantity"), "quantity")
        if qty <= 0:
            continue

        name = str(item.get("name") or ticker)
        currency = str(item.get("currency") or "USD").upper()
        market_country = str(item.get("marketCountry") or "")
        market = _toss_market(market_country, currency)
        avg_price = _to_float(item.get("averagePurchasePrice"), "averagePurchasePrice")
        cur_price = _to_float(item.get("lastPrice"), "lastPrice")

        toss_data["asset_info"][ticker] = {
            "name": name,
            "market": market,
            "asset_type": "Stock",
            "currency": currency,
        }
        toss_data["holdings"].append(
            {
                "account_key": TOSS_ACCOUNT_KEY,
                "ticker": ticker,
                "name": name,
                "qty": qty,
                "avg_price": avg_price,
                "cur_price": cur_price,
            }
        )

    for currency in ["KRW", "USD"]:
        buying_power = get_buying_power(
            account_seq=account_seq,
            currency=currency,
            access_token=access_token,
        )
        amount = _to_float(buying_power.get("cashBuyingPower"), "cashBuyingPower")
        if amount <= 0:
            continue

        toss_data["cash_holdings"].append(
            {
                "account_name": TOSS_ACCOUNT_NAME,
                "account_key": TOSS_ACCOUNT_KEY,
                "amount": amount,
                "currency": currency,
            }
        )

    return toss_data, None
