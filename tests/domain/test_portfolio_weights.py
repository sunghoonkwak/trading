import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from domain.portfolio.weights import (
    calculate_current_group_weights,
    calculate_target_weights,
    get_cash_weight,
)


def _weight_diff_dependencies(weight_diffs, config, portfolio):
    return weight_diffs.WeightDiffDependencies(
        get_portfolio_data=lambda _scope: portfolio,
        load_weights=lambda: config,
        get_cash_weight=get_cash_weight,
        get_fear_and_greed=lambda: 50,
        fetch_price=lambda _ticker: 0.0,
    )


def test_satellite_group_uses_core_score_without_expanding_base():
    config = {
        "cash_strategy": {"min": 0.1, "mid": 0.2, "max": 0.3},
        "core": [
            {
                "type": "group",
                "name": "Nasdaq100",
                "score": 120,
                "main_ticker": "QQQM",
                "constituents": ["QQQ"],
            },
            {
                "type": "group",
                "name": "S&P500",
                "score": 40,
                "main_ticker": "VOO",
                "constituents": [],
            },
            {
                "type": "group",
                "name": "Dividend",
                "score": 20,
                "main_ticker": "SCHD",
                "constituents": [],
            },
        ],
        "satellites": [
            {
                "type": "group",
                "name": "Bonds",
                "ratio": 0.1,
                "main_ticker": "TLTW",
                "constituents": ["TLT"],
            }
        ],
    }

    targets, total_score, cash_weight = calculate_target_weights({}, config, 50)

    assert cash_weight == pytest.approx(0.2)
    assert total_score == pytest.approx(180)
    assert targets["QQQM"] == pytest.approx((120 / 180) * 0.8)
    assert "TLTW" not in targets


def test_satellite_individuals_and_weighted_split_use_core_score():
    config = {
        "cash_strategy": {"min": 0.1, "mid": 0.2, "max": 0.3},
        "core": [
            {
                "type": "group",
                "name": "Nasdaq100",
                "score": 120,
                "main_ticker": "QQQM",
                "constituents": [],
            },
            {
                "type": "group",
                "name": "S&P500",
                "score": 40,
                "main_ticker": "VOO",
                "constituents": [],
            },
            {
                "type": "group",
                "name": "Dividend",
                "score": 20,
                "main_ticker": "SCHD",
                "constituents": [],
            },
        ],
        "satellites": [
            {"type": "individual", "ticker": "TSM", "ratio": 0.1},
            {
                "type": "strategy",
                "name": "KR_DIV",
                "strategy": "weighted_split",
                "ratio": 0.2,
                "constituents": [
                    {"ticker": "005385", "weight": 1},
                    {"ticker": "086790", "weight": 3},
                ],
            },
        ],
    }

    targets, total_score, _ = calculate_target_weights({}, config, 50)

    assert total_score == pytest.approx(234)
    assert targets["TSM"] == pytest.approx((18 / 234) * 0.8)
    kr_div_target = (36 / 234) * 0.8
    assert targets["005385"] == pytest.approx(kr_div_target * 0.25)
    assert targets["086790"] == pytest.approx(kr_div_target * 0.75)
    assert "KR_DIV" not in targets


def test_current_group_weights_merge_core_and_satellite_constituents():
    config = {
        "core": [
            {
                "type": "group",
                "name": "Nasdaq100",
                "score": 120,
                "main_ticker": "QQQM",
                "constituents": ["QQQ"],
            }
        ],
        "satellites": [
            {
                "type": "group",
                "name": "Bonds",
                "ratio": 0.1,
                "main_ticker": "TLTW",
                "constituents": ["TLT"],
            }
        ],
    }

    merged = calculate_current_group_weights(
        {"QQQM": 0.1, "QQQ": 0.2, "TLTW": 0.03, "TLT": 0.04},
        config,
    )

    assert merged["QQQM"] == pytest.approx(0.3)
    assert merged["TLTW"] == pytest.approx(0.07)
    assert "QQQ" not in merged
    assert "TLT" not in merged


def test_extreme_fear_leverage_allocation_still_applies():
    config = {
        "cash_strategy": {"min": 0.1, "mid": 0.2, "max": 0.3},
        "core": [
            {
                "type": "individual",
                "ticker": "SCHD",
                "score": 100,
            }
        ],
        "satellites": [],
    }

    targets, _, cash_weight = calculate_target_weights({}, config, 10)

    assert cash_weight == pytest.approx(0.1)
    assert targets["SCHD"] == pytest.approx(0.8)
    assert targets["SOXL"] == pytest.approx(0.05)
    assert targets["TQQQ"] == pytest.approx(0.05)


def test_weight_diffs_merge_non_bonds_group_constituents():
    from application import portfolio_weight_service as weight_diffs

    dependencies = weight_diffs.WeightDiffDependencies(
        get_portfolio_data=lambda scope="all": {
            "merged_data": {
                "TLTW": {
                    "name": "TLTW",
                    "type": "STOCK",
                    "cur_price": 30,
                    "currency": "USD",
                    "current_value_usd": 300,
                },
                "TLT": {
                    "name": "TLT",
                    "type": "STOCK",
                    "cur_price": 90,
                    "currency": "USD",
                    "current_value_usd": 400,
                },
            },
            "total_value_usd": 10000,
            "targets": {"TLTW": 0.05},
            "current_weights": {"TLTW": 0.03, "TLT": 0.04},
            "exchange_rate": 1.0,
        },
        load_weights=lambda: {
            "cash_strategy": {"min": 0.1, "mid": 0.2, "max": 0.3},
            "core": [],
            "satellites": [
                {
                    "type": "group",
                    "name": "Treasury",
                    "ratio": 0.1,
                    "main_ticker": "TLTW",
                    "constituents": ["TLT"],
                }
            ],
        },
        get_cash_weight=get_cash_weight,
        get_fear_and_greed=lambda: 50,
        fetch_price=lambda _ticker: 0.0,
    )

    diffs, _, _ = weight_diffs.get_weight_diffs("all", dependencies)

    assert {d["ticker"] for d in diffs} == {"TLTW"}
    assert diffs[0]["cur_w"] == pytest.approx(0.07)
    assert diffs[0]["tgt_w"] == pytest.approx(0.05)


def test_weight_diffs_exclude_bonds_group_and_count_it_as_cash():
    from application import portfolio_weight_service as weight_diffs

    config = {
        "cash_strategy": {"min": 0.1, "mid": 0.2, "max": 0.3},
        "core": [],
        "satellites": [
            {
                "type": "group",
                "name": "Bonds",
                "ratio": 0.1,
                "main_ticker": "TLTW",
                "constituents": ["TLT"],
            },
            {"type": "individual", "ticker": "TSM", "ratio": 0.1},
        ],
    }
    portfolio = {
            "merged_data": {
                "USD cash": {
                    "name": "USD cash",
                    "type": "CASH",
                    "current_value_usd": 1000,
                },
                "TLTW": {
                    "name": "TLTW",
                    "type": "STOCK",
                    "cur_price": 30,
                    "currency": "USD",
                    "current_value_usd": 300,
                },
                "TLT": {
                    "name": "TLT",
                    "type": "STOCK",
                    "cur_price": 90,
                    "currency": "USD",
                    "current_value_usd": 400,
                },
                "TSM": {
                    "name": "TSM",
                    "type": "STOCK",
                    "cur_price": 200,
                    "currency": "USD",
                    "current_value_usd": 500,
                },
            },
            "total_value_usd": 10000,
            "targets": {"TLTW": 0.05, "TSM": 0.10},
            "current_weights": {"USD cash": 0.10, "TLTW": 0.03, "TLT": 0.04, "TSM": 0.05},
            "exchange_rate": 1.0,
    }

    diffs, _, cash_info = weight_diffs.get_weight_diffs(
        "all", _weight_diff_dependencies(weight_diffs, config, portfolio)
    )

    assert {d["ticker"] for d in diffs} == {"TSM"}
    assert cash_info["current"] == pytest.approx(0.17)
    assert cash_info["target"] == pytest.approx(0.20)


def test_weight_diffs_include_group_value_and_main_ticker_trade_qty():
    from application import portfolio_weight_service as weight_diffs

    config = {
        "cash_strategy": {"min": 0.1, "mid": 0.2, "max": 0.3},
        "core": [
            {
                "type": "group",
                "name": "Nasdaq100",
                "score": 100,
                "main_ticker": "QQQM",
                "constituents": ["QQQ"],
            }
        ],
        "satellites": [],
    }
    portfolio = {
            "merged_data": {
                "QQQM": {
                    "name": "QQQM",
                    "type": "STOCK",
                    "cur_price": 200,
                    "currency": "USD",
                    "current_value_usd": 1000,
                },
                "QQQ": {
                    "name": "QQQ",
                    "type": "STOCK",
                    "cur_price": 500,
                    "currency": "USD",
                    "current_value_usd": 3000,
                },
            },
            "total_value_usd": 10000,
            "targets": {"QQQM": 0.60},
            "current_weights": {"QQQM": 0.10, "QQQ": 0.30},
            "exchange_rate": 1.0,
    }

    diffs, _, _ = weight_diffs.get_weight_diffs(
        "all", _weight_diff_dependencies(weight_diffs, config, portfolio)
    )

    assert len(diffs) == 1
    assert diffs[0]["ticker"] == "QQQM"
    assert diffs[0]["name"] == "Nasdaq100"
    assert diffs[0]["is_group"] is True
    assert diffs[0]["current_value_usd"] == pytest.approx(4000)
    assert diffs[0]["target_value_usd"] == pytest.approx(6000)
    assert diffs[0]["qty_diff"] == 10


def test_weight_diffs_uses_default_cash_strategy_and_exchange_rate_on_fallback():
    from application import portfolio_weight_service as weight_diffs

    portfolio = {
        "merged_data": {
            "005930": {
                "name": "Samsung",
                "type": "STOCK",
                "cur_price": 75000,
                "currency": "KRW",
                "current_value_usd": 0.0,
            }
        },
        "total_value_usd": 10000,
        "targets": {"005930": 0.10},
        "current_weights": {},
    }

    dependencies = weight_diffs.WeightDiffDependencies(
        get_portfolio_data=lambda _scope: portfolio,
        load_weights=lambda: (_ for _ in ()).throw(RuntimeError("missing")),
        get_cash_weight=get_cash_weight,
        get_fear_and_greed=lambda: 50,
        fetch_price=lambda _ticker: 0.0,
    )

    diffs, _, cash_info = weight_diffs.get_weight_diffs("all", dependencies)

    assert cash_info["target"] == pytest.approx(0.20)
    assert diffs[0]["qty_diff"] == 20


def test_portfolio_processor_equity_and_ticker_aggregation_helpers():
    from domain.portfolio.processing import PortfolioProcessor

    portfolio = {
        "metadata": {"exchange_rate": 1400.0},
        "asset_info": {"AAPL": {"currency": "USD"}},
        "accounts": [
            {"id": "acc_01", "name": "한국투자증권"},
            {"id": "acc_02", "name": "토스"},
        ],
        "holdings": [
            {
                "account_id": "acc_01",
                "ticker": "AAPL",
                "name": "Apple",
                "qty": 2,
                "avg_price": 100.0,
                "cur_price": 0.0,
            },
            {
                "account_id": "acc_02",
                "ticker": "AAPL",
                "name": "Apple",
                "qty": 3,
                "avg_price": 120.0,
                "cur_price": 150.0,
            },
        ],
        "cash_holdings": [{"currency": "USD", "amount": 50.0}],
    }

    total_krw, total_usd = PortfolioProcessor.calculate_equity_totals(portfolio)
    assert total_usd == pytest.approx(500.0)
    assert total_krw == pytest.approx(700000.0)

    detail = PortfolioProcessor.aggregate_ticker_holdings(portfolio, "aapl")
    assert detail["found"] is True
    assert detail["qty"] == 5
    assert detail["cur_price"] == 150.0
    assert detail["avg_price"] == pytest.approx(112.0)
    assert [a["account_name"] for a in detail["accounts"]] == ["한국투자증권", "토스"]

    avg_prices = PortfolioProcessor.calculate_average_prices(portfolio)
    assert avg_prices == {"AAPL": pytest.approx(112.0)}


def test_portfolio_processor_handles_missing_and_none_exchange_rate_consistently():
    from domain.portfolio.processing import PortfolioProcessor

    usd_only_none_rate = {
        "metadata": {"exchange_rate": None},
        "asset_info": {"AAPL": {"currency": "USD"}},
        "holdings": [
            {"ticker": "AAPL", "name": "Apple", "qty": 2, "avg_price": 100.0, "cur_price": 150.0}
        ],
        "cash_holdings": [{"currency": "USD", "amount": 50.0}],
    }

    merged, total_usd = PortfolioProcessor.merge_holdings(usd_only_none_rate)
    stats = PortfolioProcessor.calculate_stats(usd_only_none_rate)
    assert total_usd == pytest.approx(350.0)
    assert stats["total_usd"] == pytest.approx(350.0)
    assert merged["AAPL"]["current_value_krw"] == 0.0
    assert stats["total_krw"] == 0.0

    # calculate_equity_totals must also survive None in both metadata and top-level
    krw_fallback, usd_fallback = PortfolioProcessor.calculate_equity_totals(
        {**usd_only_none_rate, "exchange_rate": None}
    )
    assert usd_fallback == pytest.approx(350.0)
    assert krw_fallback == pytest.approx(350.0 * 1500.0)

    # Both merge_holdings and calculate_stats reject KRW assets without positive rate
    for bad_metadata in ({}, {"exchange_rate": None}, {"exchange_rate": 0.0}):
        krw_payload = {
            "metadata": bad_metadata,
            "asset_info": {"005930": {"currency": "KRW"}},
            "holdings": [
                {"ticker": "005930", "name": "Samsung", "qty": 1, "avg_price": 70000, "cur_price": 70000}
            ],
            "cash_holdings": [],
        }
        with pytest.raises(ValueError, match="positive exchange rate"):
            PortfolioProcessor.merge_holdings(krw_payload)
        with pytest.raises(ValueError, match="positive exchange rate"):
            PortfolioProcessor.calculate_stats(krw_payload)


def test_portfolio_processor_aligns_cur_price_between_merge_and_stats():
    from domain.portfolio.processing import PortfolioProcessor

    raw = {
        "metadata": {"exchange_rate": 1400.0},
        "asset_info": {
            "AAPL": {"currency": "USD"},
            "MSFT": {"currency": "USD"},
        },
        "holdings": [
            {"ticker": "AAPL", "name": "Apple", "qty": 2, "avg_price": 100.0, "cur_price": 0.0},
            {"ticker": "AAPL", "name": "Apple", "qty": 3, "avg_price": 120.0, "cur_price": 150.0},
            {"ticker": "MSFT", "name": "Microsoft", "qty": 1, "avg_price": 400.0},
        ],
        "cash_holdings": [],
    }

    merged, total_usd = PortfolioProcessor.merge_holdings(raw)
    stats = PortfolioProcessor.calculate_stats(raw)

    assert merged["AAPL"]["cur_price"] == pytest.approx(150.0)
    assert merged["MSFT"]["cur_price"] == pytest.approx(400.0)
    assert total_usd == pytest.approx(5 * 150.0 + 400.0)
    assert stats["total_usd"] == pytest.approx(total_usd)


def test_extract_broker_usd_cash_handles_present_zero_missing_and_other_accounts():
    from domain.portfolio.processing import PortfolioProcessor

    payload = {
        "raw": {
            "accounts": [
                {"id": "acc_01", "name": "한국투자증권"},
                {"id": "acc_02", "name": "토스"},
                {"id": "acc_03", "name": "ISA"},
            ],
            "cash_holdings": [
                {
                    "account_id": "acc_01",
                    "account_name": "한국투자증권",
                    "currency": "USD",
                    "amount": 1234.56,
                },
                {
                    "account_id": "acc_01",
                    "account_name": "한국투자증권",
                    "currency": "KRW",
                    "amount": 500000.0,
                },
                {
                    "account_id": "acc_02",
                    "currency": "USD",
                    "amount": 567.89,
                },
                {
                    "account_id": "acc_03",
                    "account_name": "ISA",
                    "currency": "USD",
                    "amount": 9999.0,
                },
            ],
        }
    }

    assert PortfolioProcessor.extract_broker_usd_cash(payload) == {
        "kis": pytest.approx(1234.56),
        "toss": pytest.approx(567.89),
    }

    # Broker present in accounts with $0 USD cash resolves to 0.0; absent broker resolves to None
    zero_and_missing = {
        "accounts": [{"id": "acc_01", "name": "한국투자증권"}],
        "cash_holdings": [
            {"account_id": "acc_01", "currency": "KRW", "amount": 100000.0}
        ],
    }
    assert PortfolioProcessor.extract_broker_usd_cash(zero_and_missing) == {
        "kis": 0.0,
        "toss": None,
    }

    # Minimal payload without accounts or cash_holdings returns None for both
    assert PortfolioProcessor.extract_broker_usd_cash({"stats": {}}) == {
        "kis": None,
        "toss": None,
    }
