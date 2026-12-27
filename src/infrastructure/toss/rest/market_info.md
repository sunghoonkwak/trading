# Toss Market-Info & Indicators REST Helpers (`src/infrastructure/toss/rest/market_info.py`)

Account-independent exchange-rate, market-calendar, and market-indicator
helpers:

- `get_exchange_rate()`, `get_kr_market_calendar()`, `get_us_market_calendar()`
  (`MARKET_INFO` group)
- `get_market_indicator_prices()`, `get_market_indicator_investor_trading()`
  (`MARKET_INDICATOR` group)
- `get_market_indicator_candles()` (`MARKET_INDICATOR_CHART` group, newest-first)
