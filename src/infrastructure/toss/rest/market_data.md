# Toss Market-Data REST Helpers (`src/infrastructure/toss/rest/market_data.py`)

Account-independent market-data read endpoints:

- `get_prices()` (`GET /api/v1/prices`, up to 200 symbols, `MARKET_DATA`), plus
  shared batching helpers `get_prices_batched()` and `fetch_last_prices()`
  used by portfolio integration, market data, and WebSocket quote warm-up
- `get_orderbook()` (`GET /api/v1/orderbook`, `MARKET_DATA`)
- `get_trades()` (`GET /api/v1/trades`, count 1-50, `MARKET_DATA`)
- `get_price_limit()` (`GET /api/v1/price-limits`, `MARKET_DATA`)
- `get_candles()` (`GET /api/v1/candles`, `1m`/`1d`, newest-first, `1m` timestamps
  represent bar end times, `MARKET_DATA_CHART`)
