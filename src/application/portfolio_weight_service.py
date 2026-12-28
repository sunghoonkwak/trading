"""Application use case for group-aware portfolio weight differences."""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

from domain.portfolio.weights import (
    DEFAULT_CASH_STRATEGY,
    calculate_current_group_weights,
    extract_weight_groups,
)

DEFAULT_FALLBACK_EXCHANGE_RATE = 1500.0


@dataclass(frozen=True)
class WeightDiffDependencies:
    """Collaborators supplied by the composition root."""

    get_portfolio_data: Callable[[str], Dict[str, Any]]
    load_weights: Callable[[], Dict[str, Any]]
    get_cash_weight: Callable[[Any, Dict[str, Any]], float]
    get_fear_and_greed: Callable[[], Any]
    fetch_price: Callable[[str], float]
    default_exchange_rate: float = DEFAULT_FALLBACK_EXCHANGE_RATE


def get_weight_diffs(
    scope: str,
    dependencies: WeightDiffDependencies,
) -> Tuple[List[Dict], float, Dict]:
    """Calculate group-aware portfolio weight differences."""
    portfolio = dependencies.get_portfolio_data(scope)
    merged = portfolio.get("merged_data", {})
    total_usd = portfolio.get("total_value_usd", 0.0)
    targets = portfolio.get("targets", {})
    ex_rate = portfolio.get("exchange_rate") or dependencies.default_exchange_rate
    try:
        config = dependencies.load_weights() or {}
        group_info = extract_weight_groups(config)
    except Exception:
        config = {}
        group_info = extract_weight_groups(config)

    group_map = group_info["group_map"]
    group_names = group_info["group_names"]
    cash_groups = group_info["cash_groups"]
    constituents = group_info["constituents"]

    current_weights = calculate_current_group_weights(
        portfolio.get("current_weights", {}),
        config,
    )
    group_values = {
        main_ticker: (
            merged.get(main_ticker, {}).get("current_value_usd", 0.0)
            + sum(merged.get(ticker, {}).get("current_value_usd", 0.0) for ticker in members)
        )
        for main_ticker, members in group_map.items()
    }

    diffs = []
    tickers = (set(current_weights) | set(targets)) - constituents - cash_groups
    for ticker in tickers:
        if "cash" in ticker.lower():
            continue
        current_weight = current_weights.get(ticker, 0.0)
        target_weight = targets.get(ticker, 0.0)
        difference = target_weight - current_weight
        holding = merged.get(ticker, {})
        price = holding.get("cur_price", 0.0) or dependencies.fetch_price(ticker)
        quantity_difference = 0
        if price > 0:
            native_value = difference * total_usd
            if holding.get("currency") == "KRW":
                native_value *= ex_rate
            quantity_difference = int(native_value / price + (1e-9 if native_value >= 0 else -1e-9))
        diffs.append({
            "ticker": ticker,
            "name": group_names.get(ticker, holding.get("name", ticker)),
            "cur_w": current_weight,
            "tgt_w": target_weight,
            "diff": difference,
            "abs_diff": abs(difference),
            "qty_diff": quantity_difference,
            "is_group": ticker in group_map,
            "current_value_usd": group_values.get(ticker, holding.get("current_value_usd", 0.0)),
            "target_value_usd": target_weight * total_usd,
        })
    diffs.sort(key=lambda item: item["abs_diff"], reverse=True)
    current_cash = sum(item["current_value_usd"] for item in merged.values() if item["type"] == "CASH")
    current_cash += sum(group_values.get(ticker, 0.0) for ticker in cash_groups)
    target_cash = dependencies.get_cash_weight(
        dependencies.get_fear_and_greed(),
        config.get("cash_strategy") or DEFAULT_CASH_STRATEGY,
    )
    return diffs, total_usd, {
        "current": current_cash / total_usd if total_usd > 0 else 0,
        "target": target_cash,
    }
