# -*- coding: utf-8 -*-
"""KIS-specific US exchange code and WebSocket market-prefix mapping."""

from infrastructure import trading_configuration as trading_config

_DEFAULT_KIS_US_MARKET = ("NAS", "DNAS")
_KIS_US_MARKETS = {
    "NASDAQ": _DEFAULT_KIS_US_MARKET,
    "NASD": _DEFAULT_KIS_US_MARKET,
    "NAS": _DEFAULT_KIS_US_MARKET,
    "NYSE": ("NYS", "DNYS"),
    "NYS": ("NYS", "DNYS"),
    "AMEX": ("AMS", "DAMS"),
    "AMS": ("AMS", "DAMS"),
}
_KIS_MARKET_PREFIXES = tuple(
    dict.fromkeys(prefix for _, prefix in _KIS_US_MARKETS.values())
)


def strip_market_prefix(ticker: str) -> str:
    """Remove KIS overseas WebSocket market prefix (e.g. DNAS, DNYS, DAMS)."""
    for prefix in _KIS_MARKET_PREFIXES:
        if ticker.startswith(prefix):
            return ticker[len(prefix):]
    return ticker


def get_kis_exchange_code(ticker: str) -> str:
    """Return the 3-letter KIS US exchange code (NAS, NYS, AMS) for a ticker."""
    clean_ticker = strip_market_prefix(ticker)
    market = trading_config.get_stock_info(clean_ticker).get("market", "NASDAQ").upper()
    return _KIS_US_MARKETS.get(market, _DEFAULT_KIS_US_MARKET)[0]


def get_kis_market_prefix(ticker: str) -> str:
    """Return a KIS overseas WebSocket tr_key prefixed with DNAS/DNYS/DAMS."""
    if any(ticker.startswith(prefix) for prefix in _KIS_MARKET_PREFIXES):
        return ticker
    market = trading_config.get_stock_info(ticker).get("market", "NASDAQ").upper()
    return _KIS_US_MARKETS.get(market, _DEFAULT_KIS_US_MARKET)[1] + ticker
