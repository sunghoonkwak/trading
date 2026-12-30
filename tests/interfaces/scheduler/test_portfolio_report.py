import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))


def test_comparison_stats_uses_injected_exchange_rate_fallback(tmp_path):
    from infrastructure.portfolio.history_store import FilePortfolioHistoryStore
    from interfaces.scheduler import portfolio_runner as scheduler_portfolio

    store = FilePortfolioHistoryStore(str(tmp_path))
    past_file = tmp_path / "portfolio_20260101.json"
    past_file.write_text(
        json.dumps(
            {
                "holdings": [
                    {"ticker": "AAPL", "qty": 1, "cur_price": 1},
                ],
                "cash_holdings": [],
            }
        ),
        encoding="utf-8",
    )

    current_data = {
        "holdings": [
            {"ticker": "AAPL", "qty": 1, "cur_price": 10},
        ],
        "cash_holdings": [],
    }

    result = scheduler_portfolio.get_comparison_stats(
        current_data,
        [str(past_file)],
        str(tmp_path / "portfolio_20260102.json"),
        1000,
        load_snapshot=store.load_snapshot,
    )

    assert "+9 k" in result


def test_comparison_stats_treats_alphanumeric_krx_symbol_as_krw(tmp_path):
    from infrastructure.portfolio.history_store import FilePortfolioHistoryStore
    from interfaces.scheduler import portfolio_runner as scheduler_portfolio

    store = FilePortfolioHistoryStore(str(tmp_path))
    past_file = tmp_path / "portfolio_20260101.json"
    past_file.write_text(
        json.dumps(
            {
                "holdings": [
                    {"ticker": "0101N0", "qty": 1, "cur_price": 10000},
                ],
                "cash_holdings": [],
            }
        ),
        encoding="utf-8",
    )

    current_data = {
        "holdings": [
            {"ticker": "0101N0", "qty": 1, "cur_price": 15000},
        ],
        "cash_holdings": [],
    }

    result = scheduler_portfolio.get_comparison_stats(
        current_data,
        [str(past_file)],
        str(tmp_path / "portfolio_20260102.json"),
        1000,
        load_snapshot=store.load_snapshot,
    )

    assert "+5 k" in result


def test_daily_portfolio_report_includes_kis_and_toss_usd_cash(tmp_path, monkeypatch):
    from datetime import datetime

    from infrastructure.portfolio.history_store import FilePortfolioHistoryStore
    from interfaces.scheduler import portfolio_runner as scheduler_portfolio
    from interfaces.telegram.portfolio_formatter import format_portfolio_summary

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 6, 7, 0, 0)  # Tuesday

    monkeypatch.setattr(scheduler_portfolio, "datetime", FixedDatetime)

    portfolio_data = {
        "total_value_usd": 52_000.0,
        "exchange_rate": 1400.0,
        "stats": {
            "us_stock_usd": 50_000.0,
            "us_cash_usd": 2_000.0,
            "us_pct": 100.0,
            "us_cash_ratio": 3.8,
            "kr_stock_krw": 0.0,
            "kr_cash_krw": 0.0,
            "kr_pct": 0.0,
            "kr_cash_ratio": 0.0,
            "total_cash_usd": 2_000.0,
            "total_stock_krw": 70_000_000.0,
            "total_cash_krw": 2_800_000.0,
        },
        "raw": {
            "accounts": [
                {"id": "acc_01", "name": "한국투자증권"},
                {"id": "acc_02", "name": "토스"},
            ],
            "cash_holdings": [
                {
                    "account_id": "acc_01",
                    "account_name": "한국투자증권",
                    "currency": "USD",
                    "amount": 1500.25,
                },
                {
                    "account_id": "acc_02",
                    "account_name": "토스",
                    "currency": "USD",
                    "amount": 499.75,
                },
            ],
        },
        "holdings": [],
    }

    class FakeReader:
        def get_portfolio_data(self):
            return portfolio_data

    sent_messages = []
    store = FilePortfolioHistoryStore(str(tmp_path))
    deps = scheduler_portfolio.SchedulerReportDependencies(
        history_store=store,
        default_exchange_rate=1400.0,
        get_fear_and_greed=lambda: 50.0,
    )

    scheduler_portfolio.run_daily_portfolio_report(
        FakeReader(),
        sent_messages.append,
        deps,
        format_portfolio_summary,
    )

    assert len(sent_messages) == 1
    assert "  USD Cash: KIS $1,500.25 | Toss $499.75" in sent_messages[0]
    saved_report = (tmp_path / "report_20260105.txt").read_text(encoding="utf-8")
    assert "  USD Cash: KIS $1,500.25 | Toss $499.75" in saved_report
