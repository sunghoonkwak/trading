# Toss Orders Query (`src/infrastructure/toss/get_orders.py`)

`get_orders()` reads the authenticated, account-scoped Toss order list with
its supported status and pagination filters. It returns only orders placed
with Open API-supported order types (limit, market, LOC) and does not modify
orders.
