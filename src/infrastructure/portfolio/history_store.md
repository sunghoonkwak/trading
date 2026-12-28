# Portfolio History Store (`src/infrastructure/portfolio/history_store.py`)

Filesystem adapter implementing `application.ports.PortfolioHistoryStore` for
listing, reading, and saving daily `portfolio_<YYYYMMDD>.json` snapshots and
archived `report_<YYYYMMDD>.txt` files.
