# Toss Stock Universe Query (`src/infrastructure/toss/list_stocks.py`)

`list_stocks()` reads the tradeable stock universe for one Toss market. It
validates the documented market, status, security-type, and common-share
filters, then uses the `STOCK_ALL` rate-limit group.
