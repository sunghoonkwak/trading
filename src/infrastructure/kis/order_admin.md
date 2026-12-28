# KIS Order Admin (`src/infrastructure/kis/order_admin.py`)

KIS-specific open-order query, revise/cancel execution, and display-row
formatting helpers consumed by the cross-broker facade
`src/infrastructure/order_admin.py`. Lazy-loads KIS vendor endpoint wrappers at
call time and respects `KIS_ENABLE_REST_API` / `KIS_ENABLE_DOMESTIC`.
