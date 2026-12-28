# Toss WebSocket Event Handler (`src/infrastructure/toss/ws/event_handler.py`)

Processes Toss `personal:order` WebSocket message frames asynchronously so the
WebSocket receive loop never blocks for 2+ seconds (which triggers Toss server
backpressure disconnection).

## Responsibilities

- Queue incoming `personal:order` frames onto a bounded worker queue
  (`TossWSEventWorker`) and coalesce `trade:*` frames by topic on a separate
  `TossWSTradeWorker` so high market-data bursts never backpressure LOSSLESS
  order events.
- Parse `personal:order` payloads while tolerating unknown enum codes and
  redacting `orderId` / omitting `accountSeq` in logs.
- Suppress duplicate order events using a bounded `OrderedDict` while keeping
  distinct partial fills (`filledQuantity` changes).
- Publish dashboard alerts (`add_alert`), HTML-escaped Telegram notifications
  (injected via composition root), immediate dashboard removal on terminal
  events (`FILL`, `CANCELED`, `REJECTED`, `REPLACED`), and coalesced async
  open-order refreshes via an injected `open_order_sync` callback.
- Normalize amount-based / fractional market buy fills (and `PARTIAL_FILL`
  frames whose `order.status` is already `FILLED`) to `FILL` (`EXE`) with
  actual filled quantity, execution price, and filled notional amount
  (`Qty: <filled> @ $<price> ($<amount>)`) instead of misleading `PARTIAL`
  fractions.
- When an `order_event_recorder` is injected, record cumulative execution
  updates into `strategy_history.json` and tag logs, alerts, and Telegram
  notifications with `[<STRATEGY>]` or `[MANUAL]`.
- Log intermediate `CANCELING` / `REPLACING` frames without sending redundant
  Telegram messages.
