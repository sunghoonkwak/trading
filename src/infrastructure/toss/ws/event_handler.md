# Toss WebSocket Event Handler (`src/infrastructure/toss/ws/event_handler.py`)

Processes Toss `personal:order` WebSocket message frames asynchronously so the
WebSocket receive loop never blocks for 2+ seconds (which triggers Toss server
backpressure disconnection).

## Responsibilities

- Queue incoming frames onto a bounded worker queue (`TossWSEventWorker`) from
  `handle_frame()`.
- Parse `personal:order` payloads while tolerating unknown enum codes and
  redacting `orderId` / omitting `accountSeq` in logs.
- Suppress duplicate order events using a bounded `OrderedDict` while keeping
  distinct partial fills (`filledQuantity` changes).
- Publish dashboard alerts (`add_alert`), HTML-escaped Telegram notifications
  (injected via composition root), immediate dashboard removal on terminal
  events (`FILL`, `CANCELED`, `REJECTED`, `REPLACED`), and coalesced async
  `sync_open_orders()` refreshes.
- Log intermediate `CANCELING` / `REPLACING` frames without sending redundant
  Telegram messages.
