# Multi-Broker Strategy Runtime

`MultiBrokerStrategyExecutionRuntime` owns the sequential execution boundary
for broker-specific `StrategyExecutionRuntime` instances.

- Each broker runtime receives only its own strategy configuration, portfolio
  scope, order ports, buying power, and strategy history view.
- Toss and KIS are executed sequentially so their account state and order
  history cannot be mixed.
- Reports retain `broker_reports` for Telegram and scheduler presentation while
  preserving the established aggregate report fields used for status and order
  checks.
- Strategy toggles inside an existing broker scope are reloaded per run. Adding
  or removing an enabled broker requires a runtime restart and is rejected until
  the process has been restarted.
- Manual RAOEO cash funding is routed back to the broker that produced the buy
  requirement. A single confirmation cannot fund multiple brokers at once.
- `clear_history()` invokes every broker runtime sequentially and aggregates
  `removed` with `any(...)` alongside per-broker `broker_results`, so both
  shared and isolated broker history stores behave consistently.
