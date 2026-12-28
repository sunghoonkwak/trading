# -*- coding: utf-8 -*-
"""Cached weighted-average entry-price lookup backed by portfolio.json."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Optional

from domain.portfolio.processing import PortfolioProcessor
from infrastructure.config import ConfigFile, _get_config_path, load_json

_DEFAULT_MTIME_CHECK_INTERVAL_SECONDS = 10.0


def compute_portfolio_avg_prices(portfolio_payload: Mapping[str, Any]) -> dict[str, float]:
    """Compute weighted average entry price per symbol from ``portfolio.json``."""
    return PortfolioProcessor.calculate_average_prices(portfolio_payload)


class PortfolioAvgPriceCache:
    """Lazily reloads weighted average entry prices when ``portfolio.json`` changes."""

    def __init__(
        self,
        *,
        portfolio_path_fn: Callable[[], str] = lambda: _get_config_path(ConfigFile.PORTFOLIO),
        portfolio_loader: Callable[[], Any] = lambda: load_json(ConfigFile.PORTFOLIO, default={}),
        check_interval: float = _DEFAULT_MTIME_CHECK_INTERVAL_SECONDS,
    ) -> None:
        self._portfolio_path_fn = portfolio_path_fn
        self._portfolio_loader = portfolio_loader
        self._check_interval = check_interval
        self._lock = threading.Lock()
        self._last_checked = 0.0
        self._last_mtime: Optional[float] = None
        self._avg_prices: dict[str, float] = {}

    def get_avg_price(self, symbol: str) -> Optional[float]:
        now = time.monotonic()
        with self._lock:
            needs_check = (now - self._last_checked) >= self._check_interval
        if needs_check:
            self._refresh_if_changed(now)
        with self._lock:
            return self._avg_prices.get(symbol.upper())

    def _refresh_if_changed(self, now: float) -> None:
        path = self._portfolio_path_fn()
        try:
            mtime = os.path.getmtime(path) if os.path.exists(path) else None
        except OSError:
            mtime = None

        with self._lock:
            self._last_checked = now
            if mtime is not None and mtime == self._last_mtime:
                return
            if mtime is None and self._last_mtime is None and not self._avg_prices:
                return

        payload = self._portfolio_loader()
        avg_prices = (
            compute_portfolio_avg_prices(payload) if isinstance(payload, Mapping) else {}
        )
        with self._lock:
            self._last_mtime = mtime
            self._avg_prices = avg_prices
