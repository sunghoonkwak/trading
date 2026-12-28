# Application Port Contracts (`src/application/ports/contracts.py`)

This module contains dependency-free contracts and cross-layer DTOs used by
application services and implemented by infrastructure adapters. It must not
import concrete KIS, Toss, application service, or interface modules.

## Contracts

- `PortfolioSource` supplies normalized raw portfolio data.
- `SerializedKisOperations` performs one read-only KIS operation with timeout
  and correlation metadata.
- `PortfolioReader`, `PortfolioHistoryStore`, `MarketPriceReader`, and
  `OpenOrderReader` are ports consumed by interfaces.
- `StrategyOrderExecutor` and `OrderControlService` define order execution and
  explicit order-control operations.
- `OperationResult` represents a value, redacted error, correlation ID, or
  ambiguous outcome.
- `BrokerOrderEvent` and `OrderAttribution` define the broker-neutral order
  lifecycle DTOs exchanged between broker adapters and `OrderLifecycleService`.
- `OperatorNotification` defines channel-neutral operational alerts emitted by
  infrastructure adapters and rendered by transport formatters.
