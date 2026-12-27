# Order Admin (`src/infrastructure/order_admin.py`)

Application-owned runtime adapter for open-order retrieval, display
synchronization, and order cancellation/modification across KIS and Toss.

## Responsibilities

- `fetch_open_orders()`: fetches KIS open orders (overseas by default; domestic
  when `KIS_ENABLE_DOMESTIC=true`) and Toss `OPEN` orders (paginating via
  `hasNext`/`nextCursor`), merges them into a single `pandas.DataFrame` tagged
  with `_market` (`"US"`, `"KR"`, `"TOSS"`), and raises `OpenOrderFetchError`
  if all enabled brokers fail.
- `execute_manage_action(market, action_type, order_data, new_price=None)`:
  dispatches cancel (`"2"`) and limit-price correction (`"1"`) requests for
  Toss, KIS domestic, and KIS overseas orders while logging masked order IDs
  via `domain.order_formatting.mask_order_id()`.
- `sync_open_orders()`: updates `infrastructure.display` order state using each
  broker's original order timestamp (`ord_tmd` for KIS, `orderedAt` for Toss
  formatted as `HH:MM:SS`). Preserves existing display state on total fetch
  failure and clears the display only when a successful fetch returns zero open
  orders.
- Respects `KIS_ENABLE_REST_API=false` (skips KIS queries/actions while keeping
  Toss active) and `KIS_ENABLE_DOMESTIC=false` (skips KIS domestic orders).

## Market-Specific Behavior

- `_market="TOSS"`: Supports cancellation via `cancel_order()` and limit-price
  modification via `modify_order()` (passing remaining integer quantity for KRX
  assets via `is_kr_asset()`, and omitting quantity for US assets).
- `_market="KR"`: KIS domestic orders (`KIS_ENABLE_DOMESTIC=true` required),
  routed to KIS domestic revise/cancel endpoints.
- `_market="US"` (and other non-KR/non-TOSS values): KIS overseas orders,
  routed to KIS overseas revise/cancel endpoints.

## Import Boundary

KIS vendor auth/endpoint wrappers and Toss REST helpers are lazy-loaded at call
time. Web and Telegram interfaces interact with open-order operations only
through injected `OrderManagementService` / `OpenOrderReader` ports backed by
this module.
