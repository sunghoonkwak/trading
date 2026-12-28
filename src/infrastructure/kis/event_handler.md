# KIS Event Handler (`src/infrastructure/kis/event_handler.py`)

Processes real-time market-quote, order-execution, and keepalive messages
received from the KIS WebSocket client.

## Key Functions

### `configure_notification_sender(sender)`
Registers the Telegram notification callback injected by the composition root.

### `configure_order_event_recorder(recorder)`
Registers the `OrderLifecycleService.record_broker_event` callback so incoming
KIS order notices update `strategy_history.json` and tag logs, alerts, and
Telegram notifications with `[KIS][<STRATEGY>]` or `[KIS][MANUAL]`.

### `on_result(ws, tr_id, df, dm)`
Callback invoked whenever the KIS WebSocket receives a frame.

- **Parameters**:
  - `ws`: WebSocket instance
  - `tr_id`: Transaction ID (e.g., quotes `H0UNASP0` / `H0UNCNT0`, executions
    `H0STCNI0` / `H0GSCNI0`)
  - `df`: Parsed `pandas.DataFrame` (when present)
  - `dm`: Raw metadata dict (when present)

#### Responsibilities
1. **Market Data (`H0UNASP0`, `H0UNCNT0`, etc.)**:
   - Parses quote and trade packets, filtering malformed rows (e.g., invalid
     ticker lengths).
   - Formats and emits `MKT` updates through `infrastructure.event_pipe` using
     the same 6-column schema as Toss WS and the web UI:
     ```text
     Name|Ticker|Last(Vol)|Diff(Rate%)|Low~High|MyPnL%
     ```
     Because the KIS handler is stateless, `MyPnL%` is `-` and packets lacking
     intraday range display `---` for `Low~High`.
2. **Order Notifications & Executions (`H0STCNI0`, `H0GSCNI0`)**:
   - Parses accepted, modified, cancelled, filled, and rejected order notices.
   - Deduplicates identical retransmissions in memory (up to 1,000 recent
     events keyed by TR ID, order number, symbol, time, status, fill quantity,
     and fill price) while preserving distinct partial fills.
   - Masks order numbers via `domain.order_formatting.mask_order_id()` and
     redacts sensitive payload fields before logging at `INFO`.
   - Emits alerts via `infrastructure.display.add_alert()`, sends Telegram fill
     notifications via the injected sender, and schedules non-blocking
     `sync_open_orders()` refreshes on a single background worker.
3. **System Messages**:
   - Handles keepalive `PINGPONG` messages using system log timestamps.

## Dependencies
- `infrastructure.event_pipe`: Streams viewer logs and web broadcasts.
- `infrastructure.display`: Publishes terminal/viewer alerts and order state.
- Injected notification sender: Delivers Telegram order-fill alerts.
