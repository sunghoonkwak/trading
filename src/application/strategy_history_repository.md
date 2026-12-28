# Strategy history repository

This module owns the strategy-history JSON record format: order serialization
(including `broker_order_id` and initial `execution_status` when accepted by a
broker), strategy result construction, retry result merging, and persistence
through the injected `StrategyHistoryService`. It also serializes manual RAOEO
cash-funding results. Storage adapters remain outside this module.
