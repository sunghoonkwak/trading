# Telegram Portfolio (`src/interfaces/telegram/portfolio.py`)

Handles interactive portfolio inspection, Google Sheets cache refresh,
target-weight analysis, and open-order listing commands in Telegram.

`src/main.py` (via `src/runtime_wiring.py`) injects
`PortfolioCommandDependencies` into `PortfolioCommandHandler`, keeping this
interface decoupled from concrete infrastructure adapters.

## Commands

| Command | Description |
| --- | --- |
| `/portfolio` | Interactive portfolio summary with inline ticker buttons and text lookup |
| `/gsheet` | Refresh the in-memory Google Sheets portfolio cache without querying brokers |
| `/portfolio_weight` | Show target-weight vs. current-weight differences and Fear & Greed cash target |
| `/placed_orders` | List active KIS (US/KR) and Toss open orders grouped by broker and ticker |

## Key Components

- **`PortfolioCommandHandler.cmd_portfolio`**: Fetches full-scope portfolio
  data (`scope="all"`), renders the summary, and presents an inline ticker
  keyboard built from `build_ticker_keyboard()`.
- **Formatter Delegation (`portfolio_formatter.py`)**: Delegates HTML rendering
  (`format_portfolio_summary`, `format_weight_diffs`, `format_ticker_detail`,
  `format_ticker_not_in_portfolio`, `format_placed_orders`) to
  `src/interfaces/telegram/portfolio_formatter.py`.
- **`cmd_gsheet`**: Refreshes only the cached Google Sheets source and returns
  the count/warning summary.
- **`timeout_handler`**: Expires idle `/portfolio` conversations after 60
  seconds via `expire_conversation_message()`.

## Technical Notes

- **F&G Index**: Uses the injected 10-minute-cached Fear & Greed callable.
- **Group Handling**: Merges constituent holdings into their main group ticker
  when computing current weights.
- **GSheet Caching**: Portfolio totals are recalculated per request while only
  the slow Google Sheets read is cached in memory.
- **Exception Resilience**: Handlers reply with user-facing errors and return
  `ConversationHandler.END` (or preserve safe state) to avoid wedged sessions.
- **Network Retries**: `wrap_reply` / `wrap_edit` retry up to 2 times (1s
  delay) on `TimedOut` / `NetworkError`.
