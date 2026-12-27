# Telegram Utils (`src/interfaces/telegram/utils.py`)

Shared Telegram messaging wrappers, retry helpers, and thread-safe notification
dispatch separated from `bot.py` to avoid circular imports.

## Key Functions

- `set_telegram_bot(bot, chat_id, add_alert=None)`: Stores the active `Bot`
  instance, configured `chat_id`, optional alert callback, and captures the
  running `asyncio` event loop (`_main_loop`) for cross-thread notifications.
- `get_chat_id()`: Returns the configured chat ID.
- `wrap_reply(update, text, **kwargs)`: Sends a reply via
  `update.message.reply_text` (or callback message fallback), alerts the first
  line (up to 80 chars) through the injected `add_alert` callback, and retries
  up to `MAX_RETRIES = 2` times (`RETRY_DELAY = 1.0`s) on `TimedOut` /
  `NetworkError`.
- `wrap_edit(update, text, **kwargs)`: Edits an inline-keyboard callback
  message with the same alert and retry policy.
- `wrap_send(text, **kwargs)`: Sends a proactive message to the configured
  `chat_id` using the same alert and retry policy.
- `wrap_edit_message(chat_id, message_id, text, **kwargs)`: Edits a specific
  message by ID (used by timeout handlers without an active `Update`).
- `expire_conversation_message(message_id, text=...)`: Best-effort helper to
  mark an expired interactive prompt as timed out.
- `send_notification(text, parse_mode="HTML")`: Thread-safe synchronous sender
  safe to call from WebSocket or scheduler threads; dispatches onto `_main_loop`
  via `asyncio.run_coroutine_threadsafe` (or `asyncio.ensure_future` when
  already on `_main_loop`) with `MAX_RETRIES = 2`.

## Technical Notes

- HTML parse mode is preferred to avoid Markdown escaping collisions.
- `wrap_reply`, `wrap_edit`, `wrap_send`, and `wrap_edit_message` re-raise
  after exhausting retries; `send_notification` logs errors so background
  threads do not crash.
