# Toss Quote Tracker (`src/infrastructure/toss/ws/quote_tracker.py`)

Enriches Toss `trade:us` / `trade:kr` real-time trade ticks for the web
dashboard Quotes panel (`Name|Ticker|Last(Vol)|Diff(Rate%)|Low~High|MyPnL%`).

## Responsibilities

- Warm up initial prices using one batch `GET /api/v1/prices` call and seed
  daily `prev_close` + intraday `day_low` / `day_high` baselines from
  `GET /api/v1/candles?interval=1d&count=2`.
- Update intraday range and daily change/rate on every incoming trade frame,
  automatically refreshing the daily baseline when the market trading date
  advances.
- Compute live personal return (`MyPnL%`) against weighted average entry prices
  loaded lazily from `portfolio.json` (reloaded only when file `mtime` changes).
- Emit `MKT` updates through `infrastructure.event_pipe.print_viewer()` and
  expose cached snapshots via `get_snapshots()` for instant web dashboard loads.
