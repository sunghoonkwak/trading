# KIS/Toss Real-Time Trading System

A Python 3.11+ automated trading and portfolio-monitoring system built on the
Korea Investment Securities (KIS) and Toss Invest APIs. Inside a Docker
container, it runs KIS REST/WebSocket adapters, Toss REST/WebSocket adapters,
multi-broker strategy execution, a background scheduler, a Telegram control
bot, and a FastAPI web dashboard.

This project is designed for personal live trading. Before enabling live
automation or changing strategy settings, always validate with paper trading
or small position sizes.

## Overview

- KIS REST authentication, balance inquiry, open-order inquiry/cancellation,
  and domestic/overseas order execution
- KIS WebSocket order/execution notifications and optional market-quote stream
- Toss Invest OAuth2 token management, REST portfolio/buying-power/quote/order
  APIs, and WebSocket order/trade streams (`personal:order`, `trade:us`,
  `trade:kr`)
- Multi-broker strategy execution configured per broker under
  `strategy_brokers` (`kis` / `toss`)
- RAOEO, Value Averaging (VA), and Rebalancing strategy calculation and order
  execution
- Daily portfolio and strategy reports delivered via Telegram
- Periodic US-session rebalancing checks with automatic holiday and early-close
  window adjustments
- FastAPI web dashboard for real-time quotes, events, open orders, memos, and
  per-ticker holdings
- Optional Google Sheets portfolio merging
- RAOEO single and batch backtesting tools under `scripts/backtest/raoeo/`

## Operating Principles

The trading runtime is Docker-only. `src/main.py` checks `ENV_MODE=docker` and
refuses to start directly on the host to prevent conflicts with the managed
container.

Use the repository virtual environment for host-side tests and scripts:

```bash
venv/bin/python
venv/bin/pytest
```

### Code Quality Checks

The minimum supported Python version for runtime and development is Python 3.11
(used in Docker and CI).

After installing development dependencies, run Ruff, mypy, pytest/coverage, and
`pip-audit`:

```bash
venv/bin/pip install -r requirements-dev.txt
venv/bin/ruff check src tests
venv/bin/mypy
venv/bin/pytest --cov=src --cov-report=term-missing tests
venv/bin/pip-audit -r requirements.txt
```

- **Ruff** checks syntax errors, lint rules, and import ordering.
- **mypy** type-checks application code configured in `pyproject.toml`.
- **pytest** verifies behavior and reports line coverage (CI requires >= 60%).
- **pip-audit** checks runtime dependencies in `requirements.txt` for known
  vulnerabilities.
- Mutation scores from `mutmut` are diagnostic only and do not gate CI.

Apply safe Ruff auto-fixes (always review the diff and re-run tests afterward):

```bash
venv/bin/ruff check src tests --fix
```

Private runtime configuration and secrets live outside the repository in
`~/KIS_config`. The `templates/` directory contains sample files only.

## Project Structure

```text
trading/
├── src/
│   ├── main.py                  # Docker runtime entry point and lifecycle
│   ├── runtime_wiring.py        # Composition-root wiring (imported only by main.py)
│   ├── interfaces/              # Telegram, scheduler, and FastAPI web adapters
│   ├── application/             # Portfolio, strategy, order, runtime use cases & ports
│   ├── domain/                  # Strategy rules, portfolio math, order formatting, symbols
│   └── infrastructure/          # KIS, Toss, GSheet, config, state, logging, market adapters
├── docs/                        # Architecture, specs, plans, guides, API references
├── templates/                   # Sample runtime configuration files
├── scripts/
│   ├── generate_credentials.py  # Encrypted KIS/Toss credential generator
│   ├── validate_config.py       # Strategy configuration validator
│   └── backtest/raoeo/          # RAOEO backtesting scripts and analysis reports
├── tests/                       # Layered pytest suite and architecture boundary checks
├── docker-compose.yml           # Docker runtime and test service definitions
├── Dockerfile                   # Python 3.11 runtime and test image
├── pyproject.toml               # Ruff, mypy, coverage, and mutmut settings
└── requirements.txt             # Runtime Python dependencies
```

## Configuration Files

The default configuration directory is `~/KIS_config`. Inside the container,
`HOME=/app`, so the application reads `/app/KIS_config`, mounted from the host
via `docker-compose.yml`:

```yaml
volumes:
  - ${HOME}/KIS_config:/app/KIS_config
```

Key files under `~/KIS_config`:

| File | Purpose | Notes |
| --- | --- | --- |
| `kis_devlp.yaml` | KIS account numbers, product code, endpoints | Based on `templates/kis_devlp.yaml`; `my_app`, `my_sec`, `my_htsid` are overwritten at runtime from `credentials.enc` |
| `credentials.enc` | Encrypted KIS app key/secret, HTS ID, and Toss client ID/secret | Generated with `scripts/generate_credentials.py`; decrypted with `password.txt` |
| `password.txt` | Encryption password for `credentials.enc` | Never commit |
| `telegram.txt` | Telegram bot token and authorized chat ID | Format: `token,chat_id` |
| `strategy_config.json` | Schema v2 `strategy_brokers` configuration (RAOEO, VA, Rebalancing) | Validate with `scripts/validate_config.py` |
| `portfolio_weights.json` | Target portfolio weights and asset groups | Used by `/portfolio_weight` and target calculations |
| `service-account.json` | Google Sheets service account credentials | Optional |
| `memo.json` | Telegram/web memo store | Created on demand |
| `portfolio.json` | Latest full-scope portfolio snapshot cache | Generated at runtime |
| `strategy_history.json` | Per-date, per-broker strategy execution history | Generated at runtime |
| `TOSSYYYYMMDD_HHMMSS.json` | Toss OAuth2 access token cache | Generated at runtime |

KIS authentication loads `kis_devlp.yaml` and overrides `my_app`, `my_sec`, and
`my_htsid` with decrypted values from `credentials.enc`. To enable Toss API
calls, `credentials.enc` must contain all 5 comma-separated fields (KIS app
key, KIS app secret, KIS HTS ID, Toss client ID, Toss client secret).

## Quick Start

1. Create the private configuration directory:

```bash
mkdir -p ~/KIS_config
```

2. Copy sample templates into `~/KIS_config` and edit them for your accounts:

```bash
cp templates/kis_devlp.yaml ~/KIS_config/kis_devlp.yaml
cp templates/strategy_config.json ~/KIS_config/strategy_config.json
cp templates/portfolio_weights.json ~/KIS_config/portfolio_weights.json
```

3. Generate `credentials.enc` and `password.txt` using the interactive setup
   script, and create `~/KIS_config/telegram.txt` (`token,chat_id`):

```bash
venv/bin/python scripts/generate_credentials.py
```

   The script prompts (with hidden input) for the encryption password, KIS app
   key/secret/HTS ID, and Toss client ID/secret, then writes both
   `~/KIS_config/password.txt` and `~/KIS_config/credentials.enc`. Toss access
   tokens are issued when the trading runtime starts via `/system_on`.

4. Validate the strategy configuration:

```bash
venv/bin/python scripts/validate_config.py
```

5. Build and start the Docker container:

```bash
docker compose up -d --build
docker logs -f my-trading-bot
```

6. Open the web dashboard and start the trading runtime:

   On container boot, only the Telegram bot and web dashboard control plane
   start; the trading runtime begins **OFF**. Send `/system_on` in Telegram to
   initialize GSheet cache, KIS REST/WS, Toss REST/WS, open-order sync, and the
   scheduler. Send `/system_off` to stop trading services while keeping
   Telegram and the web dashboard available.

   Without local TLS certificates, the web dashboard serves HTTP:

```text
http://localhost:8080
```

   If `src/interfaces/web/certs/cert.pem` and `src/interfaces/web/certs/key.pem`
   are present (mounted or placed locally; excluded from git and Docker build
   context), it serves HTTPS:

```text
https://localhost:8080
```

## Startup Sequence

`src/main.py` separates container boot (control plane) from trading runtime
activation.

On container startup:

1. Configure logging, enforce `ENV_MODE=docker`, and acquire the process lock
2. Initialize the Telegram bot (fail-fast: container exits if Telegram fails)
3. Start the FastAPI web dashboard control plane
4. Wait with the trading runtime in the **OFF** state

On Telegram `/system_on`:

1. Warm the Google Sheets portfolio cache
2. Initialize KIS REST/WebSocket authentication, worker thread, and event pipe
3. Ensure the daily Toss OAuth2 access token and start Toss WebSocket (when
   `TOSS_ENABLE_WS` is enabled)
4. Synchronize KIS and Toss open orders
5. Start the background scheduler and mark the trading runtime **ON**

If any step during `/system_on` fails, the runtime fails closed: started
dependencies are rolled back, the trading runtime remains **OFF**, and a
best-effort Telegram failure alert is sent while the Telegram and web control
plane stay up for inspection or retry.

## Runtime Feature Flags

Configured in `docker-compose.yml` under `trading-bot.environment`:

| Environment Variable | Default | Effect |
| --- | --- | --- |
| `KIS_ENABLE_REST_API` | `true` | Enable KIS REST authentication, balance, price, and order APIs |
| `KIS_ENABLE_DOMESTIC` | `false` | Include KIS domestic (KRX) balance and WebSocket quote subscriptions |
| `TOSS_ENABLE_WS` | `true` | Enable Toss WebSocket (`personal:order`, `trade:us`, `trade:kr`) |
| `KIS_ENABLE_MARKET_WS` | `false` (auto-enabled when `TOSS_ENABLE_WS=false`) | Enable KIS market-quote WebSocket subscriptions; KIS order notifications remain active regardless |
| `TOSS_ENABLE_BUY_WARNING_GUARD` | `false` | Check `GET /api/v1/stocks/{symbol}/warnings` before Toss `BUY` orders and block liquidation/overheated/warning/VI stocks (fail-closed on lookup failure) |
| `WEB_ENABLE_ORDER_CANCEL` | `false` | Allow open-order cancellation from the web dashboard |
| `WEB_ENABLE_MANUAL_REPORT_TRIGGERS` | `false` | Allow manual portfolio report and strategy execution triggers from the web dashboard |

## Web Dashboard

The web server runs on FastAPI + Uvicorn on port `8080`.

Key endpoints:

- `/ws`: Real-time event stream (`MKT`, `ORD`, `SYS`, `LOG`) and `sync_orders`
  client action
- `/api/config`: Dashboard feature flags and current trading runtime state
- `/api/quotes`: Quote-board ticker metadata and initial Toss quote snapshots
- `/api/holdings/{ticker}`: Per-account holdings detail for a ticker
- `/api/memos`: Saved memos grouped by date
- `/api/memos/delete`: Delete a memo entry (requires runtime ON; uses shared
  memo file lock)
- `/api/orders/{order_id}/cancel`: Cancel an open order (gated by
  `WEB_ENABLE_ORDER_CANCEL`)
- `/api/trigger/portfolio`: Trigger the portfolio report job (gated by
  `WEB_ENABLE_MANUAL_REPORT_TRIGGERS`)
- `/api/trigger/order`: Trigger live strategy execution
  (`run_suite(execute=True)`, gated by `WEB_ENABLE_MANUAL_REPORT_TRIGGERS`)

High-impact control endpoints remain disabled by default. Enable them in
`docker-compose.yml` only when needed.

## Telegram Commands

The Telegram bot runs in polling mode using `~/KIS_config/telegram.txt`. A
fail-closed chat-ID guard rejects all updates from any chat other than the
configured `chat_id`.

| Command | Availability | Description |
| --- | --- | --- |
| `/system_on` | Always | Start the trading runtime (GSheet, KIS, Toss, order sync, scheduler) |
| `/system_off` | Always | Stop the trading runtime (blocked while a confirmation prompt is active) |
| `/system_status` | Always | Show runtime ON/OFF state and available commands |
| `/memo` | Always | View memos saved in the last 7 days |
| `/portfolio` | Runtime ON | View portfolio summary and interactive per-ticker details |
| `/gsheet` | Runtime ON | Refresh the cached Google Sheets portfolio snapshot |
| `/portfolio_weight` | Runtime ON | Compare current weights against target weights |
| `/placed_orders` | Runtime ON | List active KIS and Toss open orders |
| `/strategy` | Runtime ON | Preview and confirm RAOEO & VA strategy orders (including manual `cash_ticker` funding) |
| `/clear_strategy_history [date]` | Runtime ON | Clear strategy execution history for a date (YYYYMMDD or YYYY-MM-DD) |
| `/rebalance` | Runtime ON | Preview and confirm Rebalancing strategy orders |
| `/daily_report [YYYYMMDD]` | Runtime ON | View an archived daily portfolio report |

Any non-command plain text message from the authorized chat is saved to
`memo.json`.

## Scheduler

The scheduler runs in `Asia/Seoul` (KST):

| Job | Time / Cadence | Behavior |
| --- | --- | --- |
| Daily portfolio report | Daily 07:00 KST | Skips Sunday; on Monday re-sends the latest archived report instead of fetching live data |
| Daily order/strategy report | KST equivalent of 07:00 US/Eastern | Executes RAOEO and VA (`execute=True`) and sends the Telegram report |
| Periodic rebalancing | Every 5 minutes | Runs on US trading days inside the ET window from Toss `GET /api/v1/market-calendar/US` (open +10m to close -20m: `09:40–15:40 ET` normally, `09:40–12:40 ET` on 13:00 ET early-close days; skips holidays; falls back to NYSE calendar + `09:40–15:40 ET` on API error) |
| DST reschedule check | Daily 00:05 KST | Re-registers the daily order report time whenever the US/Eastern-to-KST offset shifts |

Archived reports and portfolio snapshots are stored under
`~/KIS_config/portfolio_history/`.

## Strategies

### RAOEO

Calculates buy/sell orders from the per-ticker `phase` list under
`strategy_brokers.<broker>.strategies.raoeo.targets` in `strategy_config.json`.
Supports `normal`, `average`, and `filling` buy rules combined with `LOC` and
`Limit` sell rules.

Set `"enabled": {"buy": false, "sell": true}` (or a boolean) on a target to
pause buy or sell generation across all phases; omitted flags default to
`true`.

When a broker defines `cash_ticker` and orderable USD is lower than the total
RAOEO buy budget, `calculate_cash_funding_order()` proposes a `Limit` sell of
`cash_ticker` at 99% of its current price for the exact whole-share quantity
needed to cover the shortfall. If the account holds fewer shares than required,
cash funding is **rejected outright** (returns `None` with an error rather than
clamping to the partial holding). This cash-funding workflow runs **only** in
the manual Telegram `/strategy` confirmation flow, not in scheduled or
web-triggered execution.

### Value Averaging

Calculates buy/sell orders from the gap between the target value path and the
current position value, tracking day counts and execution outcomes in
`strategy_history.json` (dry-run previews do not mutate history).

### Rebalancing

Compares current holdings against target weights and generates orders once
drift exceeds `rebalance_threshold`, reserving cash required by other active
strategies.

## Data Flow

Portfolio data is fetched and merged by scope across KIS, Toss, and Google
Sheets:

- `scope="all"` combines KIS, Google Sheets, and Toss for full-asset views; if
  Toss fails, Google Sheets `"토스"` rows are retained as a fallback. Full-scope
  snapshots are persisted to `portfolio.json`.
- Strategy execution runs each enabled broker under `strategy_brokers`
  sequentially using its isolated `kis` or `toss` scope without overwriting
  `portfolio.json`.

Real-time quotes and market prices:

- Live dashboard quotes are streamed by Toss WebSocket (`TossQuoteTracker`,
  served via `/api/quotes` and `"MKT"` WebSocket events) or by KIS market
  WebSocket when `KIS_ENABLE_MARKET_WS=true`.
- Portfolio and strategy price lookups query Toss batch quotes (`get_prices`)
  first and fall back to KIS REST pricing for missing tickers.

## Testing and Verification

Run the host test suite with coverage:

```bash
venv/bin/pytest --cov=src --cov-report=term-missing tests
```

Run Hypothesis property tests for RAOEO:

```bash
venv/bin/pytest tests/domain/test_raoeo_properties.py
```

Audit runtime dependencies:

```bash
venv/bin/pip-audit -r requirements.txt
```

Mutation testing (`mutmut`) is configured in `pyproject.toml` with
`source_paths = ["src/"]` and `do_not_mutate = ["src/infrastructure/kis/kis_api/*"]`,
covering all application-owned packages under `src/` (`domain`, `application`,
`infrastructure`, `interfaces`, `main.py`, `runtime_wiring.py`) while excluding
the isolated KIS vendor tree. Run a single-mutant smoke check first:

```bash
venv/bin/mutmut run --max-children 1 domain.strategy.raoeo.x_calculate_cash_funding_order__mutmut_1
venv/bin/mutmut results
```

Full mutation runs are diagnostic (not CI-blocking) and can take several hours;
`--max-children` limits concurrency rather than total mutants:

```bash
venv/bin/mutmut run --max-children 1
```

Run tests inside Docker:

```bash
docker compose run --rm --build test
```

Run the CI-equivalent Docker test image smoke test:

```bash
docker build --target test -t trading-bot:test .
docker run --rm --user 1000:1000 -e HOME=/app --entrypoint python trading-bot:test -m pytest tests
```

`.dockerignore` excludes local TLS certificates and private keys; mount them at
runtime for standalone HTTPS deployments.

Validate strategy configuration:

```bash
venv/bin/python scripts/validate_config.py
```

Run RAOEO single and batch backtests:

```bash
venv/bin/python scripts/backtest/raoeo/backtest_raoeo.py
venv/bin/python scripts/backtest/raoeo/batch_backtest.py
```

## Security Notes

- Never commit API keys, app secrets, HTS IDs, Toss client credentials, account
  numbers, Telegram tokens, Google service accounts, `credentials.enc`,
  `password.txt`, local TLS keys, or log files.
- Keep `WEB_ENABLE_ORDER_CANCEL` and `WEB_ENABLE_MANUAL_REPORT_TRIGGERS` set to
  `false` by default.
- After editing configuration or strategy rules, run
  `scripts/validate_config.py`, unit tests, and paper/small-size verification.
- Review `docker-compose.yml`, `templates/`, and
  `src/infrastructure/stock_configuration.json` before deploying to a new
  environment.

## Known Notes

- The minimum supported Python version is 3.11 across Docker, CI, and host
  `venv/`.
- Some KIS portfolio/price wrappers explicitly pass `env_dv="real"` as verified
  by regression tests; review those tests before changing real/paper switching
  policy.
- `templates/telegram.txt` is a format placeholder only; never store real
  tokens or chat IDs in the repository.
- There is no root `LICENSE` file.

## Disclaimer

This system is a personal automation tool for investment monitoring and order
execution. You are solely responsible for all trading outcomes and financial
gains or losses.
