# Market Signals Adapter (`src/infrastructure/market_signals.py`)

Infrastructure adapter owning external US market-calendar and Fear & Greed
sentiment lookups injected by `src/runtime_wiring.py`.

## Key Functions

- `get_us_rebalancing_window(us_date, ...)`: queries Toss
  `GET /api/v1/market-calendar/US` (cached per date, up to 30 dates) to compute
  the daily ET rebalancing window (`open + 10m` to `close - 20m`, e.g.,
  `09:40–12:40 ET` on 13:00 ET early-close days, `None` on holidays), falling
  back to NYSE calendar + `09:40–15:40 ET` on API error.
- `clear_us_rebalancing_window_cache()`: clears the daily window cache for
  tests or resets.
- `get_us_market_status(date=None)`: checks US weekend/holiday status and
  regular trading window (`05:00–16:00 ET`), failing open if
  `pandas_market_calendars` is unavailable.
- `get_fear_and_greed()`: fetches the Fear & Greed index with a 10-minute
  in-memory cache (defaulting to `50.0` if unavailable).
