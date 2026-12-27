# Runtime State Adapter (`src/infrastructure/system_state.py`)

Thread-safe infrastructure adapter tracking KIS, Toss, and Telegram thread,
authentication, and WebSocket states (`ThreadStatus`, `AuthStatus`,
`WebSocketStatus`).

Portfolio queries that require KIS REST check `is_kis_ready()` before issuing
requests.

```python
from infrastructure.system_state import ThreadStatus, update_kis_state

update_kis_state(thread_status=ThreadStatus.RUNNING)
```
