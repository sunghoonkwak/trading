# Order Lifecycle Service (`src/application/order_lifecycle_service.py`)

Tracks strategy orders across their full broker lifecycle in
`strategy_history.json` and attributes incoming broker events to either a
recorded strategy (`RAOEO`, `VA`, `REBALANCING`, `CASH_FUNDING`) or a manual
order.

## Responsibilities

- Normalizes broker order IDs via `application.ports.order_normalization.normalize_broker_order_id`
  (stripping leading zero-padding variance for numeric KIS order numbers while
  preserving Toss opaque tokens verbatim).
- Matches WebSocket and REST order events against `broker_order_id` and
  `previous_broker_order_ids`, with fallback matching on KIS `OODER_NO`
  (original order number) for externally or internally modified/canceled orders.
- Records cumulative fill/cancel/reject metrics (Toss WS/REST and KIS REST) as
  well as deduplicated incremental fill slices with weighted average fill price
  calculation (KIS WS `H0STCNI0` / `H0GSCNI0`).
- Preserves monotonic execution status transitions and merges already-recorded
  lifecycle fields when `StrategyHistoryService` rewrites an entry.
- Supports linking replacement order IDs on modify (`link_replaced_order`) and
  periodic/startup REST reconciliation for unresolved orders (`reconcile_orders`).
- Exposes `track_submission(broker)` so `record_broker_event()` waits briefly
  (bounded) for an in-flight broker submission or order modification to persist
  its `broker_order_id` before falling back to `[MANUAL]`, eliminating
  WebSocket-before-REST attribution races.
