# KIS Constants (`src/infrastructure/kis/constants.py`)

Owns market, order-type, and exchange codes tied to the KIS API contract.

Key constants include `MARKET_KR`, `MARKET_US`, `ORDER_TYPE_US_LIMIT`,
`ORDER_TYPE_US_LOC`, `ORDER_TYPE_KR_LIMIT`, `ORDER_TYPE_KR_MARKET`,
`EXCHANGE_CODE_MAP`, and `US_EXCHANGE_CODES` (normalizing both 3-letter KIS
codes such as `NAS`/`NYS`/`AMS` and full names such as `NASDAQ`/`NYSE`/`AMEX`).

Application and domain strategies emit broker-neutral order types only; KIS
infrastructure adapters translate them using these constants.
