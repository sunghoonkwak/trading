import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from application.gsheet_sync_service import GsheetSyncService
from domain.portfolio.gsheet_sync import SheetRowRecord


def test_preview_fails_closed_when_toss_or_gsheet_fetch_errors():
    service_toss_err = GsheetSyncService(
        fetch_toss=lambda: ({}, "Toss offline"),
        fetch_sheet_rows=lambda: ([], None),
        apply_sheet_updates=lambda _updates: 0,
        refresh_gsheet_cache=lambda: {"success": True},
    )
    res1 = service_toss_err.preview_toss_sync()
    assert res1.success is False
    assert "Toss offline" in (res1.error or "")

    service_sheet_err = GsheetSyncService(
        fetch_toss=lambda: ({"holdings": [], "asset_info": {}, "cash_holdings": []}, None),
        fetch_sheet_rows=lambda: ([], "Sheet unreachable"),
        apply_sheet_updates=lambda _updates: 0,
        refresh_gsheet_cache=lambda: {"success": True},
    )
    res2 = service_sheet_err.preview_toss_sync()
    assert res2.success is False
    assert "Sheet unreachable" in (res2.error or "")


def test_apply_writes_cell_updates_and_refreshes_cache():
    applied = []
    refreshed = []
    sheet_rows = [
        SheetRowRecord("USD", 4, "QQQM", "Invesco", 10.0, 200.0, "토스", False),
        SheetRowRecord("USD", 44, "달러예수금", "달러예수금", 100.0, 1.0, "토스", True),
    ]
    toss_data = {
        "holdings": [{"ticker": "QQQM", "name": "QQQM", "qty": 15.0, "avg_price": 205.0}],
        "asset_info": {"QQQM": {"currency": "USD"}},
        "cash_holdings": [{"currency": "USD", "amount": 250.5}],
    }
    service = GsheetSyncService(
        fetch_toss=lambda: (toss_data, None),
        fetch_sheet_rows=lambda: (sheet_rows, None),
        apply_sheet_updates=lambda updates: applied.append(updates) or sum(
            len(items) for items in updates.values()
        ),
        refresh_gsheet_cache=lambda: refreshed.append(True) or {"success": True, "error": None},
    )

    preview = service.preview_toss_sync()
    assert preview.success is True
    assert preview.plan is not None
    assert preview.plan.has_changes is True

    result = service.apply_toss_sync(preview.plan)
    assert result.success is True
    assert result.updated_rows == 2
    assert result.cache_refreshed is True
    assert refreshed == [True]
    assert applied == [
        {
            "USD": [
                {"range": "C4:D4", "values": [[15.0, 205.0]]},
                {"range": "C44", "values": [[250.5]]},
            ]
        }
    ]
