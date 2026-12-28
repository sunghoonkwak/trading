# -*- coding: utf-8 -*-
"""Infrastructure adapters for the application-owned portfolio merge policy."""

import logging
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from domain.portfolio.scope import empty_portfolio_source

_empty_source = empty_portfolio_source


def invalidate_gsheet_cache() -> None:
    """Clear the GSheet adapter cache through the compatibility seam."""
    from infrastructure.gsheet.portfolio_source import invalidate_portfolio_cache

    invalidate_portfolio_cache()


def fetch_gsheet_portfolio() -> Tuple[Dict[str, Any], Optional[str]]:
    """Fetch GSheet data through the adapter compatibility seam."""
    from infrastructure.gsheet.portfolio_source import fetch_portfolio

    return fetch_portfolio()


def refresh_gsheet_cache() -> Dict[str, Any]:
    """Refresh the GSheet adapter cache through the compatibility seam."""
    from infrastructure.gsheet.portfolio_source import refresh_portfolio_cache

    return refresh_portfolio_cache(fetch_gsheet_portfolio)


def get_cached_gsheet_portfolio() -> Tuple[Dict[str, Any], Optional[str]]:
    """Read the GSheet adapter cache through the compatibility seam."""
    from infrastructure.gsheet.portfolio_source import get_cached_portfolio

    return get_cached_portfolio(fetch_gsheet_portfolio)


def fetch_toss_exchange_rate() -> Tuple[Optional[float], Optional[str]]:
    """Fetch the Toss USD/KRW rate used for Toss-only portfolio valuation."""
    try:
        from infrastructure.toss.auth import load_access_token
        from infrastructure.toss.rest.market_info import get_exchange_rate

        result = get_exchange_rate(
            base_currency="USD",
            quote_currency="KRW",
            access_token=load_access_token(),
        )
        return float(str(result.get("rate", "")).replace(",", "")), None
    except Exception as error:
        return None, str(error)


def _emit_alert(
    publish_alert: Optional[Callable[[str, str], None]],
    message: str,
    level: str,
) -> None:
    if publish_alert is None:
        return
    try:
        publish_alert(message, level)
    except Exception as error:
        logging.warning("[Portfolio] Alert publication failed: %s", error)


def fetch_toss_portfolio_source(
    *,
    publish_alert: Optional[Callable[[str, str], None]] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Fetch Toss source data and emit portfolio alerts via injected publisher."""
    from infrastructure.toss.portfolio import fetch_toss_portfolio

    try:
        _emit_alert(publish_alert, "[Toss] Fetching Toss API data...", "INFO")
        toss_data, toss_error = fetch_toss_portfolio()
        if toss_error:
            _emit_alert(publish_alert, f"Toss Warning: {toss_error}", "WARN")
        else:
            _emit_alert(
                publish_alert,
                f"[Toss] {len(toss_data.get('holdings', []))} holdings loaded",
                "SUCCESS",
            )
        return toss_data, toss_error
    except Exception as error:
        toss_error = str(error)
        _emit_alert(publish_alert, f"Toss Warning: {toss_error}", "WARN")
        return _empty_source(), toss_error


def fetch_toss_prices(tickers: Iterable[str]) -> Dict[str, float]:
    """Fetch current prices from Toss market data without KIS fallback."""
    symbols = sorted(
        {
            str(ticker).strip().upper()
            for ticker in tickers
            if str(ticker).strip()
        }
    )
    if not symbols:
        return {}

    try:
        from infrastructure.toss.auth import load_access_token
        from infrastructure.toss.rest.market_data import fetch_last_prices

        return fetch_last_prices(symbols, access_token=load_access_token())
    except Exception as error:
        logging.warning("[Portfolio] Toss current price fetch failed: %s", error)
        return {}


def build_warning_notifier(
    *,
    publish_alert: Optional[Callable[[str, str], None]] = None,
    notify: Optional[Callable[[str], None]] = None,
) -> Callable[[str], None]:
    """Build an instance-scoped portfolio warning publisher."""

    def send_warning(message: str) -> None:
        _emit_alert(publish_alert, message, "WARNING")
        if notify is not None:
            try:
                notify(message)
            except Exception as error:
                logging.warning("[Portfolio] Telegram warning failed: %s", error)

    return send_warning
