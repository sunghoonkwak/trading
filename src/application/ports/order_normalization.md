# Broker Order Normalization (`src/application/ports/order_normalization.py`)

Dependency-free broker-boundary helpers for normalizing KIS and Toss order IDs,
extracting broker order-ID columns from tabular open-order rows, and mapping
Toss `orderType` / `timeInForce` combinations (`LOC`, `MOC`, `OPG`).

Keeping these broker-specific payload rules at the `application/ports` boundary
keeps `src/domain/order_formatting.py` strictly broker-agnostic while remaining
usable by `application`, `infrastructure`, and `interfaces`.
