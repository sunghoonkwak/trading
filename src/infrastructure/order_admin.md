# Order Admin (`src/infrastructure/order_admin.py`)

Cross-broker facade for open-order aggregation, display synchronization, and
cancel/correction dispatch. Delegates broker-specific queries, actions, and
display formatting to:

- `src/infrastructure/kis/order_admin.py` (KIS domestic and overseas orders)
- `src/infrastructure/toss/order_admin.py` (Toss paginated open orders, cancel,
  and limit-price modify)

Web and Telegram interfaces interact with open-order operations only through
injected `OrderManagementService` / `OpenOrderReader` ports backed by this
facade.
