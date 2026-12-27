# Lock Manager (`src/infrastructure/lock_manager.py`)

File-based infrastructure adapter enforcing single-instance execution.

`acquire_lock(base_dir)` acquires a non-blocking exclusive lock on `.app.lock`.
On success, the file descriptor stays open for the lifetime of the process; if
already locked or an error occurs, it returns `False` so `src/main.py` fails
closed on startup.
