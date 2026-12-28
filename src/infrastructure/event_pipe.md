# Event Pipe (`src/infrastructure/event_pipe.py`)

Provides Linux Unix Domain Socket IPC for optional external terminal viewers
without blocking. In-process viewer logging and FastAPI WebSocket dashboard
broadcasting live in `src/infrastructure/event_bus.py`.

## Overview

Centralizes viewer logging so standard Python file logging, Unix-socket IPC,
and FastAPI WebSocket broadcasting share one entry point.

## Platform Support

The runtime is Docker/Linux-only and uses a Unix Domain Socket:

| Platform | Transport | Path |
| --- | --- | --- |
| **Linux** | Unix Domain Socket | `/tmp/kis_websocket_log.sock` |

## Message Protocol

### Message Types
- **MKT**: Market data (`Name|Ticker|Last(Vol)|Diff(Rate%)|Low~High|MyPnL%`)
- **ODR**: Order notifications (fills, updates, open-order state sync)
- **ALT**: Application alerts from `infrastructure.display.add_alert()`
- **SYS**: System messages (errors, keepalive events)
- **CLR**: Control commands (e.g., clearing the open-order list)

### Format
```text
{msg_type}|{content}\n
```
Example: `MKT|Apple Inc|AAPL|150.00(10)|+1.20(+0.81%)|148.50~151.00|+5.20%\n`

## Key Components

### Logging Levels
- `"ERROR"`: Critical errors
- `"INFO"`: Normal operational events (orders, quotes, alerts)
- `"DEBUG"`: Detailed diagnostic logs (written to file only)

### Logging Functions

#### `print_viewer(msg_type, level, log, time_str=None)`
Primary viewer logging interface:
- Writes the entry through the standard `logging` module.
- Sends `"INFO"` and `"ERROR"` messages to the async IPC queue and the
  registered web broadcast callback, preserving `time_str` when supplied.

#### `send_log(msg_type, message, time_str=None)`
Enqueues a message onto the non-blocking write queue and invokes the web
broadcast callback:
- Drops the oldest queued entries when full so fresh events are prioritized.

### Async Write System

- **Write Queue**: `WRITE_QUEUE_SIZE = 1000` (drops up to 100 oldest items on
  overflow).
- **Socket I/O**: Writes via Unix Domain Socket `sendall()`, dropping frames on
  disconnect so the writer thread never stalls.
- **Writer Thread**: Managed by `start_writer_thread()` and
  `stop_writer_thread()`.
- **Failure Recovery**: After `MAX_CONSECUTIVE_FAILURES = 10`, clears the queue
  and schedules a pipe reset (`reset_pipe_server()`) to accept new clients.

### Server & Client Helpers
- Server: `create_pipe_server()`, `wait_for_client()`, `reset_pipe_server()`,
  `close_pipe_server()`, `is_connected()`, `set_web_broadcast_callback(callback)`
- Client: `connect_pipe_client()`, `receive_log(handle)`,
  `close_pipe_client(handle)`

## Concurrency
Protected by `_pipe_lock` (`threading.Lock`) and a bounded background writer
queue so slow or disconnected clients never block trading threads.
