"""Pure diff planner for synchronizing Toss holdings into Google Sheets."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from domain.portfolio.scope import TOSS_ACCOUNT_NAME

_VALUE_ABS_TOL = 1e-6


@dataclass(frozen=True)
class SheetRowRecord:
    """Normalized metadata for one editable worksheet row."""

    sheet_name: str
    row_number: int
    ticker: str
    name: str
    qty: float
    avg_price: float
    account_name: str
    is_cash: bool


@dataclass(frozen=True)
class CellChange:
    """Planned numeric cell update for one worksheet row (C and/or D only)."""

    sheet_name: str
    row_number: int
    ticker: str
    is_cash: bool
    is_sold_out: bool
    old_qty: float
    new_qty: float
    old_avg_price: float
    new_avg_price: float
    update_qty: bool
    update_avg_price: bool


@dataclass(frozen=True)
class UnregisteredHolding:
    """Positive Toss holding that has no matching row in Google Sheets."""

    sheet_name: str
    ticker: str
    name: str
    qty: float
    avg_price: float


@dataclass(frozen=True)
class GsheetSyncPlan:
    """Deterministic sync plan produced from worksheet rows and Toss state."""

    account_name: str
    changes: tuple[CellChange, ...]
    unregistered_holdings: tuple[UnregisteredHolding, ...]

    @property
    def has_changes(self) -> bool:
        return bool(self.changes)


def _is_same_number(left: float, right: float) -> bool:
    return math.isclose(left, right, rel_tol=0.0, abs_tol=_VALUE_ABS_TOL)


def _holding_currency(
    ticker: str,
    asset_info: Mapping[str, Mapping[str, Any]],
) -> str:
    info = asset_info.get(ticker) or asset_info.get(ticker.upper()) or {}
    return str(info.get("currency") or "USD").strip().upper()


def build_toss_sync_plan(
    sheet_rows: Iterable[SheetRowRecord],
    toss_source: Mapping[str, Any],
    *,
    account_name: str = TOSS_ACCOUNT_NAME,
) -> GsheetSyncPlan:
    """Compare Google Sheets rows for ``account_name`` against Toss API data.

    Rules:
    - Only rows whose normalized ``account_name`` exactly matches ``account_name``
      (e.g. ``"토스"``, never ``"토스 인선"``) are eligible for updates.
    - Stock rows update only quantity (col C) and average price (col D).
    - Sold-out stock rows (present in sheet, absent or <= 0 in Toss) are set to
      ``qty=0, avg_price=0`` without deleting the row.
    - Cash rows (``예수금``) update only quantity (col C), preserving col D.
    - Toss holdings with no matching sheet row are reported in
      ``unregistered_holdings`` instead of inserting rows.
    """
    target_account = account_name.strip()
    asset_info = toss_source.get("asset_info", {}) or {}

    toss_holdings: dict[tuple[str, str], dict[str, Any]] = {}
    for item in toss_source.get("holdings", []) or []:
        raw_ticker = str(item.get("ticker", "")).strip()
        if not raw_ticker:
            continue
        qty = float(item.get("qty", 0.0))
        if qty <= 0:
            continue
        currency = _holding_currency(raw_ticker, asset_info)
        key = (currency, raw_ticker.upper())
        toss_holdings[key] = {
            "ticker": raw_ticker,
            "name": str(item.get("name") or raw_ticker),
            "qty": qty,
            "avg_price": float(item.get("avg_price", 0.0)),
            "currency": currency,
        }

    toss_cash: dict[str, float] = {}
    for cash in toss_source.get("cash_holdings", []) or []:
        currency = str(cash.get("currency", "")).strip().upper()
        if not currency:
            continue
        amount = float(cash.get("amount", 0.0))
        if amount > 0:
            toss_cash[currency] = toss_cash.get(currency, 0.0) + amount

    changes: list[CellChange] = []
    seen_stock_keys: set[tuple[str, str]] = set()
    seen_cash_sheets: set[str] = set()

    for row in sheet_rows:
        if row.account_name.strip() != target_account:
            continue

        sheet_name = row.sheet_name.strip().upper()
        if row.is_cash:
            if sheet_name in seen_cash_sheets:
                raise ValueError(
                    f"Duplicate {target_account} cash row found in {sheet_name} sheet"
                )
            seen_cash_sheets.add(sheet_name)
            new_cash = toss_cash.get(sheet_name, 0.0)
            if not _is_same_number(row.qty, new_cash):
                changes.append(
                    CellChange(
                        sheet_name=sheet_name,
                        row_number=row.row_number,
                        ticker=row.ticker,
                        is_cash=True,
                        is_sold_out=False,
                        old_qty=row.qty,
                        new_qty=new_cash,
                        old_avg_price=row.avg_price,
                        new_avg_price=row.avg_price,
                        update_qty=True,
                        update_avg_price=False,
                    )
                )
            continue

        ticker_key = (sheet_name, row.ticker.strip().upper())
        if ticker_key in seen_stock_keys:
            raise ValueError(
                f"Duplicate {target_account} row for {row.ticker} in {sheet_name} sheet"
            )
        seen_stock_keys.add(ticker_key)

        matched = toss_holdings.get(ticker_key)
        if matched is not None:
            new_qty = matched["qty"]
            new_avg_price = matched["avg_price"]
            is_sold_out = False
        else:
            new_qty = 0.0
            new_avg_price = 0.0
            is_sold_out = True

        update_qty = not _is_same_number(row.qty, new_qty)
        update_avg_price = not _is_same_number(row.avg_price, new_avg_price)
        if update_qty or update_avg_price:
            changes.append(
                CellChange(
                    sheet_name=sheet_name,
                    row_number=row.row_number,
                    ticker=row.ticker,
                    is_cash=False,
                    is_sold_out=is_sold_out,
                    old_qty=row.qty,
                    new_qty=new_qty,
                    old_avg_price=row.avg_price,
                    new_avg_price=new_avg_price,
                    update_qty=update_qty,
                    update_avg_price=update_avg_price,
                )
            )

    unregistered = [
        UnregisteredHolding(
            sheet_name=currency,
            ticker=item["ticker"],
            name=item["name"],
            qty=item["qty"],
            avg_price=item["avg_price"],
        )
        for (currency, _symbol), item in sorted(toss_holdings.items())
        if (currency, _symbol) not in seen_stock_keys
    ]

    return GsheetSyncPlan(
        account_name=target_account,
        changes=tuple(changes),
        unregistered_holdings=tuple(unregistered),
    )


def build_cell_updates(plan: GsheetSyncPlan) -> dict[str, list[dict[str, Any]]]:
    """Convert a sync plan into worksheet-grouped A1 batch-update payloads.

    Only columns ``C`` (quantity) and ``D`` (average price) are ever targeted.
    """
    updates_by_sheet: dict[str, list[dict[str, Any]]] = {}
    for change in plan.changes:
        if change.row_number < 1:
            raise ValueError(f"Invalid row number: {change.row_number}")
        if change.update_qty and change.update_avg_price:
            cell_range = f"C{change.row_number}:D{change.row_number}"
            values = [[change.new_qty, change.new_avg_price]]
        elif change.update_qty:
            cell_range = f"C{change.row_number}"
            values = [[change.new_qty]]
        elif change.update_avg_price:
            cell_range = f"D{change.row_number}"
            values = [[change.new_avg_price]]
        else:
            continue

        updates_by_sheet.setdefault(change.sheet_name, []).append(
            {"range": cell_range, "values": values}
        )
    return updates_by_sheet
