# Strategy Cash Funding (`src/application/strategy_cash_funding.py`)

Application orchestration for manual RAOEO `cash_ticker` funding used by
`StrategyExecutionRuntime`:

- `prepare_cash_funding()`: determines pending RAOEO buy shortfall using
  orderable USD (reusing Toss `USD cash` buying power already present in the
  report) and delegates order sizing to `domain.strategy.raoeo`.
- `execute_cash_funding()`: persists an ambiguous submission intent before
  sending the funding sale through `DurableOrderSubmissionService`, and waits
  5 seconds after an accepted sale before downstream strategy execution.
- `save_cash_funding_result()`: stores funding outcomes under
  `cash_funding_results` separately from retryable strategy orders.
