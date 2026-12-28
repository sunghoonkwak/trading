import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from infrastructure.gsheet import portfolio_source
from infrastructure.gsheet.portfolio_source import parse_worksheet_data


def test_gsheet_source_owns_the_portfolio_cache_lifecycle():
    from infrastructure.gsheet import portfolio_source
    from infrastructure.portfolio import integration

    assert hasattr(portfolio_source, "invalidate_portfolio_cache")
    assert hasattr(portfolio_source, "refresh_portfolio_cache")
    assert hasattr(portfolio_source, "get_cached_portfolio")
    assert not hasattr(integration, "_gsheet_cache")


class FakeWorksheet:
    def __init__(self, rows):
        self.rows = rows

    def get_all_values(self):
        return self.rows


def test_gsheet_connection_uses_composition_supplied_credential_path(monkeypatch):
    calls = {}

    class FakeClient:
        def open(self, name):
            calls["spreadsheet"] = name
            return self

        def worksheet(self, name):
            calls["worksheet"] = name
            return name

    monkeypatch.setattr(
        portfolio_source.Credentials,
        "from_service_account_file",
        lambda path, scopes: calls.update(path=path, scopes=scopes) or "credentials",
    )
    monkeypatch.setattr(
        portfolio_source.gspread,
        "authorize",
        lambda credentials: calls.update(credentials=credentials) or FakeClient(),
    )

    portfolio_source.configure_service_account_file("/private/service-account.json")
    assert portfolio_source.connect_google_sheet("USD") == "USD"
    portfolio_source.configure_service_account_file(None)

    assert calls["path"] == "/private/service-account.json"
    assert calls["credentials"] == "credentials"
    assert calls["spreadsheet"] == "financial portfolio"
    assert calls["worksheet"] == "USD"


def test_cash_only_gsheet_accounts_get_account_ids():
    worksheet = FakeWorksheet([
        ["ticker", "name", "qty", "avg_price", "investment", "account", "cur_price"],
        ["", "", "", "", "", "", ""],
        ["예수금", "예수금", "48824198", "", "", "CMA", ""],
        ["예수금", "예수금", "1028394", "", "", "CMA 보조", ""],
    ])

    parsed = parse_worksheet_data(worksheet, "KRW")

    assert parsed["accounts"] == {
        "CMA": {"name": "CMA"},
        "CMA 보조": {"name": "CMA 보조"},
    }
    assert parsed["cash_holdings"] == [
        {
            "account_name": "CMA",
            "account_key": "CMA",
            "amount": 48824198.0,
            "currency": "KRW",
        },
        {
            "account_name": "CMA 보조",
            "account_key": "CMA 보조",
            "amount": 1028394.0,
            "currency": "KRW",
        },
    ]


def test_gsheet_parser_ignores_sheet_current_price_column():
    worksheet = FakeWorksheet([
        ["ticker", "name", "qty", "avg_price", "investment", "account", "cur_price"],
        ["", "", "", "", "", "", ""],
        ["005930", "Samsung Electronics", "1", "70000", "", "ISA", "999999"],
    ])

    parsed = parse_worksheet_data(worksheet, "KRW")

    assert parsed["holdings"] == [
        {
            "account_key": "ISA",
            "ticker": "005930",
            "name": "Samsung Electronics",
            "qty": 1.0,
            "avg_price": 70000.0,
        }
    ]


def test_read_worksheet_rows_preserves_row_numbers_and_zero_qty_rows():
    class UnformattedWorksheet:
        def __init__(self, rows):
            self.rows = rows
            self.render_options = []

        def get_all_values(self, value_render_option=None):
            self.render_options.append(value_render_option)
            return self.rows

    worksheet = UnformattedWorksheet([
        ["", "", "", "", "", "", ""],
        ["", "계좌별 입력용", "", "", "", "", ""],
        ["ticker", "종목명", "보유 수량", "평균 단가", "투자금", "계좌", "현재가"],
        ["QQQM", "Invesco", 10, 201.2534, 2012.534, "토스", 210],
        ["SOXL", "Direxion", 0, 0, 0, "토스", 25],
        ["달러예수금", "", 500.5, 1, 500.5, "토스", ""],
    ])

    rows = portfolio_source.read_worksheet_rows(worksheet, "USD")

    assert worksheet.render_options == ["UNFORMATTED_VALUE"]
    assert [(r.row_number, r.ticker, r.qty, r.avg_price, r.is_cash) for r in rows] == [
        (4, "QQQM", 10.0, 201.2534, False),
        (5, "SOXL", 0.0, 0.0, False),
        (6, "달러예수금", 500.5, 1.0, True),
    ]


def test_apply_cell_updates_enforces_cd_numeric_guardrail(monkeypatch):
    import pytest

    calls = []

    class FakeWritableWorksheet:
        def batch_update(self, entries, value_input_option=None):
            calls.append((entries, value_input_option))

    class FakeSpreadsheet:
        def worksheet(self, name):
            assert name == "USD"
            return FakeWritableWorksheet()

    monkeypatch.setattr(
        portfolio_source,
        "connect_google_spreadsheet",
        lambda: FakeSpreadsheet(),
    )

    updated = portfolio_source.apply_cell_updates(
        {
            "USD": [
                {"range": "C4:D4", "values": [[12.0, 205.5]]},
                {"range": "C44", "values": [[750.25]]},
            ]
        }
    )

    assert updated == 2
    assert calls == [
        (
            [
                {"range": "C4:D4", "values": [[12.0, 205.5]]},
                {"range": "C44", "values": [[750.25]]},
            ],
            "RAW",
        )
    ]

    for bad_payload in (
        {"USD": [{"range": "E4", "values": [[100.0]]}]},
        {"USD": [{"range": "I4", "values": [[100.0]]}]},
        {"USD": [{"range": "C4:D5", "values": [[1.0, 2.0]]}]},
        {"USD": [{"range": "C4", "values": [["=SUM(A1:A2)"]]}]},
    ):
        with pytest.raises(ValueError):
            portfolio_source.apply_cell_updates(bad_payload)
