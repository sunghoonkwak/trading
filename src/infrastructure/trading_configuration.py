"""Stock metadata and quote-board configuration adapter."""

import json
import logging
from pathlib import Path
from typing import Any, Optional

from domain.portfolio.symbols import is_krx_symbol

STOCK_CONFIGURATION_PATH = Path(__file__).resolve().parent / "stock_configuration.json"


def load_stock_configuration() -> dict[str, Any]:
    try:
        with STOCK_CONFIGURATION_PATH.open(encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        logging.warning("Failed to load stock_configuration.json: file not found")
    except Exception as error:
        logging.warning("Failed to load stock_configuration.json: %s", error)
    return {}


def save_stock_configuration(configuration: dict[str, Any]) -> None:
    try:
        with STOCK_CONFIGURATION_PATH.open("w", encoding="utf-8") as file:
            json.dump(configuration, file, indent=4, ensure_ascii=False)
    except Exception as error:
        logging.warning("Failed to save stock_configuration.json: %s", error)


CONFIG = load_stock_configuration()


def _find_stock_entry(ticker: str) -> tuple[Optional[str], dict[str, Any]]:
    clean_ticker = str(ticker or "").strip()
    for market in ("KR", "US"):
        for stock in CONFIG.get(market, []):
            if str(stock.get("ticker", "")).strip() == clean_ticker:
                return market, stock
    return None, {}


def get_quote_board_stocks() -> list[dict[str, Any]]:
    """Return ordered quote-board entries resolved from ``quote_board`` (or legacy flags)."""
    raw_board = CONFIG.get("quote_board")
    if isinstance(raw_board, list):
        resolved: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_ticker in raw_board:
            ticker = str(raw_ticker).strip()
            if not ticker or ticker in seen:
                continue
            seen.add(ticker)
            market_group, stock = _find_stock_entry(ticker)
            inferred_group = market_group or ("KR" if is_krx_symbol(ticker) else "US")
            resolved.append(
                {
                    "ticker": ticker,
                    "name": str(stock.get("name") or ticker).strip(),
                    "market": str(stock.get("market", "")).strip(),
                    "market_group": inferred_group,
                }
            )
        return resolved

    # Legacy fallback when ``quote_board`` is absent (e.g., minimal test fixtures).
    return [
        {
            "ticker": str(stock["ticker"]).strip(),
            "name": str(stock.get("name") or stock["ticker"]).strip(),
            "market": str(stock.get("market", "")).strip(),
            "market_group": market,
        }
        for market in ("US", "KR")
        for stock in CONFIG.get(market, [])
        if not stock.get("disabled") and stock.get("ticker")
    ]


def get_enabled_stocks(market: str) -> list[dict[str, Any]]:
    target_market = market.strip().upper()
    return [
        entry
        for entry in get_quote_board_stocks()
        if entry["market_group"] == target_market
    ]


def get_enabled_tickers(market: str) -> list[str]:
    return [str(stock["ticker"]).strip() for stock in get_enabled_stocks(market)]


def get_stock_info(ticker: str) -> dict:
    _, stock = _find_stock_entry(ticker)
    return stock


def update_stock_name(ticker: str, new_name: str) -> None:
    stock = get_stock_info(ticker)
    if stock and new_name and stock.get("name") != new_name:
        stock["name"] = new_name
        save_stock_configuration(CONFIG)
