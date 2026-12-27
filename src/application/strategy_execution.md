# Strategy Execution Service (`src/application/strategy_execution.py`)

Coordinates execution of all configured trading strategies (`RAOEO`,
`Value Averaging`, and `Rebalancing`) for a single broker scope.

## Core Logic

1. **Unified 6-Step Execution Flow**:
   - Every strategy runs through `Enabled Check` -> `Market Check` ->
     `History Check` -> `Determine Action` -> `Execute` -> `Report`.
   - Common session setup (date, market status, base report, history/order
     services) and active-target filtering live in
     `strategy_execution_lifecycle.py`; concrete strategy runners and retry
     logic live in `strategy_runners.py`; manual RAOEO cash funding lives in
     `strategy_cash_funding.py`.

2. **Centralized Market Status**:
   - Evaluates US trading hours and market holidays through the market-status
     adapter injected from the composition root.

3. **Scoped Market Data & Pricing**:
   - `StrategyMarketDataService` fetches holdings for the runtime's isolated
     broker scope (`kis` or `toss`) so KIS and Toss balances/average prices are
     never mixed.
   - Prices prefer holding `cur_price`, then query missing strategy symbols via
     Toss batch quotes (`get_prices`), falling back to KIS REST pricing only
     for symbols still missing.
   - `StrategyRunContext` shares one portfolio/price snapshot across RAOEO and
     Value Averaging inside `run_suite()`.

4. **Durable History & Concurrency**:
   - Stores per-date results in `strategy_history.json` isolated under
     `brokers.<broker>`.
   - Before live broker submission, `DurableOrderSubmissionService` atomically
     persists an `ambiguous` intent with correlation IDs, submits orders, and
     then persists final outcomes. Persistence failures halt unsafe retries and
     block automatic resubmission until reconciled.
   - All runs on a runtime instance share a single lock so Telegram, scheduler,
     and manual triggers cannot submit duplicate strategy orders concurrently.
   - On retries, already-`succeeded` orders are skipped and only `pending`
     orders are resubmitted. Dry runs (`execute=False`) do not write history
     for RAOEO, Value Averaging, or Rebalancing.
   - Approved manual `cash_ticker` funding outcomes are stored under
     `cash_funding_results` separately from retryable strategy orders.
   - Unfilled RAOEO `normal`/`average` buy budgets below a single share are
     recorded under `skipped_buy_budgets` for carryover into subsequent runs.

5. **Timeout Handling**:
   - Captures `requests.exceptions.Timeout` cleanly, logs the reason, and
     reports `StrategyStatus.ERROR` with `"API Timeout"` without crashing the
     caller.

## Key Types and Functions

### `StrategyExecutionRuntime`
Constructed per enabled broker in `src/runtime_wiring.py` with explicit
`StrategyExecutionDependencies` and wrapped by
`MultiBrokerStrategyExecutionRuntime`. Telegram and scheduler interfaces
receive only the outer runtime's `strategy_run_service()`,
`prepare_cash_funding()`, `execute_cash_funding()`,
`save_cash_funding_result()`, and `clear_history()`.

Module-level compatibility functions (`run_raoeo_strategy`, `run_va_strategy`,
`run_rebalancing_strategy`, `run_strategy_suite`, etc.) remain thin wrappers
delegating through `_legacy_runtime()` for tests and scripts.

### `runtime.run_suite(execute=False)`
Runs RAOEO and Value Averaging under a shared `StrategyRunContext` so both
strategies reuse one portfolio and price snapshot.

### `runtime.run_raoeo`, `runtime.run_value_averaging`, `runtime.run_rebalancing`
Execute a single strategy and return a standardized report dict (`status`,
`orders`, `succeeded_orders`, `pending_orders`, `market_status`, `info`).

- `execute=True` submits live orders and records history; `execute=False`
  returns a dry-run preview without modifying `strategy_history.json`.
- `run_rebalancing(orderable_cache_key=...)` caches the first buying-power
  lookup per US trading date during periodic scheduler checks; manual commands
  always fetch fresh buying power.

### `runtime.prepare_cash_funding`, `runtime.execute_cash_funding`
Used exclusively by the manual Telegram `/strategy` confirmation flow:

- Computes RAOEO buy shortfall against orderable USD (reusing Toss `USD cash`
  buying power when present in the report; Value Averaging orders are excluded).
- Rejects funding if the account holds fewer `cash_ticker` shares than needed.
- On operator confirmation, submits the `cash_ticker` sell order and waits 5
  seconds after acceptance before continuing with strategy execution.
- Scheduled `run_raoeo(execute=True)` never creates `cash_ticker` sell orders.

### `runtime.clear_history(target_date)`
Removes the specified US/Eastern date's history entry for this broker scope
under `brokers.<broker>` (deleting the top-level date object only when no other
brokers remain on that date).

## Configuration (`strategy_config.json`)

```json
{
  "schema_version": 2,
  "strategy_brokers": {
    "toss": {
      "enabled": true,
      "cash_ticker": "TLTW",
      "strategies": {
        "raoeo": {
          "enabled": true,
          "targets": {
            "SOXL": { "enabled": { "buy": false, "sell": true } }
          }
        }
      }
    }
  }
}
```
