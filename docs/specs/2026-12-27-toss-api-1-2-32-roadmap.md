# Toss Open API 1.2.32 / AsyncAPI 1.2.3 Improvement Roadmap

- **Date**: 2026-12-27
- **Baseline Revisions**: `ee8ce9f` (OpenAPI 1.2.32 / AsyncAPI 1.2.3 sync), `84ce0f4` (`infrastructure.toss.rest` package refactor)
- **References**:
  - `docs/reference/toss-openapi.json` (REST OpenAPI 3.1.0, v1.2.32)
  - `docs/reference/toss-asyncapi.json` (WebSocket AsyncAPI 3.0.0, v1.2.3)
  - `docs/architecture.md` (layered architecture dependency rules)

---

## 1. Current Project Baseline (Context Handoff)

This project is a **KIS + Toss Invest multi-broker rule-based automated trading system (RAOEO, Value Averaging, Rebalancing) with unified portfolio/daily reporting and real-time Web/Telegram monitoring**.

Current Toss integration layout:

- **Root (`src/infrastructure/toss/`)**:
  - `auth.py`: OAuth2 Client Credentials token issuance, file cache, and expiration refresh
  - `client.py`: `request_json()`, `get_result()`, `post_json_result()` (HTTP 429 retry, single automatic token refresh retry on HTTP 401 `expired-token`/`token-revoked`, masked sensitive logging, failure notification hook)
  - `rate_limit.py`: Per-group token buckets (1.2.32 groups and default TPS, global `min_request_interval = 0.0` default, plus `ORDER_INFO` 3 TPS cap during 09:00–09:10 KST peak window)
  - `account_cache.py`: Process-wide `accountSeq` cache
  - `broker.py`, `portfolio.py`: Application-facing broker and portfolio facades
- **REST Wrappers (`src/infrastructure/toss/rest/`)**:
  - `account.py`: `get_accounts`, `get_holdings`, `get_transactions`
  - `market_data.py`: `get_prices`, `get_orderbook`, `get_trades`, `get_price_limit`, `get_candles`
  - `market_info.py`: `get_exchange_rate`, `get_kr_market_calendar`, `get_us_market_calendar`, `get_market_indicator_*`
  - `stocks.py`: `list_stocks`, `get_stock_*`, `get_rankings`, `get_investor_trading_rankings`, `get_sectors`, `get_sector_*`
  - `orders.py`: `create_order`, `modify_order`, `cancel_order`, `get_order`, `get_orders`, `get_buying_power`, `get_sellable_quantity`, `get_commissions`, `*_conditional_order*`
- **WebSocket (`src/infrastructure/toss/ws/`)**: `client.py` (TLS connection, 60s `PING`, full-replace subscriptions, proactive and 401/`auth-revoked` token-refresh reconnect, post-reconnect open-order resync), `event_handler.py` (separate LOSSLESS order worker and coalescing trade worker), `quote_tracker.py` (`trade:us`/`trade:kr` real-time last price + daily-candle change and intraday low~high + `portfolio.json` PnL% + initial snapshot warm-up) — Phases 1 & 2 complete (controlled via `TOSS_ENABLE_WS` / `KIS_ENABLE_MARKET_WS`).

### Architectural Constraints

- Dependency direction: `interfaces -> application -> domain / application.ports <- infrastructure`, with composition root in `src/main.py` and `src/runtime_wiring.py`.
- `infrastructure` must not import `interfaces` directly (enforced by `tests/architecture/test_boundaries.py`); inject notification and broadcast callbacks from the composition root.
- Do not introduce compatibility forwarding shim modules.
- Runtime execution is Docker-only; host verification uses `venv/bin/ruff check src tests`, `venv/bin/mypy`, and `venv/bin/pytest tests`.

---

## 2. Prioritized Feature Adoption Tracks

### P1 (Top Priority). Toss Real-Time WebSocket Integration (`wss://openapi-ws.tossinvest.com/ws/v1`)

#### Why It Helps This Project
Previously, KIS provided real-time fill alerts, automatic open-order sync, live quotes, and web dashboard event streaming via WebSocket (`src/infrastructure/kis/ws_manager.py`, `event_handler.py`), while **Toss relied solely on REST polling**. Adding Toss WebSocket brings operational parity across both brokers and reduces REST polling latency and load.

#### AsyncAPI Channels
1. **`personal:order` (LOSSLESS, highest priority)**
   - Subscription target: `accountSeq` (e.g., `{"type": "personal:order", "codes": ["1"]}`)
   - Impact:
     - Immediate Telegram alerts for Toss RAOEO/VA/Rebalancing order acceptance, partial/full fills, cancellations, and rejections
     - Automatic `infrastructure.order_admin.sync_open_orders()` trigger on order state changes to keep web open orders fresh
     - Manual orders placed in the Toss app also reflect immediately on the dashboard
2. **`trade:us` / `trade:kr` (LOSSY, Phase 2)**
   - Subscription target: Held and strategy target stock symbols
   - Impact:
     - Streams real-time trades to `TossQuoteTracker` and the web Quotes panel
     - Provides a redundant quote stream if KIS overseas market WebSocket is unavailable or disabled
3. **`personal:conditional-order` (LOSSLESS, optional)**
   - Can be added on the same connection when conditional orders are wired into live strategies

#### Spec Constraints (`docs/reference/toss-asyncapi.json`)
- **Auth**: Handshake header `Authorization: Bearer {access_token}` (same token and IP allowlist as REST)
- **Subscription Model**: **Declarative full-replace** — each JSON array replaces the entire subscription set (`[]` unsubscribes all). Remove items returned in `subscriptions.rejected[]` before re-declaring to prevent infinite rejection loops.
- **Keepalive**: Server disconnects after **180 seconds without client frames** (server pushes do not reset the timer) -> send text frame `PING` every **60 seconds** (expects `{"type": "pong"}`).
- **Limits**: Max **2 concurrent connections** per account, **100 subscriptions** per connection (total `codes`), declaration rate **5/sec**.
- **Failure & Reconnect Recovery**:
  - Reissue token and reconnect on `auth-revoked` (proactive refresh before `expires_at` recommended)
  - Missed events during `server-shutdown` or network drops are **not replayed**, so immediately resync via `GET /api/v1/orders` (`OPEN`/`CLOSED`)
  - Although `personal:order` is LOSSLESS, blocking client reads for >= 2s causes server disconnect; offload heavy REST sync and Telegram alerts to dedicated worker queues/threads

#### Placement
- `src/infrastructure/toss/ws/client.py`: Connection lifecycle, `PING` loop, full-replace subscriptions, reconnect backoff
- `src/infrastructure/toss/ws/event_handler.py`: `personal:order` / `trade:*` frame parsing, deduplication, injected callbacks (Telegram alerts, `sync_open_orders`, quote tracker/dashboard broadcast)
- `src/main.py` / `src/runtime_wiring.py`: Start on `/system_on`, stop cleanly on `/system_off`

---

### P2 (High Utility). Cashflow, Dividend, and Fill Reconciliation via `GET /api/v1/transactions`

#### Why It Helps This Project
`src/infrastructure/toss/rest/account.py` exposes `get_transactions()` with cursor-paginated KR/US records covering `BUY`/`SELL`, `DIVIDEND`, `INTEREST`, `EXCHANGE_IN`/`EXCHANGE_OUT`, `DEPOSIT`/`WITHDRAWAL`, `FEE`, and security transfers.

#### Candidate Applications
1. **Daily / Weekly / Monthly Telegram Report Extensions**
   - Current daily portfolio reports (`src/interfaces/scheduler/portfolio_runner.py`, `src/interfaces/telegram/portfolio_formatter.py`) focus on point-in-time valuation snapshots.
   - Aggregating `DIVIDEND`, `INTEREST`, and `FEE` entries can summarize recent dividends, interest, and realized commissions/taxes (`commission`, `tax`, `netAmount`).
2. **Strategy History (`strategy_history.json`) vs. Actual Fill/Settlement Audit**
   - Compare `BUY`/`SELL` `filledPrice`, `quantity`, and `settled` against `strategy_history.json` to spot missed fills, partial fills, and slippage.
3. **Reduced Manual Google Sheets Entry**
   - Replace manual Toss dividend, FX, and cash-transfer logging with API queries.

#### Spec Caveats (`docs/reference/toss-openapi.json`)
- `from`/`to` filter by **settlement date (`settlementDate`, KST)** rather than order or execution date (e.g., a 9/29 buy settling on 10/1 is excluded by `to=2026-09-30`).
- Cancelled entries (`isCancellation=true`) appear **without the original transaction** while keeping the original `transactionType`; adjust signs or handle cancellations explicitly when aggregating.
- Unsettled entries appear before settled ones, and a page with fewer items than `limit` may still have `hasNext=true`; always paginate until `hasNext` is false using `nextCursor`.

---

### P3 (Operational Hardening). Market Calendar, Pre-Trade Guard, and Client Improvements (Items 1–3 Complete, Item 4 Deferred)

1. **[Done] US/KR Market Calendar Integration (`rest/market_info.py`)**
   - `src/infrastructure/market_signals.py` (`get_us_rebalancing_window()`) caches `get_us_market_calendar()` once per day to reflect holidays and **US early closes (13:00 ET close -> 09:40–12:40 ET)**; `src/interfaces/scheduler/order_runner.py` skips weekends and uses the dynamic window injected from `src/runtime_wiring.py`.
2. **[Done] Pre-Trade Buy Warning Guard (`GET /api/v1/stocks/{symbol}/warnings`)**
   - Added `get_stock_warnings()` wrapper in `src/infrastructure/toss/rest/stocks.py`.
   - Added optional `TOSS_ENABLE_BUY_WARNING_GUARD` guard in `src/infrastructure/toss/broker.py` (blocks liquidation, short-term overheated, investment warning/risk, and VI-triggered stocks before Toss `BUY` orders; fails closed on lookup error).
3. **[Done] Toss Infrastructure Hardening**
   - **[Done] Relaxed global 1s sleep (`src/infrastructure/toss/rate_limit.py`)**: Switched default `min_request_interval = 0.0`, added case-insensitive `X-RateLimit-Limit`/`Remaining`/`Reset` handling, fixed reset wait calculation, and enforced the 3 TPS peak cap for `ORDER_INFO` during 09:00–09:10 KST.
   - **[Done] Single automatic token refresh on `401 token-revoked` / `expired-token` (`src/infrastructure/toss/client.py`, `auth.py`, `src/main.py`)**: Added lock-protected `refresh_access_token()` (reusing concurrent refreshes) wired through `configure_token_refresher()`.
   - **[Done] Toss open-order pagination and order modification (`src/infrastructure/order_admin.py`, `src/interfaces/telegram/portfolio_formatter.py`)**: Added `hasNext`/`nextCursor` pagination in `_fetch_toss_open_orders()`, KR (quantity required) vs. US (quantity omitted) `modify_order()` routing, and `OPG`/`MOC` label formatting.
   - **[Done] Alphanumeric KRX symbol detection (`0101N0`, etc.)**: Introduced `src/domain/portfolio/symbols.py` (`is_krx_symbol`, `is_kr_asset`) and applied metadata-first + alphanumeric KRX detection across `portfolio_runner.py`, `portfolio_formatter.py`, `web/server.py`, `kis/event_handler.py`, `order_admin.py`, and `stocks.py`.
4. **[Deferred / Future] Conditional Orders (`rest/orders.py`) + `personal:conditional-order`**
   - Current RAOEO/VA/Rebalancing flows only need scheduled `Limit`/`LOC` orders; server-side OCO/OTO conditional orders can be adopted later (`expireDate` up to 1 year; handle `409` concurrency conflicts on modify/cancel).

---

### P4 (Deferred / Future). Sector APIs and Investor Net-Buy/Sell Rankings

- Scope: `get_sectors`, `get_sector_*`, and `get_investor_trading_rankings` in `src/infrastructure/toss/rest/stocks.py`.
- Rationale: Not required for current fixed-target rule-based strategies (RAOEO/VA/Rebalancing) and portfolio tracking.
- Future triggers: Morning Telegram market briefings or sector-rotation/momentum strategies (wrappers are already ready).

---

## 3. Recommended Work Tracks

1. [x] **Track A (Real-Time Streams — Phase 1 `personal:order` + Phase 2 `trade:us`/`trade:kr`)** Complete: Implemented `src/infrastructure/toss/ws/` (`client.py`, `event_handler.py`, `quote_tracker.py`), order alerts, open-order sync, Toss quote board (last price, daily change, intraday low~high, personal PnL%), KIS WS order-notice-only mode, in-place web Quotes DOM updates, and `/api/quotes` warm-up snapshots.
2. [ ] **Track B (Reporting / Settlement)**: `get_transactions()`-based Toss dividend, interest, fee, and fill summary service plus Telegram/daily report extensions.
3. [x] **Track C (Stability / Performance)** Complete: `rate_limit.py` interval tuning, `client.py` `401` auto-refresh, `order_admin.py` Toss pagination/modify/`OPG`, `get_us_market_calendar()` rebalancing window integration, `get_stock_warnings()` buy warning guard, and alphanumeric KRX symbol classification.
