# Event Bus (`src/infrastructure/event_bus.py`)

Lightweight in-process event router that decouples real-time viewer logging and
FastAPI WebSocket dashboard broadcasting from optional Unix Domain Socket IPC
(`src/infrastructure/event_pipe.py`).

## Responsibilities

- `EventBus` / `set_web_broadcast_callback()`: registers the FastAPI WebSocket
  broadcast callback without depending on socket IPC state.
- `set_ipc_sink()`: attaches an optional Unix-socket sink when the legacy
  external viewer pipe server is enabled.
- `publish_event()` / `print_viewer()`: writes standard logs and dispatches
  `MKT`, `ODR`, `ALT`, `SYS`, and `CLR` events to web clients and any attached
  IPC sink.
