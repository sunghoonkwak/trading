# Domain Order Formatting (`src/domain/order_formatting.py`)

Pure, broker-neutral order value formatting and masking helpers with zero
third-party or broker-schema dependencies.

## Helpers

- `is_missing_value()` / `first_present_value()`: safely filter `None`,
  NaN-like scalars, and empty sentinels.
- `format_order_quantity()`: keep integer share counts compact while preserving
  fractional precision.
- `mask_order_id()`: redact raw order numbers before logging or rendering.
- `format_iso_order_time()`: extract `HH:MM:SS` from ISO-8601 timestamps.

Broker-specific KIS/Toss order ID extraction, zero-padding normalization, and
Toss `orderType`/`timeInForce` label helpers live in
`src/application/ports/order_normalization.py`.
