# Telegram Bot (`src/interfaces/telegram/bot.py`)

Manages Telegram bot initialization, handler registration, daily report lookup,
and the background `asyncio` polling loop.

## Core Logic

1. **Credential Loading**: Calls the injected `credentials_loader` (backed by
   `~/KIS_config/telegram.txt`) to load the bot token and authorized `chat_id`.
2. **Dedicated Event Loop**: Runs `python-telegram-bot` polling on its own
   background thread with an explicit `asyncio.new_event_loop()`.
3. **Handler Registration**:
   - Registers the fail-closed chat authorization guard (`group=-2`) rejecting
     any update whose `effective_chat.id` does not match `chat_id`.
   - Registers system lifecycle commands and OFF-state command/callback guards
     (`group=-1`).
   - Registers portfolio, strategy, rebalancing, memo, and `/daily_report`
     handlers using composition-injected dependencies (including `history_dir`
     for `/daily_report`, validated via `parse_daily_report_date()` and
     path-traversal checks).
4. **Startup Announcement**: Sends an initialization message with a short
   8-character session UUID stating that the trading runtime is **OFF**, along
   with the initial control guide (`/system_on`, `/system_status`, `/memo`).

## Key Functions

### `initialize_telegram(...)`
Starts the Telegram bot polling thread with explicit dependencies from
`src/main.py` / `src/runtime_wiring.py`.

- **Output**: `bool` (`True` on successful start or if already initialized).
- **Idempotency**: Guarded by `_init_lock` and `_is_initialized`, marked only
  after credentials load and the polling thread starts.

### `cmd_daily_report(update, context, *, history_dir=None)`
Reads an archived `report_<YYYYMMDD>.txt` strictly inside the injected
`history_dir` (validating `YYYYMMDD` or `YYYY-MM-DD` dates via
`parse_daily_report_date()` and defaulting to the newest archive when omitted).

### `shutdown_telegram(message=...)`
Sends a final best-effort shutdown notification before process exit.

## Configuration (`telegram.txt`)

```text
bot_token,chat_id
```
