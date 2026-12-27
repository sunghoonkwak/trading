# Trading System Main (`src/main.py`)

Docker runtime entry point and composition root for the KIS/Toss real-time
trading system. Detailed collaborator construction lives in
`src/runtime_wiring.py` (which may only be imported by `src/main.py`, enforced
by `tests/architecture/test_boundaries.py`), keeping `TradingSystem` focused on
lifecycle control and fail-closed startup/shutdown orchestration.

## Startup & Lifecycle Model

`src/main.py` separates container control-plane startup from trading runtime
activation:

1. **Process Boot (`TradingSystem.run`)**:
   - Installs the global 30-second default `requests` timeout via
     `infrastructure.http_defaults.install_requests_default_timeout()` and
     KIS HTTP logging via `infrastructure.kis.logger.install_kis_logging()`.
   - Verifies `ENV_MODE=docker` and acquires the single-instance process lock
     via `infrastructure.lock_manager.acquire_lock()`.
   - Initializes the Telegram bot (fail-fast: exits with code `1` if Telegram
     cannot start).
   - Starts the FastAPI web dashboard control plane (`start_web_server()`).
   - Enters the daemon wait loop with the trading runtime in the **OFF** state.
2. **Runtime Activation (`start_trading_runtime`, via Telegram `/system_on`)**:
   - Warms the Google Sheets portfolio cache (`initialize_gsheet_cache()`).
   - Initializes KIS worker thread, REST auth (skipped when
     `KIS_ENABLE_REST_API=false`), WebSocket auth, event pipe, and KIS
     WebSocket subscriptions (`initialize_kis()`).
   - Initializes the daily Toss OAuth2 token and starts the Toss WebSocket
     client (`personal:order`, `trade:us`, `trade:kr` with `TossQuoteTracker`)
     when `TOSS_ENABLE_WS` is enabled (`initialize_toss()`).
   - Synchronizes KIS and Toss open orders (`sync_open_orders()`).
   - Starts the background scheduler (`start_scheduler()`) and marks the
     trading runtime **ON**.
   - If any step fails, rolls back started dependencies, sends a best-effort
     Telegram failure alert noting that the trading runtime remains **OFF**
     while the Telegram and web control plane remain available, and keeps the
     container alive for inspection or retry.
3. **Runtime Stop (`stop_trading_runtime`, via Telegram `/system_off`)**:
   - Idempotently stops the scheduler, Toss WebSocket/event handler, and KIS
     worker/WebSocket while keeping Telegram and the web dashboard running.
4. **Process Exit (`shutdown`)**:
   - Stops the trading runtime and sends the final Telegram shutdown message.

## Web Control Surface While Runtime Is OFF

The web dashboard stays reachable throughout container uptime, but while the
trading runtime is **OFF**, external-API and mutating endpoints are blocked:
WebSocket `sync_orders`, `/api/orders/{order_id}/cancel`,
`/api/trigger/portfolio`, `/api/trigger/order`, `/api/holdings/{ticker}`, and
`/api/memos/delete`. Static pages, `/api/config`, `/api/quotes`, and
`GET /api/memos` remain available.

## Usage

```bash
# Always run inside Docker; direct host execution of src/main.py is blocked.
docker compose up -d --build
```
