# -*- coding: utf-8 -*-
"""Shared portfolio scope, account name, and empty-source constants."""

from typing import Any

PORTFOLIO_SCOPE_ALL = "all"
PORTFOLIO_SCOPE_KIS = "kis"
PORTFOLIO_SCOPE_TOSS = "toss"

KIS_ACCOUNT_NAME = "한국투자증권"
TOSS_ACCOUNT_NAME = "토스"

BROKER_ACCOUNT_NAMES = {
    PORTFOLIO_SCOPE_KIS: KIS_ACCOUNT_NAME,
    PORTFOLIO_SCOPE_TOSS: TOSS_ACCOUNT_NAME,
}

PORTFOLIO_SCOPES = {
    PORTFOLIO_SCOPE_ALL,
    PORTFOLIO_SCOPE_KIS,
    PORTFOLIO_SCOPE_TOSS,
}


def empty_portfolio_source() -> dict[str, Any]:
    """Return a fresh empty portfolio source structure."""
    return {
        "accounts": {},
        "holdings": [],
        "asset_info": {},
        "cash_holdings": [],
    }


def normalize_portfolio_scope(scope: str) -> str:
    """Return a validated portfolio scope string."""
    normalized = str(scope or PORTFOLIO_SCOPE_ALL).strip().lower()
    if normalized not in PORTFOLIO_SCOPES:
        raise ValueError(
            "portfolio scope must be one of: "
            f"{', '.join(sorted(PORTFOLIO_SCOPES))}"
        )
    return normalized
