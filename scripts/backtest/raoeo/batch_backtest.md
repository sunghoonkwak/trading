# RAOEO Batch Backtest Script (`scripts/backtest/raoeo/batch_backtest.py`)

Batch backtesting script that simulates the RAOEO strategy across a grid of
start/end date combinations, compares results against benchmark tickers, and
generates a statistical Markdown report and CAGR distribution box plot.

## Core Logic

1. **Date-Combination Grid**: Generates monthly start/end pairs (default:
   `2022-01`–`2023-12` starts by `2025-01`–`2026-05` ends, configurable via CLI
   options).
2. **Preloaded Market Data**: Downloads historical OHLCV series once via
   `yfinance` and slices per period to accelerate repeated simulations.
3. **Multi-Case Simulation**: Reuses `run_simulation()` and `calculate_cagr()`
   from `backtest_raoeo.py` across 6 strategy variants (simple vs. compound
   reinvestment crossed with stop-buying, averaging-down, and defensive-sell
   behaviors) plus configured benchmarks (default: `SOXX,VOO,QQQ`).
4. **Statistics and Outlier Detection**: Computes mean, median, and percentile
   CAGR statistics per case and flags exceptional windows using Tukey's IQR
   rule.
5. **Report and Chart Output**: Writes a Markdown summary report
   (`batch_analysis_report*.md`) and a `seaborn`/`matplotlib` box plot
   (`batch_cagr_distribution*.png`).

## Key Functions

### `month_starts(start_month, end_month)`
Returns inclusive first-of-month `datetime` objects for `YYYY-MM` bounds.

### `parse_benchmark_list(value)`
Parses and deduplicates a comma-separated list of uppercase benchmark tickers.

### `apply_cash_ticker_option(config, cash_ticker=None, no_cash_ticker=False)`
Applies CLI overrides (`--cash-ticker` / `--no-cash-ticker`) to a loaded
strategy configuration copy.

### `build_output_paths(script_dir, ticker, cash_ticker=None, output_suffix=None)`
Builds report Markdown and box-plot PNG output paths under `script_dir`.

### `parse_args(argv=None)`
Parses CLI arguments: `--ticker`, `--start-from`, `--start-to`, `--end-from`,
`--end-to`, `--benchmarks`, `--output-suffix`, `--cash-ticker`, and
`--no-cash-ticker`.

### `main(argv=None)`
Orchestrates configuration loading, `yfinance` data retrieval, 6-case +
benchmark simulation, summary statistics (via local `get_stats()`), report
generation, and box-plot rendering.

## Configuration (`strategy_config.json`)

Shares `load_config(ticker)` from `backtest_raoeo.py`, supporting both schema
v2 (`strategy_brokers`) and legacy v1 RAOEO target definitions.

## Usage Example

```bash
# Run from the repository root using the project virtualenv
venv/bin/python scripts/backtest/raoeo/batch_backtest.py

# Example with custom ticker, window, and output suffix
venv/bin/python scripts/backtest/raoeo/batch_backtest.py --ticker SOXL --start-from 2023-01 --end-to 2026-04 --output-suffix sample
```
