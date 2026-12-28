# Telegram System Commands (`src/interfaces/telegram/system.py`)

Provides Telegram runtime lifecycle commands and OFF-state command/callback
guards. `RuntimeController` is injected into `RuntimeCommandHandler` by the
composition root so handlers never depend on module-global runtime registries.
Shared chat authorization and confirmation-pending guards live in `guards.py`.

## Core Logic

1. **Initial Control Plane (OFF State)**: When the Docker container boots, the
   Telegram bot and web dashboard control plane start while the trading runtime
   is **OFF**. `get_initial_control_guide()` lists `/system_on`,
   `/system_status`, and `/memo - View recent memos (1 week)`.
2. **Active Runtime Guide (ON State)**: After `/system_on` succeeds,
   `get_runtime_on_guide()` presents `/system_off`, `/system_status`, and all
   active portfolio, strategy, rebalancing, daily report, and memo commands.
3. **Chat Authorization & OFF-State Guards**:
   - `register_chat_authorization_handler()` installs a `group=-2` fail-closed
     guard rejecting any update outside the configured `chat_id`.
   - `block_runtime_commands_when_off()` and
     `block_runtime_callbacks_when_off()` (`group=-1`) block runtime-dependent
     commands (case-insensitively) and callbacks (`port_`, `gsheet_`, `strategy_`, `reb_`,
     `clear_strategy_history_`) while the trading runtime is OFF.
   - Pending confirmation state records an expiration timestamp
     (`DEFAULT_CONFIRMATION_TIMEOUT_SECONDS = 60.0`) so abandoned prompts
     expire automatically instead of permanently blocking `/system_off`.

## Commands

- `/system_on`: Starts the trading runtime (GSheet cache, KIS, Toss REST/WS,
  open-order sync, and scheduler; the web dashboard control plane is already
  running).
- `/system_off`: Stops the trading runtime while keeping Telegram and the web
  control plane alive.
- `/system_status`: Reports whether the trading runtime is `ON` or `OFF` with
  the matching command guide.
