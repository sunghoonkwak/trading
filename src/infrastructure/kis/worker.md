# KIS Worker (`src/infrastructure/kis/worker.py`)

Runs KIS runtime operations serially on an infrastructure-owned background
thread and request queue.

## Core Logic

1. **Worker Loop**: Polls `kis_request_queue`. Auth responses go to
   `kis_response_queue`, while serialized portfolio reads correlate through
   per-request response queues.
2. **Authentication**: Delegates REST and WebSocket auth to
   `infrastructure.kis.rest_client.RESTClient`. When
   `KIS_ENABLE_REST_API=false`, REST auth returns a disabled response while
   WebSocket auth remains enabled.
3. **WebSocket Initialization**: Calls `infrastructure.kis.ws_manager.WSManager`
   to establish subscriptions and publishes event-pipe alerts through the
   best-effort publisher injected by the composition root.
4. **Portfolio Reads**: `WorkerSerializedKisOperations` executes read-only KIS
   vendor callables serially. Timed-out calls discard late responses without
   interrupting the running vendor call or importing application services.

## Key Functions

### `start_kis_thread` / `stop_kis_thread`
Starts or cleanly stops the KIS worker thread. `stop_kis_thread()` calls
`WSManager.stop()` before stopping the worker loop so WebSocket reconnect loops
terminate cleanly during `/system_off` or shutdown.
