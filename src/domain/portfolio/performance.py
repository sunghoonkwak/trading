# -*- coding: utf-8 -*-
"""Pure portfolio performance comparison and top-mover calculations."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from domain.portfolio.processing import PortfolioProcessor

COMPARISON_PERIODS: tuple[tuple[str, int], ...] = (
    ("1 Day", -1),
    ("1 Week", -5),
    ("1 Month", -20),
)


@dataclass(frozen=True)
class PeriodDelta:
    """KRW and USD equity change against one historical snapshot."""

    label: str
    diff_krw: float
    pct_krw: float
    diff_usd: float
    pct_usd: float


@dataclass(frozen=True)
class MoverStat:
    """Single-day price change for one ticker."""

    ticker: str
    name: str
    change_pct: float


@dataclass(frozen=True)
class PerformanceComparison:
    """Structured multi-period equity changes and top daily movers."""

    periods: tuple[PeriodDelta, ...]
    top_movers: tuple[MoverStat, ...]


def calculate_diff(current: float, previous: float) -> tuple[float, float]:
    """Calculate value difference and percentage change."""
    if previous == 0:
        return 0.0, 0.0
    diff = current - previous
    pct = (diff / previous) * 100
    return diff, pct


def compute_top_movers(
    current_data: Mapping[str, Any],
    yesterday_data: Mapping[str, Any],
    *,
    limit: int = 3,
) -> tuple[MoverStat, ...]:
    """Compute the largest absolute price movers versus yesterday's snapshot."""
    curr_holdings = current_data.get("holdings", [])
    y_prices = {
        holding["ticker"]: holding.get("cur_price", 0)
        for holding in yesterday_data.get("holdings", [])
        if "ticker" in holding
    }

    unique_holdings: dict[str, Mapping[str, Any]] = {}
    for holding in curr_holdings:
        ticker = holding.get("ticker")
        if ticker and ticker not in unique_holdings:
            unique_holdings[ticker] = holding

    movers: list[MoverStat] = []
    for ticker, holding in unique_holdings.items():
        cur_p = holding.get("cur_price", 0)
        old_p = y_prices.get(ticker, 0)
        if old_p > 0:
            chg_pct = ((cur_p - old_p) / old_p) * 100
            movers.append(
                MoverStat(
                    ticker=ticker,
                    name=str(holding.get("name", ticker)),
                    change_pct=chg_pct,
                )
            )

    movers.sort(key=lambda item: abs(item.change_pct), reverse=True)
    return tuple(movers[:limit])


def compute_performance_comparison(
    current_data: Mapping[str, Any],
    period_snapshots: Sequence[tuple[str, Mapping[str, Any]]],
    yesterday_data: Optional[Mapping[str, Any]],
    *,
    default_exchange_rate: float,
    top_movers_limit: int = 3,
) -> PerformanceComparison:
    """Calculate multi-period equity deltas and top daily movers."""
    current_total_krw, current_total_usd = PortfolioProcessor.calculate_equity_totals(
        dict(current_data),
        default_exchange_rate=default_exchange_rate,
    )

    deltas: list[PeriodDelta] = []
    for label, past_data in period_snapshots:
        past_total_krw, past_total_usd = PortfolioProcessor.calculate_equity_totals(
            dict(past_data),
            default_exchange_rate=default_exchange_rate,
        )
        diff_krw, pct_krw = calculate_diff(current_total_krw, past_total_krw)
        diff_usd, pct_usd = calculate_diff(current_total_usd, past_total_usd)
        deltas.append(
            PeriodDelta(
                label=label,
                diff_krw=diff_krw,
                pct_krw=pct_krw,
                diff_usd=diff_usd,
                pct_usd=pct_usd,
            )
        )

    movers = (
        compute_top_movers(current_data, yesterday_data, limit=top_movers_limit)
        if yesterday_data is not None
        else ()
    )
    return PerformanceComparison(periods=tuple(deltas), top_movers=movers)
