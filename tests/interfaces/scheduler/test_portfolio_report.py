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
