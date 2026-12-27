# Telegram Rebalancing Handler (`src/interfaces/telegram/rebalancing.py`)

Handles the `/rebalance` command for previewing and confirming Rebalancing
strategy orders. `RebalancingCommandHandler` holds the `StrategyRunService`
injected from the composition root.

## Core Logic

1. **Preview (`execute=False`)**: Calls `strategy_run_service.run_rebalancing(execute=False)`
   to calculate current vs. target weights and proposed orders without
   submitting live orders.
2. **Interactive Confirmation (`execute=True`)**: Displays the formatted
   rebalancing report and, when executable orders exist, attaches an inline
   confirmation keyboard (`build_confirm_keyboard()`). Clicking execute submits
   orders with `execute=True` and reports the outcome; clicking cancel or
   timing out (`reb_timeout`) closes the confirmation safely and clears the
   pending-confirmation guard.

## Key Functions

- `cmd_rebalance`: Runs the dry-run preview and replies with the report and
  optional confirmation buttons.
- `handle_reb_callback`: Executes confirmed rebalancing orders or cancels the
  prompt.
- `reb_timeout`: Expires the confirmation message and clears pending
  confirmation state.
