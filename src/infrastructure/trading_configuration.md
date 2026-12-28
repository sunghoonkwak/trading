# Trading Configuration Adapter (`src/infrastructure/trading_configuration.py`)

`infrastructure.trading_configuration` owns stock metadata file I/O and
quote-board ordering (`quote_board` in
`src/infrastructure/stock_configuration.json`). Environment feature flags live
in `src/infrastructure/runtime_settings.py`, and KIS market-prefix / exchange
code mapping lives in `src/infrastructure/kis/market_codes.py`.
