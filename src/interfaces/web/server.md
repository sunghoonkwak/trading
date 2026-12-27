# Web Server (`src/interfaces/web/server.py`)

FastAPI + Uvicorn web interface adapter serving the real-time Event Viewer
dashboard, quote snapshots, open orders, memos, and gated operational actions.

`src/main.py` (via `src/runtime_wiring.py`) builds each application instance
with `create_web_app(WebDependencies(...))`, giving each app its own
`ConnectionManager`, event-pipe broadcast callback, and runtime state without
module-global singletons.

## Core Logic

1. **WebSocket Streaming (`/ws`)**: Streams real-time `MKT`, `ODR`, `ALT`,
   `SYS`, and `CLR` events from `infrastructure.event_pipe` to connected
   browsers and handles the `sync_orders` client action (when runtime is ON).
2. **Static Assets**: Serves `index.html`, `favicon.ico`, and `/static/*`
   (`styles.css`, `app.js`) from `src/interfaces/web/`. Dashboard JavaScript
   renders broker, WebSocket, memo, and holdings strings as text nodes without
   building inline event handlers from external data.
3. **Read Endpoints**:
   - `GET /api/config`: Returns active dashboard feature flags and current
     trading runtime ON/OFF status.
   - `GET /api/quotes`: Returns configured quote-board tickers and initial
     Toss quote snapshots (`WebDependencies.get_quotes_state`).
   - `GET /api/memos`: Returns saved memos grouped by date.
   - `GET /api/holdings/{ticker}`: Returns per-account holdings detail for a
     ticker (requires trading runtime ON).
4. **Control Endpoints**:
   - `POST /api/memos/delete`: Deletes a memo entry (requires trading runtime
     ON and acquires the shared `memo_lock` used by Telegram memo writes).
   - `POST /api/orders/{order_id}/cancel`: Cancels an open order (requires
     trading runtime ON and `WEB_ENABLE_ORDER_CANCEL=true`).
   - `POST /api/trigger/portfolio`: Triggers the portfolio report job (requires
     trading runtime ON and `WEB_ENABLE_MANUAL_REPORT_TRIGGERS=true`).
   - `POST /api/trigger/order`: Triggers live strategy execution
     (`run_suite(execute=True)`, requires trading runtime ON and
     `WEB_ENABLE_MANUAL_REPORT_TRIGGERS=true`).
5. **HTTPS Support**: Automatically serves HTTPS when local TLS files exist
   under `src/interfaces/web/certs/`.

## Feature Flags

`GET /api/config` exposes the current flags so the UI hides disabled control
buttons automatically:

| Environment Variable | Default | Controls |
| --- | --- | --- |
| `WEB_ENABLE_ORDER_CANCEL` | `false` | `POST /api/orders/{order_id}/cancel` |
| `WEB_ENABLE_MANUAL_REPORT_TRIGGERS` | `false` | `POST /api/trigger/portfolio`, `POST /api/trigger/order` (live orders) |

Values `true`, `1`, `yes`, and `on` (case-insensitive) enable a flag.

## HTTPS / SSL Settings

```bash
# Run from the repository root
mkdir -p src/interfaces/web/certs
openssl req -x509 -newkey rsa:4096 \
  -keyout src/interfaces/web/certs/key.pem \
  -out src/interfaces/web/certs/cert.pem \
  -days 365 -nodes -subj "/CN=localhost/O=Trading/C=KR"
```

- `src/interfaces/web/certs/cert.pem` and `key.pem` are local-only (excluded
  from git and Docker build context; mount at runtime for standalone HTTPS).
- Automatically uses HTTPS when both files exist, falling back to HTTP
  otherwise (`use_ssl=False` forces HTTP).

## Key Functions

- `create_web_app(dependencies)`: Factory returning a configured `FastAPI`
  instance.
- `start_web_server(application, host, port, use_ssl)`: Starts Uvicorn for the
  composed `FastAPI` application on a background daemon thread.
