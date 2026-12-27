# Strategy Broker Service (`src/application/strategy_broker.py`)

`StrategyBrokerService` connects each broker-scoped strategy runtime to its
injected KIS or Toss buying-power and order-execution ports.

- `configured_strategy_broker_names()` returns enabled brokers from
  `strategy_brokers` (or falls back to the legacy single `strategy_broker`
  field) using canonical lowercase names (`kis`, `toss`).
- `scoped_strategy_config()` extracts one broker's strategy configuration
  (matching `strategy_brokers` keys case-insensitively) into the flat strategy
  dict expected by strategy runners.
- If `strategy_brokers` is present but not a mapping, configuration loading
  raises a validation error rather than falling back to legacy mode.
- Configuration loading, buying-power queries, and order submission callables
  are injected by the composition root; broker-specific payload translation
  remains in infrastructure adapters.

This module never imports configuration files or concrete broker adapters.
