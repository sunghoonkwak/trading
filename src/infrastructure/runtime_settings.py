# -*- coding: utf-8 -*-
"""
Runtime Settings Adapter

Application-wide runtime defaults and environment feature flags shared across packages.
"""
import os

# =============================================================================
# System Paths
# =============================================================================
CONFIG_ROOT = os.path.join(os.path.expanduser("~"), "KIS_config")

# =============================================================================
# Network Settings
# =============================================================================
DEFAULT_HOST = "0.0.0.0"
DEFAULT_WEB_PORT = 8080

# =============================================================================
# Market Defaults
# =============================================================================
DEFAULT_USD_KRW_EXCHANGE_RATE = 1500.0

# =============================================================================
# Timeouts (in seconds)
# =============================================================================
API_TIMEOUT_SHORT = 30.0

# =============================================================================
# Environment Flags
# =============================================================================
ENV_TRUE_VALUES = {"1", "true", "yes", "on"}
ENV_FALSE_VALUES = {"0", "false", "no", "off"}


def _env_value(name: str) -> str:
    return os.getenv(name, "").strip().lower()


def is_kis_rest_api_enabled() -> bool:
    """Return True unless KIS_ENABLE_REST_API is explicitly disabled."""
    return _env_value("KIS_ENABLE_REST_API") not in ENV_FALSE_VALUES


def is_kis_domestic_enabled() -> bool:
    """Return True when KIS_ENABLE_DOMESTIC is explicitly enabled."""
    return _env_value("KIS_ENABLE_DOMESTIC") in ENV_TRUE_VALUES


def is_toss_websocket_enabled() -> bool:
    """Return True unless TOSS_ENABLE_WS is explicitly disabled."""
    return _env_value("TOSS_ENABLE_WS") not in ENV_FALSE_VALUES


def is_kis_market_ws_enabled() -> bool:
    """Return True when KIS market WebSocket subscriptions should be active."""
    raw = _env_value("KIS_ENABLE_MARKET_WS")
    if raw:
        return raw in ENV_TRUE_VALUES
    return not is_toss_websocket_enabled()


def is_toss_buy_warning_guard_enabled() -> bool:
    """Return True when TOSS_ENABLE_BUY_WARNING_GUARD is explicitly enabled."""
    return _env_value("TOSS_ENABLE_BUY_WARNING_GUARD") in ENV_TRUE_VALUES
