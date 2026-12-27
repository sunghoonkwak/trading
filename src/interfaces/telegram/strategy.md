# Telegram Strategy Handler (`src/interfaces/telegram/strategy.py`)

Handles `/strategy` (RAOEO & Value Averaging preview/confirmation with optional
manual `cash_ticker` funding) and `/clear_strategy_history [date]`.
`StrategyCommandHandler` consumes only the application callables injected via
`StrategyCommandDependencies`.

## Core Logic

1. **Dry-Run Preview (`execute=False`)**:
   - Runs RAOEO and Value Averaging together via
     `strategy_run_service.run_suite(execute=False)` so both share one
     portfolio/price snapshot without submitting live orders or mutating
     `strategy_history.json`.
2. **Interactive Execution & Manual `cash_ticker` Funding**:
   - Displays the formatted multi-broker report (`format_strategy_report()`).
   - For each broker with pending RAOEO buy orders, calls
     `prepare_cash_funding()` using that broker's orderable USD (reusing Toss
     `USD cash` buying power or querying KIS `ovrs_ord_psbl_amt`).
   - When a shortfall exists, shows the required buy budget, orderable USD, and
     the proposed `cash_ticker` sell quantity, limit price, and estimated
     proceeds (or the rejection error if held shares are insufficient), and
     offers three buttons: sell `cash_ticker` & execute, execute without cash
     sale, or cancel.
   - When orderable USD is sufficient, offers execute or cancel only.
   - Selecting cash funding re-validates on confirmation, submits the sell
     order, records the funding outcome under `cash_funding_results` (carried
     into multi-broker Telegram reports), waits 5 seconds after acceptance, and
     then executes the suite. If funding cannot be built or fails, both RAOEO
     and Value Averaging execution are aborted.
3. **Strategy History Reset (`/clear_strategy_history [date]`)**:
   - Normalizes the optional date (`YYYYMMDD` or `YYYY-MM-DD`, defaulting to
     today in US/Eastern) and asks for inline confirmation (60s timeout,
     guarded by the pending-confirmation tracker so `/system_off` waits until
     resolved or expired).
   - On confirmation, calls `clear_history()` across configured broker runtimes
     so each broker removes its own `brokers.<broker>` record for that date.

## Key Functions

- `cmd_strategy`: Runs the dry-run suite preview and prepares optional cash
  funding.
- `handle_strategy_callback`: Executes confirmed orders (with or without
  `cash_ticker` sale) or cancels the prompt.
- `cmd_clear_strategy_history` / `handle_clear_strategy_history_callback`:
  Prompts for and executes broker-scoped date history removal.
- `strategy_timeout` / `clear_strategy_history_timeout`: Expire unanswered
  confirmation messages and clear pending confirmation state.
