# Display Adapter (`src/infrastructure/display.py`)

Infrastructure adapter that prints terminal alerts and open-order state updates
and forwards them to the web event viewer via `infrastructure.event_pipe` when
available. Event-pipe delivery failures never block alerts or order processing.
