# Telegram Guards (`src/interfaces/telegram/guards.py`)

Shared Telegram transport guards with no dependencies on other Telegram command
modules.

## Responsibilities

- Fail-closed chat authorization (`block_unauthorized_chat`,
  `register_chat_authorization_handler`) registered at handler group `-2`.
- Pending confirmation state helpers (`mark_runtime_confirmation_pending`,
  `clear_runtime_confirmation_pending`, `is_runtime_confirmation_pending`,
  `get_pending_confirmation_warning`) shared by `/gsheet`, `/strategy`,
  `/rebalance`, and `/system_off`.
