# Telegram Bot (`src/interfaces/telegram/bot.py`)

Manages Telegram bot initialization, handler registration, and the background
`asyncio` polling loop.

## Core Logic

1. **Credential Loading**: Calls the injected `credentials_loader` (backed by
   `~/KIS_config/telegram.txt`) to load the bot token and authorized `chat_id`.
2. **Dedicated Event Loop**: Runs `python-telegram-bot` polling on its own
   background thread with an explicit `asyncio.new_event_loop()`.
3. **Handler Registration**:
   - Registers the fail-closed chat authorization guard (`group=-2`) from
     `guards.py`.
   - Registers system lifecycle commands (`system.py`) with the active runtime
     guide assembled via `build_runtime_on_guide()`.
   - Registers `portfolio.py`, `gsheet.py`, `strategy.py`, `rebalancing.py`,
     `memo.py`, and `daily_report.py` handlers using composition-injected
     dependencies.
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

### `shutdown_telegram(message=...)`
Sends a final best-effort shutdown notification before process exit.

## Configuration (`telegram.txt`)

```text
bot_token,chat_id
```
