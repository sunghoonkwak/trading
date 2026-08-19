# Strategy Run Services (`src/application/strategy_run_service.py`)

These application-facing services expose configured strategy execution without
binding callers to concrete brokers, configuration, or persistence adapters.

## Services

- `StrategyRunService` delegates RAOEO, Value Averaging, rebalancing, and the
  shared RAOEO/Value Averaging suite to injected callables.
- `StrategyMarketDataService` loads the configured broker-scoped portfolio and
  fills missing strategy prices through an injected reader.
- `StrategyHistoryService` validates the list-shaped history document, clears a
  date entry, and scopes reads and writes to `brokers.<broker>` when a broker is
  supplied. It upserts strategy or manual cash-funding results while retaining
  the newest 200 dates without changing another broker's history. Cash-funding
  records with a correlation ID replace their prior intent record. A failed save raises
  `StrategyHistoryPersistenceError`, so callers cannot treat an unrecorded
  order result as durable state. Broker-scoped execution rejects legacy flat
  strategy entries, preventing a partial migration from hiding same-day orders.
