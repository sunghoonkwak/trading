# KIS WebSocket Manager (`src/infrastructure/kis/ws_manager.py`)

Infrastructure adapter managing KIS WebSocket connection lifecycle,
subscriptions, and startup/shutdown timeouts.

Before startup, `src/main.py` (via `src/runtime_wiring.py`) injects:
- Subscription providers (`domestic_enabled`, domestic/overseas tickers, and
  overseas market prefix)
- Best-effort alert and WebSocket lifecycle state publishers
- The application-owned KIS event handler (`on_result`)

If required collaborators have not been configured, initialization fails closed
without starting a WebSocket connection.
