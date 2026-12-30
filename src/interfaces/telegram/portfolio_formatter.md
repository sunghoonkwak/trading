# Telegram Portfolio Formatter (`src/interfaces/telegram/portfolio_formatter.py`)

Telegram HTML presentation helpers for portfolio and open-order responses:

- `format_portfolio_summary()`: formats totals, cash ratio, US/KR asset
  statistics, KIS/Toss USD cash breakdown (when broker accounts/cash data are
  present), exchange rate, and Fear & Greed index; renders application errors
  safely.
- `format_weight_diffs()`: formats significant target-weight differences (with
  group totals and main ticker quantities) and cash weight summary.
- `format_ticker_detail()` / `format_ticker_not_in_portfolio()`: formats
  per-ticker holdings, P&L, weights, and fallback market prices.
- `format_placed_orders()`: groups KIS US/KR and Toss open orders by broker,
  ticker, and buy/sell side.
- `format_gsheet_sync_preview()`, `format_gsheet_sync_apply_result()`, and
  `format_gsheet_cache_refresh_result()`: format `/gsheet` cache refresh and
  Toss-to-GSheet preview/apply messages.
