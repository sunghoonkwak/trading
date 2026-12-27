"""Shared, dependency-free conventions for application port contracts."""

import json
from collections.abc import Callable, Mapping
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
    ) -> "OperationResult[T]":
        """Return one complete response or a safe, redacted failure."""


class PortfolioReader(Protocol):
    """Application use case consumed by transport adapters."""

    def get_portfolio_data(
        self,
        force_refresh: bool = False,
        scope: str = "all",
    ) -> dict[str, Any]:
        """Return the established processed portfolio result."""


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


SENSITIVE_KEYS = frozenset({
    "access_token",
    "account",
    "account_no",
    "account_number",
    "accountno",
    "accountseq",
    "acnt_name",
    "acnt_no",
    "acnt_no2",
    "acnt_prdt_cd",
    "app_key",
    "app_secret",
    "appkey",
    "appsecret",
    "approval_key",
    "authorization",
    "cano",
    "client_secret",
    "cust_id",
    "my_hts_id",
    "oder_no",
    "odno",
    "ooder_no",
    "ord_no",
    "order_id",
    "orderid",
    "orgn_odno",
    "orgorderid",
    "originalorderid",
    "originorderid",
    "personalseckey",
    "refresh_token",
    "secret",
    "secretkey",
    "token",
    "tr_key",
    "x-api-key",
    "x-tossinvest-account",
})

SENSITIVE_KEY_PREFIXES = (
    "ctx_area_",
)

_SENSITIVE_KEYS = SENSITIVE_KEYS
REDACTION_MASK = "***"


def is_sensitive_key(key: object) -> bool:
    """Return True when a field or header name denotes a credential, account, or order ID."""
    lowered = str(key).strip().lower()
    return lowered in SENSITIVE_KEYS or lowered.startswith(SENSITIVE_KEY_PREFIXES)


def redact_value(
    value: Any,
    *,
    mask: str = REDACTION_MASK,
    parse_json_strings: bool = False,
    max_string_length: int | None = None,
) -> Any:
    """Recursively mask values whose mapping key denotes sensitive data."""
    if isinstance(value, Mapping):
        return {
            key: (
                mask
                if is_sensitive_key(key)
                else redact_value(
                    item,
                    mask=mask,
                    parse_json_strings=parse_json_strings,
                    max_string_length=max_string_length,
                )
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            redact_value(
                item,
                mask=mask,
                parse_json_strings=parse_json_strings,
                max_string_length=max_string_length,
            )
            for item in value
        ]
    if isinstance(value, tuple):
        return tuple(
            redact_value(
                item,
                mask=mask,
                parse_json_strings=parse_json_strings,
                max_string_length=max_string_length,
            )
            for item in value
        )
    if parse_json_strings and isinstance(value, str):
        if not value:
            return ""
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return value[:max_string_length] if max_string_length is not None else value
        return redact_value(
            parsed,
            mask=mask,
            parse_json_strings=parse_json_strings,
            max_string_length=max_string_length,
        )
    return value
