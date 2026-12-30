# -*- coding: utf-8 -*-
"""Portfolio transformation helpers."""

import math
from collections.abc import Iterable, Mapping
from typing import Any, Dict, Optional, Tuple

from domain.portfolio.scope import (
    BROKER_ACCOUNT_NAMES,
    PORTFOLIO_SCOPE_KIS,
    PORTFOLIO_SCOPE_TOSS,
)
from domain.portfolio.symbols import is_kr_asset


class PortfolioProcessor:
    """Handles merging, statistics, and weight calculations for portfolio data."""

    @staticmethod
    def _resolve_exchange_rate(container: Mapping[str, Any]) -> float:
        """Parse a positive USD/KRW exchange rate or return 0.0 when unavailable."""
        raw_rate = container.get("exchange_rate")
        if raw_rate is None:
            return 0.0
        try:
            rate = float(str(raw_rate).replace(",", ""))
        except (TypeError, ValueError):
            return 0.0
        return rate if rate > 0 else 0.0

    @staticmethod
    def _holding_price(holding: Mapping[str, Any]) -> float:
        """Resolve a single holding's price, falling back to avg_price only if cur_price is absent."""
        raw_price = holding.get("cur_price")
        if raw_price is None:
            raw_price = holding.get("avg_price", 0.0)
        try:
            return float(raw_price or 0.0)
        except (TypeError, ValueError):
            return 0.0

    @classmethod
    def _resolve_ticker_prices(
        cls, holdings: Iterable[Mapping[str, Any]]
    ) -> Dict[str, float]:
        """Resolve a consistent per-ticker current price, preferring positive prices across accounts."""
        prices: Dict[str, float] = {}
        for holding in holdings:
            ticker = str(holding.get("ticker", ""))
            price = cls._holding_price(holding)
            if ticker not in prices or (prices[ticker] <= 0 and price > 0):
                prices[ticker] = price
        return prices

    @staticmethod
    def calculate_stats(raw_data: Dict) -> Dict:
        """Calculate USD/KRW totals and percentages with full breakdown."""
        metadata = raw_data.get("metadata", {})
        ex_rate = PortfolioProcessor._resolve_exchange_rate(metadata)

        asset_info = raw_data.get("asset_info", {})
        holdings = raw_data.get("holdings", [])
        cash_holdings = raw_data.get("cash_holdings", [])
        ticker_prices = PortfolioProcessor._resolve_ticker_prices(holdings)

        us_stock_usd = 0.0
        kr_stock_krw = 0.0
        for h in holdings:
            ticker = h.get("ticker", "")
            val = h.get("qty", 0) * ticker_prices.get(ticker, 0.0)
            if asset_info.get(ticker, {}).get("currency") == "KRW":
                kr_stock_krw += val
            else:
                us_stock_usd += val

        us_cash_usd = sum(
            c.get("amount", 0)
            for c in cash_holdings
            if c.get("currency") == "USD"
        )
        kr_cash_krw = sum(
            c.get("amount", 0)
            for c in cash_holdings
            if c.get("currency") == "KRW"
        )

        if (kr_stock_krw > 0 or kr_cash_krw > 0) and ex_rate <= 0:
            raise ValueError(
                "Cannot convert KRW portfolio values without a positive exchange rate"
            )

        us_stock_krw = us_stock_usd * ex_rate
        us_cash_krw = us_cash_usd * ex_rate
        kr_stock_usd = kr_stock_krw / ex_rate if ex_rate > 0 else 0.0
        kr_cash_usd = kr_cash_krw / ex_rate if ex_rate > 0 else 0.0

        total_stock_usd = us_stock_usd + kr_stock_usd
        total_cash_usd = us_cash_usd + kr_cash_usd
        total_stock_krw = us_stock_krw + kr_stock_krw
        total_cash_krw = us_cash_krw + kr_cash_krw

        total_usd = total_stock_usd + total_cash_usd
        total_krw = total_stock_krw + total_cash_krw

        us_pct = (
            (us_stock_usd + us_cash_usd) / total_usd * 100
            if total_usd > 0
            else 0
        )
        kr_pct = (
            (kr_stock_usd + kr_cash_usd) / total_usd * 100
            if total_usd > 0
            else 0
        )

        us_cash_ratio = (
            us_cash_usd / (us_stock_usd + us_cash_usd) * 100
            if (us_stock_usd + us_cash_usd) > 0
            else 0
        )
        kr_cash_ratio = (
            kr_cash_krw / (kr_stock_krw + kr_cash_krw) * 100
            if (kr_stock_krw + kr_cash_krw) > 0
            else 0
        )

        return {
            "us_stock_usd": us_stock_usd,
            "us_cash_usd": us_cash_usd,
            "us_stock_krw": us_stock_krw,
            "us_cash_krw": us_cash_krw,
            "kr_stock_krw": kr_stock_krw,
            "kr_cash_krw": kr_cash_krw,
            "kr_stock_usd": kr_stock_usd,
            "kr_cash_usd": kr_cash_usd,
            "total_stock_usd": total_stock_usd,
            "total_cash_usd": total_cash_usd,
            "total_stock_krw": total_stock_krw,
            "total_cash_krw": total_cash_krw,
            "total_usd": total_usd,
            "total_krw": total_krw,
            "us_pct": us_pct,
            "kr_pct": kr_pct,
            "us_cash_ratio": us_cash_ratio,
            "kr_cash_ratio": kr_cash_ratio,
        }

    @staticmethod
    def merge_holdings(raw_data: Dict) -> Tuple[Dict, float]:
        """Merge holdings by ticker and include cash as pseudo-tickers."""
        metadata = raw_data.get("metadata", {})
        ex_rate = PortfolioProcessor._resolve_exchange_rate(metadata)
        asset_info = raw_data.get("asset_info", {})
        holdings = raw_data.get("holdings", [])
        ticker_prices = PortfolioProcessor._resolve_ticker_prices(holdings)

        merged = {}
        total_usd = 0.0

        for h in holdings:
            ticker = h.get("ticker", "")
            info = asset_info.get(ticker, {})
            currency = info.get("currency", "USD")

            if ticker not in merged:
                merged[ticker] = {
                    "qty": 0.0,
                    "total_investment": 0.0,
                    "name": h.get("name", ticker),
                    "currency": currency,
                    "type": "STOCK",
                    "cur_price": ticker_prices.get(ticker, 0.0),
                }

            merged[ticker]["qty"] += h.get("qty", 0)
            merged[ticker]["total_investment"] += (
                h.get("qty", 0) * h.get("avg_price", 0)
            )

        for c in raw_data.get("cash_holdings", []):
            curr = c.get("currency", "USD")
            key = f"{curr} cash"
            if key not in merged:
                merged[key] = {
                    "qty": 0,
                    "cur_price": 1.0,
                    "name": key,
                    "currency": curr,
                    "type": "CASH",
                }
            merged[key]["qty"] += c.get("amount", 0)

        for data in merged.values():
            val_native = data["qty"] * data["cur_price"]
            if data["currency"] == "USD":
                data["current_value_usd"] = val_native
                data["current_value_krw"] = val_native * ex_rate
            else:
                if ex_rate <= 0:
                    raise ValueError(
                        "Cannot convert KRW portfolio values without a positive exchange rate"
                    )
                data["current_value_krw"] = val_native
                data["current_value_usd"] = val_native / ex_rate

            if data.get("type") == "CASH":
                data["avg_price"] = 1.0
                data["total_investment"] = data["qty"]
            elif data.get("qty", 0) > 0:
                data["avg_price"] = data.get("total_investment", 0.0) / data["qty"]
            else:
                data["avg_price"] = 0.0

            total_usd += data["current_value_usd"]

        return merged, total_usd

    @staticmethod
    def calculate_equity_totals(
        data: Mapping[str, Any],
        *,
        default_exchange_rate: float = 1500.0,
    ) -> Tuple[float, float]:
        """Calculate total portfolio equity in ``(KRW, USD)`` from raw or processed snapshots."""
        stats = data.get("stats", {})
        exchange_rate = PortfolioProcessor._resolve_exchange_rate(
            data.get("metadata", {})
        )
        if exchange_rate <= 0:
            exchange_rate = PortfolioProcessor._resolve_exchange_rate(data)
        if exchange_rate <= 0:
            exchange_rate = default_exchange_rate

        if "total_stock_krw" in stats and "total_cash_krw" in stats:
            total_krw = float(stats.get("total_stock_krw", 0) + stats.get("total_cash_krw", 0))
        else:
            total_krw = 0.0
            merged_data = data.get("merged_data", {})
            for holding in data.get("holdings", []):
                ticker = holding.get("ticker")
                currency = "USD"
                if ticker in merged_data and merged_data[ticker].get("currency"):
                    currency = merged_data[ticker]["currency"]
                else:
                    asset_info = data.get("asset_info", {}).get(ticker, {})
                    if is_kr_asset(
                        ticker=ticker,
                        currency=holding.get("currency") or asset_info.get("currency"),
                        market=holding.get("market") or asset_info.get("market"),
                    ):
                        currency = "KRW"
                val = holding.get("qty", 0) * holding.get("cur_price", 0)
                total_krw += val * exchange_rate if currency == "USD" else val

            for cash in data.get("cash_holdings", []):
                amount = cash.get("amount", 0)
                total_krw += amount * exchange_rate if cash.get("currency") == "USD" else amount

        if data.get("total_value_usd"):
            total_usd = float(data["total_value_usd"])
        elif "total_stock_usd" in stats and "total_cash_usd" in stats:
            total_usd = float(stats.get("total_stock_usd", 0) + stats.get("total_cash_usd", 0))
        elif exchange_rate and exchange_rate > 0:
            total_usd = total_krw / exchange_rate
        else:
            total_usd = 0.0

        return total_krw, total_usd

    @staticmethod
    def aggregate_ticker_holdings(data: Mapping[str, Any], ticker: str) -> Dict[str, Any]:
        """Aggregate per-account holdings for one ticker or asset name."""
        holdings = data.get("holdings", [])
        target = ticker.upper()
        matches = [h for h in holdings if str(h.get("ticker", "")).upper() == target]
        if not matches:
            matches = [h for h in holdings if str(h.get("name", "")).upper() == target]
        if not matches:
            return {"found": False}

        matched_ticker = matches[0].get("ticker", ticker)
        merged_info = data.get("merged_data", {}).get(matched_ticker, {})
        asset_info = data.get("asset_info", {}).get(matched_ticker, {})

        total_qty = sum(h.get("qty", 0) for h in matches)
        total_invest = sum(h.get("avg_price", 0) * h.get("qty", 0) for h in matches)
        total_stk_eval = sum(h.get("cur_price", 0) * h.get("qty", 0) for h in matches)
        avg_price = total_invest / total_qty if total_qty > 0 else 0
        cur_price = next(
            (h.get("cur_price", 0) for h in matches if h.get("cur_price", 0) > 0),
            matches[0].get("cur_price", 0),
        )
        pnl = total_stk_eval - total_invest
        pnl_rate = (pnl / total_invest * 100) if total_invest > 0 else 0

        currency = (
            "KRW"
            if is_kr_asset(
                ticker=matched_ticker,
                currency=(
                    matches[0].get("currency")
                    or merged_info.get("currency")
                    or asset_info.get("currency")
                ),
                market=matches[0].get("market") or asset_info.get("market"),
            )
            else "USD"
        )

        acc_map = {acc["id"]: acc["name"] for acc in data.get("accounts", [])}
        breakdown = []
        for match in matches:
            item = dict(match)
            acc_id = item.get("account_id")
            item["account_name"] = acc_map.get(acc_id, acc_id)
            breakdown.append(item)

        return {
            "found": True,
            "ticker": matches[0].get("ticker"),
            "name": matches[0].get("name"),
            "qty": total_qty,
            "avg_price": avg_price,
            "cur_price": cur_price,
            "total_val": total_stk_eval,
            "invested": total_invest,
            "pnl": pnl,
            "pnl_rate": pnl_rate,
            "currency": currency,
            "accounts": breakdown,
        }

    @staticmethod
    def calculate_average_prices(portfolio_payload: Mapping[str, Any]) -> Dict[str, float]:
        """Compute weighted average entry price per symbol from a portfolio payload."""
        holdings = portfolio_payload.get("holdings")
        if not isinstance(holdings, list):
            return {}

        totals: Dict[str, Tuple[float, float]] = {}
        for item in holdings:
            if not isinstance(item, Mapping):
                continue
            ticker = str(item.get("ticker", "")).strip().upper()
            if not ticker:
                continue
            try:
                qty = float(str(item.get("qty")).replace(",", ""))
                avg_price = float(str(item.get("avg_price")).replace(",", ""))
            except (TypeError, ValueError):
                continue
            if qty <= 0 or avg_price <= 0:
                continue
            prev_invest, prev_qty = totals.get(ticker, (0.0, 0.0))
            totals[ticker] = (prev_invest + avg_price * qty, prev_qty + qty)

        return {
            ticker: invest / qty
            for ticker, (invest, qty) in totals.items()
            if qty > 0 and invest > 0
        }

    @staticmethod
    def extract_broker_usd_cash(data: Mapping[str, Any]) -> Dict[str, Optional[float]]:
        """Extract per-broker USD cash balances for KIS and Toss.

        Returns ``{"kis": float | None, "toss": float | None}``. A broker maps
        to ``0.0`` when present in ``accounts`` or ``cash_holdings`` with no
        USD cash rows, and to ``None`` when absent from the payload.
        """
        raw_candidate = data.get("raw")
        raw: Mapping[str, Any] = (
            raw_candidate if isinstance(raw_candidate, Mapping) else data
        )
        raw_accounts = raw.get("accounts")
        accounts = raw_accounts if isinstance(raw_accounts, list) else data.get("accounts")
        if not isinstance(accounts, list):
            accounts = []

        raw_cash = raw.get("cash_holdings")
        cash_holdings = raw_cash if isinstance(raw_cash, list) else data.get("cash_holdings")
        if not isinstance(cash_holdings, list):
            cash_holdings = []

        result: Dict[str, Optional[float]] = {}
        for broker_key in (PORTFOLIO_SCOPE_KIS, PORTFOLIO_SCOPE_TOSS):
            account_name = BROKER_ACCOUNT_NAMES[broker_key]
            matching_ids: set[str] = set()
            has_account = False
            for account in accounts:
                if not isinstance(account, Mapping):
                    continue
                if str(account.get("name", "")).strip() == account_name:
                    has_account = True
                    acc_id = account.get("id")
                    if acc_id is not None:
                        matching_ids.add(str(acc_id))

            has_cash_entry = False
            usd_total = 0.0
            for cash in cash_holdings:
                if not isinstance(cash, Mapping):
                    continue
                cash_acc_id = cash.get("account_id")
                matches_broker = (
                    str(cash.get("account_name", "")).strip() == account_name
                    or str(cash.get("account_key", "")).strip() == account_name
                    or (cash_acc_id is not None and str(cash_acc_id) in matching_ids)
                )
                if not matches_broker:
                    continue
                has_cash_entry = True
                if str(cash.get("currency", "")).strip().upper() != "USD":
                    continue
                raw_amount = cash.get("amount")
                if isinstance(raw_amount, bool) or raw_amount is None:
                    continue
                try:
                    amount = float(str(raw_amount).replace(",", ""))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(amount):
                    usd_total += amount

            result[broker_key] = usd_total if (has_account or has_cash_entry) else None

        return result
