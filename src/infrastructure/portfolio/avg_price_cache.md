# Portfolio Average Price Cache (`src/infrastructure/portfolio/avg_price_cache.py`)

Provides `PortfolioAvgPriceCache` and `compute_portfolio_avg_prices()` to load
per-symbol weighted average entry prices lazily from `portfolio.json` (only
reloading when file `mtime` changes) for injection into real-time quote
trackers.
