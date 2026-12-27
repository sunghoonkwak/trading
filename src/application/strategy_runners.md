# Strategy Runners (`src/application/strategy_runners.py`)

Concrete 6-step execution runners and durable order-submission helpers invoked
by `StrategyExecutionRuntime`:

- **Durable Submission & Recovery**: `submit_strategy_orders()`,
  `persist_submission_intent()`, `retry_failed_history_orders()`, and
  per-strategy history handlers (`handle_raoeo_history`, `handle_va_history`,
  `handle_rebalancing_history`).
- **Strategy Runners**: `run_raoeo_strategy()`, `run_va_strategy()`, and
  `run_rebalancing_strategy()` accept injected dates, services, and ports so
  they have no module-global state. Dry-run previews (`execute=False`) never
  persist strategy history across any of the three runners.
- **Rebalancing Helpers**: `calculate_raoeo_reserved_cash()`,
  `rebalancing_reference_asset()`, `rebalancing_history_context()`, and
  `get_cached_orderable_usd()`.
