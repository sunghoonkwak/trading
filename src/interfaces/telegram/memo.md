# Telegram Memo (`src/interfaces/telegram/memo.py`)

Saves plain-text (non-command) Telegram messages to `memo.json` and exposes
`/memo` to view entries from the last 7 days.

`MemoStore` (including its persistence callbacks, alert hook, and shared
`lock` backed by `infrastructure.config.file_lock`) is injected into
`MemoCommandHandler` by the composition root so Telegram writes and web
`/api/memos/delete` requests serialize safely.

## Core Logic

- **Auto Save**: Persists any non-command text message under the current KST
  date (`YYYY-MM-DD`) with an `HH:MM:SS : <text>` prefix.
- **Weekly View**: `/memo` returns HTML-escaped entries grouped by date over
  the most recent 7 days.

## Commands

| Command | Description |
| --- | --- |
| `/memo` | View recent memos (1 week) |
| `{any plain text}` | Save as memo (replies with today's count and 7-day total) |

## Configuration (`memo.json`)

```json
{
  "2026-01-03": [
    "15:54:04 : Memo feature test",
    "16:03:09 : Follow up on order button"
  ]
}
```

## Response Format

- **Save**: `📝 Saved (today: 3, total: 5)` (`total` = last 7 days)
- **View**: Date-grouped bulleted HTML list
