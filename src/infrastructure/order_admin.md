# Order Admin (`src/infrastructure/order_admin.py`)

Cross-broker facade for open-order aggregation, display synchronization, and
cancel/correction dispatch. Delegates broker-specific queries, actions, and
display formatting to:

- `OrderAdminCoordinator`: instance-owned cross-broker coordinator that accepts
  explicit `on_order_modified` and `submission_tracker` collaborators from
  `src/runtime_wiring.py`. Module-level `fetch_open_orders()`,
  `execute_manage_action()`, and `sync_open_orders()` delegate to a stateless
  default coordinator.
- `src/infrastructure/kis/order_admin.py` (KIS domestic and overseas orders)
- `src/infrastructure/toss/order_admin.py` (Toss paginated open orders, cancel,
  and limit-price modify)

Web and Telegram interfaces interact with open-order operations only through
injected `OrderManagementService` / `OpenOrderReader` ports backed by this
facade.
