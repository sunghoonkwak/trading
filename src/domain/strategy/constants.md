# Strategy Constants (`src/domain/strategy/constants.py`)

`constants.py` defines domain strategy fallback thresholds, broker-independent
order intent values (`LIMIT`, `LOC`), RAOEO allowed rule types
(`ALLOWED_RAOEO_BUY_TYPES`, `ALLOWED_RAOEO_SELL_TYPES`), RAOEO buy-price safety
limits (`MAX_BUY_PRICE_RATIO`), and US/Eastern (`TZ_ET`) history date patterns.

It also provides shared configuration predicates consumed by both runtime
strategy calculations and `scripts/validate_config.py`:

- `is_rule_disabled(rule)`: interprets boolean and string `disable` values.
- `target_order_enabled(target, side)` and `target_has_enabled_orders(target)`:
  evaluate boolean or per-side (`{"buy": ..., "sell": ...}`) `enabled` flags.
