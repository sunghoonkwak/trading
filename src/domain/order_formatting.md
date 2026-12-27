# Order Formatting (`src/domain/order_formatting.py`)

Pure order-display and identifier-masking helpers shared by open-order
adapters, Telegram formatters, Toss WebSocket handlers, and the web dashboard.

## Responsibilities

- `first_present_value()`: returns the first non-missing value from a mapping
  or sequence, ignoring empty strings and sentinel placeholders (`"-"`, `"n/a"`,
  `"none"`, `"null"`).
- `format_order_quantity()`: formats integer and fractional quantities via
  `Decimal` without scientific notation or trailing zeros.
- `mask_order_id()`: preserves up to 4 trailing characters of an order ID and
  masks the prefix with `***`.
- `resolve_toss_order_label()`, `toss_order_label_from_row()`, and
  `format_toss_side_label()`: normalize Toss order types and time-in-force
  values (`LOC`, `MOC`, `OPG`, `Market`, `Limit`) consistently across channels.
- `extract_order_id()` and `format_iso_order_time()`: extract normalized order
  IDs and format ISO timestamps for display.
