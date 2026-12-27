# Portfolio Processing (`src/domain/portfolio/processing.py`)

Pure portfolio aggregation and valuation helpers with no runtime I/O
dependencies (no KIS worker, Telegram, display alerts, or file persistence).

## Responsibilities

- `PortfolioProcessor.merge_holdings`: merges per-account holdings and cash
  entries into ticker-keyed holdings and pseudo-ticker cash entries using a
  consistent per-ticker price (preferring positive `cur_price` with `avg_price`
  fallback).
- `PortfolioProcessor.calculate_stats`: computes USD/KRW equity totals, cash
  totals, total portfolio value, and market/cash ratios while safely handling
  missing or non-positive exchange rates (`0.0`).
- `PortfolioProcessor.calculate_equity_totals`, `aggregate_ticker_holdings`,
  and `calculate_average_prices`: provide reusable equity rollups and average
  cost/price aggregations consumed by interfaces and quote tracking.

## Boundary

Application portfolio services own retrieval orchestration, persistence, and
alerts. This module only transforms input mappings deterministically.
