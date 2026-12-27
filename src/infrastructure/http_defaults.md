# HTTP Defaults (`src/infrastructure/http_defaults.py`)

## Overview

Installs process-wide default HTTP settings for `requests`-based external API
calls. Currently applies `API_TIMEOUT_SHORT` whenever a caller omits an
explicit `timeout`.

## Key Functions

### `install_requests_default_timeout(requests_module=None, default_timeout=API_TIMEOUT_SHORT)`

Wraps `requests.api.request` and `requests.Session.request` with a default
timeout guard:

- Preserves any explicit `timeout` supplied by the caller.
- Injects `default_timeout` only when `timeout` is absent.
- Idempotent across repeated calls in the same process.

Called at startup by `src/main.py` to prevent KIS, Toss, Telegram, and other
`requests` calls from hanging indefinitely.
