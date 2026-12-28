"""Application use cases for running configured trading strategies."""

from collections.abc import Callable
from contextlib import nullcontext
from typing import Any, ContextManager

from application.order_lifecycle_service import merge_order_lifecycle_fields
from application.ports.order_normalization import normalize_broker_order_id


class StrategyHistoryPersistenceError(RuntimeError):
    """Raised when durable strategy history cannot be saved."""


class StrategyRunService:
    """Expose strategy runs without binding callers to broker infrastructure."""

    def __init__(
        self,
        *,
        run_raoeo: Callable[..., dict[str, Any]],
        run_value_averaging: Callable[..., dict[str, Any]],
        run_rebalancing: Callable[..., dict[str, Any]],
        run_suite: Callable[..., tuple[dict[str, Any], dict[str, Any]]] | None = None,
    ) -> None:
        self._run_raoeo = run_raoeo
        self._run_value_averaging = run_value_averaging
        self._run_rebalancing = run_rebalancing
        self._run_suite = run_suite

    def run_raoeo(self, *, execute: bool = False, **kwargs: Any) -> dict[str, Any]:
        """Run the configured RAOEO strategy."""
        return self._run_raoeo(execute=execute, **kwargs)

    def run_value_averaging(self, *, execute: bool = False, **kwargs: Any) -> dict[str, Any]:
        """Run the configured value-averaging strategy."""
        return self._run_value_averaging(execute=execute, **kwargs)

    def run_rebalancing(self, *, execute: bool = False, **kwargs: Any) -> dict[str, Any]:
        """Run the configured rebalancing strategy."""
        return self._run_rebalancing(execute=execute, **kwargs)

    def run_suite(self, *, execute: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
        """Run RAOEO and value averaging through their shared application use case."""
        if self._run_suite is not None:
            return self._run_suite(execute=execute)
        return self.run_raoeo(execute=execute), self.run_value_averaging(execute=execute)


class StrategyMarketDataService:
    """Assemble strategy holdings and prices through injected read ports."""

    def __init__(
        self,
        *,
        load_portfolio: Callable[..., dict[str, Any]],
        load_strategy_config: Callable[[], dict[str, Any]],
        fetch_prices: Callable[[list[str]], dict[str, float]],
        resolve_price: Callable[[str, dict[str, Any], dict[str, float]], float],
        strategy_broker_name: Callable[[], str],
    ) -> None:
        self._load_portfolio = load_portfolio
        self._load_strategy_config = load_strategy_config
        self._fetch_prices = fetch_prices
        self._resolve_price = resolve_price
        self._strategy_broker_name = strategy_broker_name

    def get_market_data(
        self,
        *,
        force_refresh: bool = False,
        include_cash_ticker: bool = False,
    ) -> tuple[dict[str, Any], dict[str, float]]:
        """Load the configured strategy universe and fill missing prices."""
        portfolio = self._load_portfolio(
            force_refresh=force_refresh,
            scope=self._strategy_broker_name(),
        )
        holdings = portfolio.get("merged_data", {})
        config = self._load_strategy_config()
        tickers = set(config.get("raoeo", {}).get("targets", {}))
        tickers.update(config.get("value_averaging", {}).get("targets", {}))
        tickers.update(
            asset["ticker"]
            for asset in config.get("rebalancing", {}).get("assets", [])
        )
        cash_ticker = config.get("cash_ticker", "")
        if include_cash_ticker and cash_ticker:
            tickers.add(cash_ticker)

        prices: dict[str, float] = {}
        missing = []
        for ticker in tickers:
            price = self._resolve_price(ticker, holdings.get(ticker, {}), {})
            if price > 0:
                prices[ticker] = price
            else:
                missing.append(ticker)
        if missing:
            prices.update(self._fetch_prices(missing))
        return holdings, prices


class StrategyHistoryService:
    """Manage strategy-history records through injected persistence ports."""

    def __init__(
        self,
        *,
        load: Callable[[], list[dict[str, Any]]],
        save: Callable[[list[dict[str, Any]]], bool],
        broker_name: str | None = None,
        lock: Callable[[], ContextManager[Any]] = nullcontext,
    ) -> None:
        self._load = load
        self._save = save
        self._broker_name = broker_name
        self._lock = lock

    def _load_document(self) -> list[dict[str, Any]]:
        history = self._load()
        if not isinstance(history, list):
            raise ValueError("strategy_history.json must contain a list.")
        if self._broker_name is not None:
            legacy_entries = [
                entry.get("date")
                for entry in history
                if isinstance(entry, dict)
                and any(key in entry for key in ("raoeo", "va", "rebalancing"))
            ]
            if legacy_entries:
                raise ValueError(
                    "strategy_history.json contains legacy flat strategy entries; "
                    "migrate them under brokers before using strategy_brokers"
                )
        return history

    def _strategy_container(self, entry: dict[str, Any]) -> dict[str, Any]:
        if self._broker_name is None:
            return entry
        brokers = entry.setdefault("brokers", {})
        if not isinstance(brokers, dict):
            raise ValueError("strategy history brokers must be an object.")
        broker_history = brokers.setdefault(self._broker_name, {})
        if not isinstance(broker_history, dict):
            raise ValueError(f"strategy history for {self._broker_name} must be an object.")
        return broker_history

    def load_history(self) -> list[dict[str, Any]]:
        """Load the established list-shaped history document."""
        with self._lock():
            history = self._load_document()
        if self._broker_name is None:
            return history
        scoped = []
        for entry in history:
            if not isinstance(entry, dict):
                continue
            brokers = entry.get("brokers", {})
            broker_history = brokers.get(self._broker_name, {}) if isinstance(brokers, dict) else {}
            if not isinstance(broker_history, dict):
                raise ValueError(f"strategy history for {self._broker_name} must be an object.")
            scoped.append({"date": entry.get("date"), **broker_history})
        return scoped

    def clear_date(self, target_date: str) -> dict[str, Any]:
        """Remove one date's strategy history entry for the active scope."""
        with self._lock():
            history = self._load_document()
            if self._broker_name is None:
                updated = [
                    entry
                    for entry in history
                    if not (isinstance(entry, dict) and entry.get("date") == target_date)
                ]
                removed = len(updated) != len(history)
            else:
                updated = []
                removed = False
                for entry in history:
                    if not (isinstance(entry, dict) and entry.get("date") == target_date):
                        updated.append(entry)
                        continue
                    brokers = entry.get("brokers")
                    if isinstance(brokers, dict) and self._broker_name in brokers:
                        remaining_brokers = {
                            name: data
                            for name, data in brokers.items()
                            if name != self._broker_name
                        }
                        removed = True
                        if remaining_brokers:
                            updated.append({**entry, "brokers": remaining_brokers})
                    else:
                        updated.append(entry)

            if removed and not self._save(updated):
                raise RuntimeError("Failed to save strategy_history.json.")
            return {"date": target_date, "removed": removed}

    def _upsert_date_container(
        self,
        history: list[Any],
        date: str,
    ) -> dict[str, Any]:
        entry = next(
            (item for item in history if isinstance(item, dict) and item.get("date") == date),
            None,
        )
        if entry is None:
            entry = {"date": date}
            history.insert(0, entry)
        return self._strategy_container(entry)

    def _find_matching_previous_order(
        self,
        previous_orders: list[Any],
        order: dict[str, Any],
    ) -> dict[str, Any] | None:
        correlation_id = order.get("correlation_id")
        if correlation_id:
            for prev in previous_orders:
                if isinstance(prev, dict) and prev.get("correlation_id") == correlation_id:
                    return prev
        broker_key = self._broker_name or ""
        norm_id = normalize_broker_order_id(broker_key, order.get("broker_order_id"))
        if norm_id:
            for prev in previous_orders:
                if (
                    isinstance(prev, dict)
                    and normalize_broker_order_id(broker_key, prev.get("broker_order_id"))
                    == norm_id
                ):
                    return prev
        return None

    def save_strategy(
        self,
        date: str,
        strategy_key: str,
        strategy_data: dict[str, Any],
    ) -> None:
        """Upsert one strategy result and retain the newest 200 dates."""
        with self._lock():
            history = self._load_document()
            strategy_container = self._upsert_date_container(history, date)
            previous = strategy_container.get(strategy_key, {})
            if strategy_key == "raoeo" and isinstance(previous, dict) and previous.get(
                "cash_funding_results"
            ):
                strategy_data.setdefault(
                    "cash_funding_results", previous["cash_funding_results"]
                )
            previous_orders = (
                previous.get("orders", []) if isinstance(previous, dict) else []
            )
            if previous_orders and isinstance(strategy_data.get("orders"), list):
                merged_orders = []
                for order in strategy_data["orders"]:
                    if isinstance(order, dict):
                        matched = self._find_matching_previous_order(previous_orders, order)
                        if matched is not None:
                            order = merge_order_lifecycle_fields(matched, order)
                    merged_orders.append(order)
                strategy_data = {**strategy_data, "orders": merged_orders}
            strategy_container[strategy_key] = strategy_data
            if not self._save(history[:200]):
                raise StrategyHistoryPersistenceError("Failed to save strategy history.")

    def update_order_submission(
        self,
        date: str,
        strategy_key: str,
        record: dict[str, Any],
        *,
        is_cash_funding: bool = False,
    ) -> None:
        """Immediately persist one order's broker ID right after submission."""
        correlation_id = record.get("correlation_id")
        if not correlation_id:
            return
        with self._lock():
            history = self._load_document()
            strategy_container = self._upsert_date_container(history, date)
            target_section = strategy_container.get(strategy_key)
            if not isinstance(target_section, dict):
                return
            bucket_name = "cash_funding_results" if is_cash_funding else "orders"
            bucket = target_section.get(bucket_name)
            if not isinstance(bucket, list):
                return
            for index, existing in enumerate(bucket):
                if isinstance(existing, dict) and existing.get("correlation_id") == correlation_id:
                    bucket[index] = merge_order_lifecycle_fields(existing, record)
                    if not self._save(history[:200]):
                        raise StrategyHistoryPersistenceError(
                            "Failed to persist submitted broker order ID."
                        )
                    return

    def save_cash_funding_result(
        self,
        date: str,
        record: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Upsert a manual RAOEO cash-funding result by correlation ID."""
        with self._lock():
            history = self._load_document()
            strategy_container = self._upsert_date_container(history, date)
            raoeo_data = strategy_container.setdefault("raoeo", {"orders": []})
            results = raoeo_data.setdefault("cash_funding_results", [])
            correlation_id = record.get("correlation_id")
            existing = next(
                (
                    index
                    for index, previous in enumerate(results)
                    if correlation_id and previous.get("correlation_id") == correlation_id
                ),
                None,
            )
            if existing is None:
                results.append(record)
            else:
                prev = results[existing]
                results[existing] = (
                    merge_order_lifecycle_fields(prev, record)
                    if isinstance(prev, dict)
                    else record
                )
            if not self._save(history[:200]):
                raise StrategyHistoryPersistenceError("Failed to save cash funding history.")
            return results
