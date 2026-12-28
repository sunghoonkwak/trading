# -*- coding: utf-8 -*-
"""Provider-neutral adapter for Toss-first market data lookups."""

import logging
from typing import Dict, Iterable, Optional

from infrastructure import runtime_settings
from infrastructure.kis import market_codes as kis_market_codes


def _get_price_module():
    from infrastructure.kis.kis_api.overseas_stock.price import price as price_module

    return price_module


def fetch_price(ticker: str, exchange: Optional[str] = None) -> float:
    """Fetch the latest REST price for a ticker through the KIS price API."""
    if not runtime_settings.is_kis_rest_api_enabled():
        return 0.0

    if not exchange:
        exchange = kis_market_codes.get_kis_exchange_code(ticker)
    try:
        df = _get_price_module().price("", exchange, ticker.upper(), "real")
        if df is not None and not df.empty:
            row = df.iloc[0]
            for field in ['last', 'base', 'ovrs_stck_prpr', 'stck_prpr', 'prpr', 'clpr']:
                val = row.get(field)
                if val and float(val) > 0:
                    return float(val)
        return 0.0
    except Exception as e:
        logging.warning(f"[MarketData] {ticker} price fetch failed: {e}")
        return 0.0


def fetch_prices(tickers: Iterable[str]) -> Dict[str, float]:
    """Fetch current prices through Toss first, then fill gaps with KIS."""
    symbols = sorted(
        {
            str(ticker).strip().upper()
            for ticker in tickers
            if str(ticker).strip()
        }
    )
    if not symbols:
        return {}

    prices: Dict[str, float] = {}
    try:
        from infrastructure.toss.auth import load_access_token
        from infrastructure.toss.rest.market_data import fetch_last_prices

        prices = fetch_last_prices(symbols, access_token=load_access_token())
    except Exception as e:
        logging.warning(f"[MarketData] Toss batch price fetch failed: {e}")

    for symbol in symbols:
        if prices.get(symbol, 0.0) <= 0:
            price = fetch_price(symbol)
            if price > 0:
                prices[symbol] = price

    return prices


def get_current_price(ticker: str) -> float:
    """Return the current Toss-first price for a ticker."""
    symbol = str(ticker).strip().upper()
    if not symbol:
        return 0.0
    return fetch_prices([symbol]).get(symbol, 0.0)
