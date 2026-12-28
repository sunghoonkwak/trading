"""Application facade for channel-neutral open-order management."""

from collections.abc import Callable
from typing import Any


class OrderManagementService:
    """Application facade for channel-neutral open-order controls."""

    def __init__(
        self,
        *,
        sync_open_orders: Callable[[], bool],
        fetch_open_orders: Callable[[], tuple[Any, int, int, int | None]],
        execute_manage_action: Callable[[str, str, Any, Any], tuple[Any, str | None]],
    ) -> None:
        self._sync_open_orders = sync_open_orders
        self._fetch_open_orders = fetch_open_orders
        self._execute_manage_action = execute_manage_action

    def sync_open_orders(self) -> bool:
        """Synchronize the established cross-broker open-order view."""
        return self._sync_open_orders()

    def fetch_open_orders(self) -> tuple[Any, int, int, int | None]:
        """Return the established cross-broker open-order report data."""
        return self._fetch_open_orders()

    def execute_manage_action(
        self, market: str, action_type: str, order_data: Any, new_price: Any
    ) -> tuple[Any, str | None]:
        """Submit one explicit cancel or correction action."""
        return self._execute_manage_action(market, action_type, order_data, new_price)
