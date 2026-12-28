# Scheduled portfolio report interface adapter

`portfolio_runner.py` orchestrates the daily portfolio report job using an
injected `PortfolioReader` and `PortfolioHistoryStore`. Tuesday through
Saturday collect and report fresh data; Monday reuses Friday's saved snapshot;
Sunday skips the job.

File persistence lives in `src/infrastructure/portfolio/history_store.py`, and
pure multi-period equity/mover calculations live in
`src/domain/portfolio/performance.py`. This adapter handles scheduling policy,
HTML formatting of comparison output, and operator notification delivery.
