# Toss Orders & Conditional Orders REST Helpers (`src/infrastructure/toss/rest/orders.py`)

Account-scoped order execution, order-history, order-info, and conditional-order
endpoints:

- Orders (`ORDER`): `create_order()` (`DAY`/`CLS`/`OPG`), `modify_order()`,
  `cancel_order()`
- Order history (`ORDER_HISTORY`): `get_orders()`, `get_order()` (Open API
  supported order types only)
- Order info (`ORDER_INFO`): `get_buying_power()`, `get_sellable_quantity()`,
  `get_commissions()`
- Conditional orders (`CONDITIONAL_ORDER` / `CONDITIONAL_ORDER_HISTORY`):
  `create_conditional_order()`, `get_conditional_orders()`,
  `get_conditional_order()`, `modify_conditional_order()`,
  `cancel_conditional_order()` (not wired into strategy execution; `expireDate`
  within 1 year; `409` on concurrent processing)
