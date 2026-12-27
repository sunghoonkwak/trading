"""Pure symbol and market-classification helpers for KR/US assets."""

from __future__ import annotations

import re

_KRX_SYMBOL_PATTERN = re.compile(r"(?=.*[0-9])[A-Za-z0-9]{6}")
_KR_MARKETS = frozenset({"KR", "KRX", "KOSPI", "KOSDAQ", "NXT", "KR_ETC"})
_US_MARKETS = frozenset({"US", "NAS", "NASD", "NASDAQ", "NYS", "NYSE", "AMS", "AMEX", "US_ETC"})


def is_krx_symbol(symbol: object) -> bool:
    """Return True for 6-character numeric or alphanumeric KRX stock codes."""
    if symbol is None:
        return False
    text = str(symbol).strip()
    return bool(_KRX_SYMBOL_PATTERN.fullmatch(text))


def is_kr_asset(
    *,
    ticker: object = None,
    currency: object = None,
    market: object = None,
) -> bool:
    """Identify KRW/KRX assets using metadata first, falling back to symbol shape."""
    if currency is not None:
        normalized_currency = str(currency).strip().upper()
        if normalized_currency in {"KRW", "₩"}:
            return True
        if normalized_currency in {"USD", "$"}:
            return False

    if market is not None:
        normalized_market = str(market).strip().upper()
        if normalized_market in _KR_MARKETS:
            return True
        if normalized_market in _US_MARKETS:
            return False

    return is_krx_symbol(ticker)
