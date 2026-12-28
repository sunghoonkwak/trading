# Google Sheets Toss Sync Domain (`src/domain/portfolio/gsheet_sync.py`)

Pure, I/O-free diff planning for synchronizing Toss portfolio holdings and
buying power into the `financial portfolio` Google Sheets workbook.

## Rules

1. **Exact Account Isolation**: Only worksheet rows whose normalized column `F`
   account name equals `TOSS_ACCOUNT_NAME` (`"토스"`) are considered. Related
   accounts such as `"토스 인선"` are never modified.
2. **Formula-Safe Cell Targeting**: `build_cell_updates()` emits A1 ranges
   strictly within columns `C` (보유 수량) and `D` (평균 단가). Formula columns
   (`E`, `G`) and the right-hand summary table (`I:L`) are never touched, and
   rows are never inserted or deleted.
3. **Sold-Out Holdings**: When a `"토스"` stock row exists in the sheet but is
   absent from Toss live holdings, the planner schedules `C=0, D=0` with
   `is_sold_out=True` (skipping rows already at `0 / 0`).
4. **Cash Rows**: Cash rows (`예수금`) update only column `C` (using Toss
   `cashBuyingPower`), preserving column `D` (unit value `1`) and column `E`.
5. **Unregistered Holdings**: Positive Toss holdings without a matching sheet
   row are returned in `unregistered_holdings` for manual addition rather than
   auto-inserting rows.
6. **Fail-Closed Duplicate Guard**: Duplicate `"토스"` rows for the same ticker
   or cash entry in a single worksheet raise `ValueError`.
