# Toss Stock Trading Trends (`src/infrastructure/toss/get_stock_trading_trends.py`)

The helpers query the daily Korean-stock investor-trading, program-trading,
short-selling, credit-trade, and securities-lending endpoints. They accept a
six-character KRX symbol (numeric or alphanumeric, e.g. `005930` or `0101N0`),
validate the documented `count` range of 1 through 100, and pass the returned
`nextUntil` cursor through for caller-owned pagination. All helpers use the
`STOCK_TRADING_TREND` rate-limit group.
