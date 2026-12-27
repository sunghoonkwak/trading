# Toss Stocks, Rankings & Sectors REST Helpers (`src/infrastructure/toss/rest/stocks.py`)

Account-independent stock-discovery and flow endpoints:

- `list_stocks()` (`GET /api/v1/stocks/all`, `STOCK_ALL` group)
- `get_stock_warnings()` (`GET /api/v1/stocks/{symbol}/warnings`, `STOCK` group)
- `get_stock_investor_trading()`, `get_stock_program_trades()`,
  `get_stock_short_selling()`, `get_stock_credit_trades()`,
  `get_stock_securities_lending()` (`STOCK_TRADING_TREND` group; accepts
  six-character numeric or alphanumeric KRX symbols such as `005930`, `0101N0`)
- `get_rankings()`, `get_investor_trading_rankings()` (`RANKING` group)
- `get_sectors()`, `get_sector_detail()`, `get_sector_stocks()`,
  `get_sector_etfs()` (`SECTOR` group), and `get_sector_rankings()`
  (`SECTOR_RANKING` group)
