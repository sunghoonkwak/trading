# Logger Management (`src/infrastructure/logger.py`)

Infrastructure adapter configuring process-wide Python logging, daily log
rotation, and startup log archiving.

## Core Logic

1. **Root Logger Setup**: Configures formatters and rotating file handlers on
   the root logger.
2. **Timed Rotation**: Uses `TimedRotatingFileHandler` to rotate daily at
   midnight with date-stamped filenames.
3. **Startup Archiving**: Moves an existing log file (default:
   `trading_system.log`) into `logs/` on startup to preserve prior history.
4. **Library Noise Suppression**: Raises log levels for chatty third-party
   packages (`httpx`, `telegram`, `apscheduler`, etc.) to `WARNING`.

## Key Functions

### `LogManager.setup(base_dir, log_name="trading_system.log")`
Initializes root logging and returns the active log file path (`str`).

## Usage Example

```python
from infrastructure.logger import LogManager

LogManager.setup("/app/src")
```
