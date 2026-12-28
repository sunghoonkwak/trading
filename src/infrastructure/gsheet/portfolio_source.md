# Google Sheets Portfolio Source Adapter

`portfolio_source.py` owns the Google Sheets connection, worksheet parsing,
and in-memory source cache used by the portfolio infrastructure integration.
The composition root injects the private service-account file path through
`configure_service_account_file()`. The adapter returns the established
normalized holdings, accounts, asset-info, and cash-holdings shape.

Portfolio reads and cache refreshes remain read-only. Explicit user-confirmed
Toss sync updates write only validated numeric values into columns `C` and `D`
via `apply_cell_updates()`. Connection failures in `connect_google_sheet()`
retain the historical `None` result and console message so portfolio
integration can produce its normal safe partial result.

## Responsibilities

1. Authenticate with the service-account file selected by the composition root.
2. Open the configured `financial portfolio` spreadsheet and its `USD` or
   `KRW` worksheet.
3. Normalize worksheet rows into `holdings`, `accounts`, `asset_info`, and
   `cash_holdings` source records.
4. Cache completed source reads and retain the last safe cache on exceptions.
5. Read unformatted row coordinates (`fetch_sync_rows()`) and apply validated
   numeric `C`/`D` cell updates (`apply_cell_updates()`) without inserting or
   deleting rows.

## Public functions

### `connect_google_sheet(sheet_name)`

Returns the requested worksheet, or `None` after logging the established
connection failure message.

### `read_worksheet_rows(worksheet, sheet_name)` / `fetch_sync_rows()`

Reads `USD` and `KRW` rows using `UNFORMATTED_VALUE` with 1-indexed row
numbers (including zero-quantity rows) so Toss sync can compute exact cell
diffs without display-formatting drift.

### `apply_cell_updates(updates_by_sheet)`

Validates that every A1 target range is a single-row `C`, `D`, or `C:D` cell
range containing finite numbers, then applies updates using
`worksheet.batch_update(..., value_input_option="RAW")`. Formula columns (`E`,
`G`) and summary columns (`I:L`) are never modified.

### `parse_worksheet_data(worksheet, currency)`

Parses the portfolio worksheet. Account names remain distinct keys, including
cash-only accounts. Sheet current-price values are deliberately ignored:
`infrastructure.portfolio.integration` supplies live Toss prices for GSheet
holdings.

### Cache lifecycle

`get_cached_portfolio()` loads the source once, then returns a defensive copy.
`refresh_portfolio_cache()` replaces the cache after a completed fetch,
including a partial source paired with an error. An exception preserves the
previous source and reports its last update time. `invalidate_portfolio_cache()`
clears all cached data for an explicit refresh or test reset.

```python
from infrastructure.gsheet import connect_google_sheet, parse_worksheet_data

worksheet = connect_google_sheet("USD")
source = parse_worksheet_data(worksheet, "USD") if worksheet else {}
```
