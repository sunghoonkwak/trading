"""Shared, dependency-free conventions for application port contracts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, NewType, Protocol, TypeVar

CorrelationId = NewType("CorrelationId", str)
T = TypeVar("T")


class PortfolioSource(Protocol):
    """Read normalized portfolio data from infrastructure adapters."""

    def fetch(self, *, scope: str) -> dict[str, Any]:
        """Return the established raw portfolio shape for a scope."""


class SerializedKisOperations(Protocol):
    """Execute a read-only KIS operation through the serialized worker."""

    def execute(
        self,
        operation: Callable[[], T],
        *,
        timeout: float = 30.0,
        correlation_id: CorrelationId | None = None,
    ) -> OperationResult[T]:
        """Return one complete response or a safe, redacted failure."""


class PortfolioReader(Protocol):
    """Application use case consumed by transport adapters."""

    def get_portfolio_data(
        self,
        force_refresh: bool = False,
        scope: str = "all",
    ) -> dict[str, Any]:
        """Return the established processed portfolio result."""


class PortfolioHistoryStore(Protocol):
    """Persist and read daily portfolio snapshots and archived reports."""

    def ensure_dir(self) -> None:
        """Ensure the backing history directory exists."""

    def list_snapshot_files(self) -> list[str]:
        """Return sorted snapshot identifiers/paths."""

    def snapshot_path(self, date_str: str) -> str:
        """Return the storage path for a YYYYMMDD portfolio snapshot."""

    def snapshot_exists(self, path: str) -> bool:
        """Return True when a snapshot exists at path."""

    def load_snapshot(self, path: str) -> dict[str, Any] | None:
        """Load one portfolio snapshot dictionary or return None."""

    def save_snapshot(self, path: str, data: dict[str, Any]) -> None:
        """Persist one portfolio snapshot dictionary."""

    def save_report(self, date_str: str, content: str) -> str:
        """Persist one formatted daily report archive."""

    def extract_date(self, snapshot_path: str) -> str | None:
        """Extract YYYYMMDD date from a snapshot path when present."""


class StrategyOrderExecutor(Protocol):
    """Execute one domain order through the configured broker adapter."""

    def execute(self, order: Any) -> tuple[bool, str]:
        """Return the established accepted/rejected order result."""


class MarketPriceReader(Protocol):
    """Read current prices for transport adapters without a broker import."""

    def get_current_price(self, ticker: str) -> float:
        """Return a cached or current market price."""

    def fetch_price(self, ticker: str) -> float:
        """Fetch a current market price when no cached value exists."""


class OpenOrderReader(Protocol):
    """Read the established open-order report for a transport adapter."""

    def fetch_open_orders(self) -> tuple[Any, int, int, int | None]:
        """Return open orders and the established broker count breakdown."""


class OrderControlService(OpenOrderReader, Protocol):
    """Application use case for explicit open-order controls."""

    def sync_open_orders(self) -> bool:
        """Synchronize the cross-broker open-order view."""

    def execute_manage_action(
        self, market: str, action_type: str, order_data: Any, new_price: Any
    ) -> tuple[Any, str | None]:
        """Submit one explicit cancel or correction action."""


@dataclass(frozen=True)
class OperationResult(Generic[T]):
    """A redaction-safe result returned by a port without raising secrets."""

    value: T | None = None
    error: str | None = None
    correlation_id: CorrelationId | None = None
    ambiguous: bool = False

    @property
    def success(self) -> bool:
        return self.error is None and not self.ambiguous


@dataclass(frozen=True)
class BrokerOrderEvent:
    """Broker-neutral order lifecycle update from WebSocket or REST reconciliation."""

    broker: str
    order_id: str
    event_type: str
    original_order_id: str | None = None
    filled_qty: float | None = None
    filled_price: float | None = None
    is_cumulative: bool = False
    filled_amount: float | None = None
    commission: float | None = None
    tax: float | None = None
    event_time: str | None = None
    filled_at: str | None = None
    canceled_at: str | None = None
    reason: str | None = None
    fill_key: str | None = None


@dataclass(frozen=True)
class OrderAttribution:
    """Strategy attribution resolved for a broker order."""

    broker: str
    date: str
    strategy_key: str
    label: str
    reason: str
    correlation_id: str | None
    execution_status: str


@dataclass(frozen=True)
class OperatorNotification:
    """Channel-neutral operational alert emitted by infrastructure adapters."""

    title: str
    body_lines: tuple[str, ...] = ()
    emoji: str = ""
    header_suffix: str = ""

    def to_plain_text(self) -> str:
        prefix = f"{self.emoji} " if self.emoji else ""
        suffix = f" {self.header_suffix}" if self.header_suffix else ""
        header = f"{prefix}{self.title}{suffix}"
        if not self.body_lines:
            return header
        return "\n".join((header, *self.body_lines))

    def __str__(self) -> str:
        return self.to_plain_text()
