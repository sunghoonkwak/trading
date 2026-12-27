"""Application service for selecting strategy account operations."""

from typing import Any, Callable, Dict, List, Tuple

from domain.portfolio.scope import (
    BROKER_ACCOUNT_NAMES,
    PORTFOLIO_SCOPE_KIS,
    PORTFOLIO_SCOPE_TOSS,
)
from domain.strategy.base import StrategyOrder

KIS_BROKER = PORTFOLIO_SCOPE_KIS
TOSS_BROKER = PORTFOLIO_SCOPE_TOSS
_ACCOUNT_NAMES = BROKER_ACCOUNT_NAMES


def configured_strategy_broker_names(config: Dict[str, Any]) -> List[str]:
    """Return enabled broker scopes in configuration order."""
    brokers = config.get("strategy_brokers")
    if brokers is None:
        broker_name = str(config.get("strategy_broker", KIS_BROKER)).strip().lower()
        _validate_broker_name(broker_name)
        return [broker_name]
    if not isinstance(brokers, dict):
        raise ValueError("strategy_brokers must be an object")

    names = []
    for broker_name, broker_config in brokers.items():
        normalized = str(broker_name).strip().lower()
        _validate_broker_name(normalized)
        if not isinstance(broker_config, dict):
            raise ValueError(f"strategy_brokers.{broker_name} must be an object")
        if broker_config.get("enabled") is True:
            names.append(normalized)
    if not names:
        raise ValueError("strategy_brokers must contain at least one enabled broker")
    return names


def scoped_strategy_config(config: Dict[str, Any], broker_name: str) -> Dict[str, Any]:
    """Flatten one broker scope into the established strategy config shape."""
    broker_name = str(broker_name).strip().lower()
    _validate_broker_name(broker_name)
    brokers = config.get("strategy_brokers")
    if brokers is None:
        configured = str(config.get("strategy_broker", KIS_BROKER)).strip().lower()
        if configured != broker_name:
            raise ValueError(f"Strategy broker {broker_name} is not configured")
        return config
    if not isinstance(brokers, dict):
        raise ValueError("strategy_brokers must be an object")

    broker_config = next(
        (
            value
            for key, value in brokers.items()
            if str(key).strip().lower() == broker_name
        ),
        None,
    )
    if not isinstance(broker_config, dict):
        raise ValueError(f"Strategy broker {broker_name} is not configured")
    strategies = broker_config.get("strategies")
    if not isinstance(strategies, dict):
        raise ValueError(f"strategy_brokers.{broker_name}.strategies must be an object")
    if broker_config.get("enabled") is not True:
        strategies = {
            name: {**strategy, "enabled": False}
            if isinstance(strategy, dict)
            else strategy
            for name, strategy in strategies.items()
        }
    return {
        "strategy_broker": broker_name,
        "cash_ticker": broker_config.get("cash_ticker"),
        **strategies,
    }


def _validate_broker_name(broker_name: str) -> None:
    if broker_name not in _ACCOUNT_NAMES:
        raise ValueError(f"strategy_broker must be one of: {', '.join(sorted(_ACCOUNT_NAMES))}")


class StrategyBrokerService:
    """Select injected broker operations from the configured strategy account."""

    def __init__(
        self,
        load_strategy_config: Callable[[], Dict[str, Any]],
        broker_name: str | None = None,
        kis_orderable_usd: Callable[[str, float], float] | None = None,
        toss_orderable_usd: Callable[[str, float], float] | None = None,
        kis_place_order: Callable[[StrategyOrder], Tuple[bool, str]] | None = None,
        toss_place_order: Callable[[StrategyOrder], Tuple[bool, str]] | None = None,
    ):
        self._load_strategy_config = load_strategy_config
        self._broker_name = broker_name
        self._kis_orderable_usd = kis_orderable_usd
        self._toss_orderable_usd = toss_orderable_usd
        self._kis_place_order = kis_place_order
        self._toss_place_order = toss_place_order

    def get_strategy_broker_name(self) -> str:
        """Return the configured strategy broker name."""
        broker_name = self._broker_name
        if broker_name is None:
            config = self._load_strategy_config()
            broker_name = str(config.get("strategy_broker", KIS_BROKER)).strip().lower()
        broker_name = broker_name.strip().lower()
        _validate_broker_name(broker_name)
        return broker_name

    def get_strategy_account_name(self) -> str:
        """Return the portfolio account name for the configured strategy broker."""
        return _ACCOUNT_NAMES[self.get_strategy_broker_name()]

    def get_orderable_usd(self, symbol: str, order_price: float) -> float:
        """Return USD buying power for the configured strategy broker."""
        operation = self._select_operation(
            self._kis_orderable_usd,
            self._toss_orderable_usd,
        )
        return operation(symbol, order_price)

    def place_order(self, order: StrategyOrder) -> Tuple[bool, str]:
        """Place a strategy order through the configured strategy broker."""
        operation = self._select_operation(
            self._kis_place_order,
            self._toss_place_order,
        )
        return operation(order)

    def _select_operation(self, kis_operation, toss_operation):
        operation = (
            toss_operation
            if self.get_strategy_broker_name() == TOSS_BROKER
            else kis_operation
        )
        if operation is None:
            raise RuntimeError("Strategy broker operations are not configured.")
        return operation
