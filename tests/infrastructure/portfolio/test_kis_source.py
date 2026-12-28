import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))


def test_fetch_kis_portfolio_returns_empty_source_on_error(monkeypatch):
    from infrastructure.portfolio.kis_source import KisPortfolioSourceAdapter

    raw_data = {"exchange_rate": None, "error": "KIS unavailable"}
    alerts = []
    adapter = KisPortfolioSourceAdapter(
        alert_publisher=lambda message, level: alerts.append((message, level)),
    )
    monkeypatch.setattr(adapter, "fetch_account_data", lambda: raw_data)
    monkeypatch.setattr(
        KisPortfolioSourceAdapter,
        "_convert_kis_to_standard",
        staticmethod(
            lambda fetched: (_ for _ in ()).throw(
                AssertionError("conversion must be skipped")
            )
        ),
    )

    source, metadata = adapter.fetch()

    assert source == {
        "accounts": {},
        "holdings": [],
        "asset_info": {},
        "cash_holdings": [],
    }
    assert metadata is raw_data
    assert alerts == [
        ("[KIS] Fetching KIS API data...", "INFO"),
        ("KIS Error: KIS unavailable", "WARN"),
    ]
