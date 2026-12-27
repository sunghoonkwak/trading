# Runtime Wiring (`src/runtime_wiring.py`)

Composition-root collaborator builders extracted from `src/main.py`.

This module is owned by the production composition root and is imported only by
`src/main.py` (enforced by `tests/architecture/test_boundaries.py`):

- `build_portfolio_service()`, `configure_gsheet_source()`,
  `configure_kis_portfolio_source()`: assemble portfolio retrieval, caching,
  and weight calculation collaborators.
- `build_strategy_execution_runtime()`: compose isolated per-broker
  `StrategyExecutionRuntime` instances wrapped in
  `MultiBrokerStrategyExecutionRuntime`.
- `build_telegram_init_kwargs()`, `wire_telegram_notification_adapters()`:
  assemble Telegram handler dependencies and wire infrastructure notification
  callbacks after bot startup.
- `configure_kis_runtime_adapters()`: register KIS auth/WebSocket/worker state
  publishers, ticker subscriptions, and vendor hooks.
- `build_toss_websocket_runtime()`: compose the Toss WebSocket client,
  non-blocking `personal:order` / `trade:us` / `trade:kr` event handler, and
  `TossQuoteTracker` warm-up with Telegram, display, and state hooks.
- `build_portfolio_runner()`, `build_scheduler_runner()`, `build_web_app()`:
  compose the scheduler and FastAPI web dashboard with shared report helpers.
