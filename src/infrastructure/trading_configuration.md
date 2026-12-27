# Trading Configuration Adapter

`infrastructure.trading_configuration` owns stock metadata file I/O, quote-board
ordering (`quote_board` in `src/infrastructure/stock_configuration.json`), KIS
market mapping, and broker runtime feature flags (`KIS_ENABLE_REST_API`,
`KIS_ENABLE_DOMESTIC`, `TOSS_ENABLE_WS`, `KIS_ENABLE_MARKET_WS`,
`TOSS_ENABLE_BUY_WARNING_GUARD`). Runtime and
interface modules load or save the shared stock metadata through this adapter.
