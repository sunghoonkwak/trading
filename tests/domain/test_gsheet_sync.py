import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from domain.portfolio.gsheet_sync import (
    SheetRowRecord,
    build_cell_updates,
    build_toss_sync_plan,
)


def _toss_source(holdings, cash_holdings=None):
    return {
        "accounts": {"토스": {"name": "토스"}},
        "holdings": holdings,
        "asset_info": {
            item["ticker"]: {
                "name": item.get("name", item["ticker"]),
                "currency": item.get("currency", "USD"),
            }
            for item in holdings
        },
        "cash_holdings": cash_holdings or [],
    }


def test_build_toss_sync_plan_isolates_exact_toss_account_and_updates_cd_only():
    sheet_rows = [
        SheetRowRecord("USD", 4, "QQQM", "Invesco", 10.0, 200.0, "토스", False),
        SheetRowRecord("USD", 5, "QLD", "ProShares", 5.0, 90.0, "토스", False),
        SheetRowRecord("USD", 15, "SOXL", "Direxion", 12.0, 30.0, "토스", False),
        SheetRowRecord("USD", 16, "TLT", "iShares", 0.0, 0.0, "토스", False),
        SheetRowRecord("USD", 32, "NVDA", "NVIDIA", 3.0, 100.0, "토스 인선", False),
        SheetRowRecord("USD", 44, "달러예수금", "달러예수금", 500.0, 1.0, "토스", True),
        SheetRowRecord("USD", 46, "달러예수금", "달러예수금", 200.0, 1.0, "토스 인선", True),
    ]
    toss = _toss_source(
        holdings=[
            {"ticker": "QQQM", "name": "QQQM", "qty": 12.0, "avg_price": 205.5, "currency": "USD"},
            {"ticker": "QLD", "name": "QLD", "qty": 5.0, "avg_price": 90.0, "currency": "USD"},
            {"ticker": "TSLA", "name": "Tesla", "qty": 2.0, "avg_price": 250.0, "currency": "USD"},
        ],
        cash_holdings=[
            {"account_name": "토스", "account_key": "토스", "amount": 750.25, "currency": "USD"},
            {"account_name": "토스", "account_key": "토스", "amount": 100000.0, "currency": "KRW"},
        ],
    )

    plan = build_toss_sync_plan(sheet_rows, toss)

    assert plan.has_changes is True
    assert [(c.row_number, c.ticker, c.is_sold_out, c.is_cash) for c in plan.changes] == [
        (4, "QQQM", False, False),
        (15, "SOXL", True, False),
        (44, "달러예수금", False, True),
    ]
    assert len(plan.unregistered_holdings) == 1
    assert plan.unregistered_holdings[0].ticker == "TSLA"

    updates = build_cell_updates(plan)
    assert updates == {
        "USD": [
            {"range": "C4:D4", "values": [[12.0, 205.5]]},
            {"range": "C15:D15", "values": [[0.0, 0.0]]},
            {"range": "C44", "values": [[750.25]]},
        ]
    }


def test_build_cell_updates_writes_only_changed_column_when_single_field_differs():
    sheet_rows = [
        SheetRowRecord("USD", 4, "QQQM", "Invesco", 10.0, 200.0, "토스", False),
        SheetRowRecord("USD", 5, "VOO", "Vanguard", 3.0, 500.0, "토스", False),
    ]
    toss = _toss_source(
        holdings=[
            {"ticker": "QQQM", "name": "QQQM", "qty": 11.0, "avg_price": 200.0, "currency": "USD"},
            {"ticker": "VOO", "name": "VOO", "qty": 3.0, "avg_price": 510.25, "currency": "USD"},
        ]
    )

    plan = build_toss_sync_plan(sheet_rows, toss)

    assert build_cell_updates(plan) == {
        "USD": [
            {"range": "C4", "values": [[11.0]]},
            {"range": "D5", "values": [[510.25]]},
        ]
    }


def test_build_toss_sync_plan_rejects_duplicate_toss_rows():
    sheet_rows = [
        SheetRowRecord("USD", 4, "QQQM", "Invesco", 10.0, 200.0, "토스", False),
        SheetRowRecord("USD", 5, "QQQM", "Invesco", 2.0, 210.0, "토스", False),
    ]

    with pytest.raises(ValueError, match="Duplicate 토스 row"):
        build_toss_sync_plan(sheet_rows, _toss_source([]))
