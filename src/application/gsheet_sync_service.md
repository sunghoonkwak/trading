# Google Sheets Sync Service (`src/application/gsheet_sync_service.py`)

Application use case for previewing and applying explicit Toss account updates
to Google Sheets.

`GsheetSyncService` receives all Toss reads, Google Sheets row reads, cell
writes, and cache refreshes as injected callables from `src/runtime_wiring.py`
so the application layer never imports broker or Google Sheets libraries.

## Flow

1. **`preview_toss_sync()`**: Fetches live Toss holdings/buying power and
   unformatted Google Sheets rows. Fails closed if either source errors or if
   duplicate `토스` rows are detected.
2. **`apply_toss_sync(plan)`**: Converts the approved `GsheetSyncPlan` into
   `C`/`D`-only batch cell updates, writes them to Google Sheets, and refreshes
   the in-memory GSheet cache.
