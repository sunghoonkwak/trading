# Trading Configuration Adapter

`infrastructure.trading_configuration` owns stock metadata file I/O, KIS
market mapping, and broker runtime feature flags (`KIS_ENABLE_REST_API`,
`KIS_ENABLE_DOMESTIC`, `TOSS_ENABLE_WS`) for
`src/infrastructure/stock_configuration.json`. Runtime and interface modules
load or save the shared stock metadata through this adapter.
