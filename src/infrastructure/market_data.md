# Market Data Adapter (`src/infrastructure/market_data.py`)

Provider-neutral infrastructure adapter combining Toss batch quotes and KIS
REST price lookups.

- `fetch_prices(tickers)`: fetches last prices in batches via Toss
  `fetch_last_prices()` first and fills only missing symbols via KIS REST
  (`fetch_price()`).
- `get_current_price(ticker)`: resolves a single ticker through `fetch_prices()`
  (Toss-first with KIS fallback).
- `fetch_price(ticker, exchange=None)`: KIS REST single-ticker price lookup.
- `KIS_ENABLE_REST_API=false` short-circuits only the KIS fallback to `0.0`
  while keeping Toss lookups active.

KIS wrappers are lazy-loaded at call time so importing this adapter never reads
credential files or runtime state.
