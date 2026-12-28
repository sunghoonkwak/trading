import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))


def test_market_prefix_helpers_use_shared_market_mapping(monkeypatch):
    from infrastructure import trading_configuration as trading_config
    from infrastructure.kis import market_codes

    monkeypatch.setattr(
        trading_config,
        "CONFIG",
        {
            "KR": [{"ticker": "005930", "name": "Samsung", "market": "KOSPI"}],
            "US": [{"ticker": "IBM", "name": "IBM", "market": "NYSE"}],
        },
    )

    assert market_codes.strip_market_prefix("DNYSIBM") == "IBM"
    assert trading_config.get_stock_info(market_codes.strip_market_prefix("DNYSIBM"))["ticker"] == "IBM"
    assert market_codes.get_kis_exchange_code("IBM") == "NYS"
    assert market_codes.get_kis_market_prefix("IBM") == "DNYSIBM"
    assert market_codes.get_kis_market_prefix("DNYSIBM") == "DNYSIBM"


def test_us_exchange_aliases_stay_aligned_across_config_and_kis_constants(monkeypatch):
    from infrastructure import trading_configuration as trading_config
    from infrastructure.kis import market_codes
    from infrastructure.kis.constants import EXCHANGE_CODE_MAP, US_EXCHANGE_CODES

    assert US_EXCHANGE_CODES == frozenset(
        {"NAS", "NASD", "NASDAQ", "NYS", "NYSE", "AMS", "AMEX"}
    )
    for alias in US_EXCHANGE_CODES:
        assert alias in EXCHANGE_CODE_MAP
        monkeypatch.setattr(
            trading_config,
            "CONFIG",
            {"KR": [], "US": [{"ticker": "TEST", "name": "Test", "market": alias}]},
        )
        assert market_codes.get_kis_exchange_code("TEST") in {"NAS", "NYS", "AMS"}


def test_event_message_json_preserves_message_text():
    from interfaces.web import server as web_server

    payload = json.loads(
        web_server._event_message_json(
            "ALT",
            'price "SOXL" \\ check',
            "09:30:00",
        )
    )

    assert payload == {
        "type": "ALT",
        "data": 'price "SOXL" \\ check',
        "time": "09:30:00",
    }


def test_quote_board_drives_display_order_and_market_split(monkeypatch):
    from infrastructure import trading_configuration as trading_config

    monkeypatch.setattr(
        trading_config,
        "CONFIG",
        {
            "quote_board": ["SOXL", "005930", "BLK", "SOXL", "0101N0"],
            "KR": [
                {"ticker": "005930", "name": "삼성전자", "market": "KOSPI"},
                {"ticker": "000660", "name": "SK하이닉스", "market": "KOSPI"},
            ],
            "US": [
                {"ticker": "BLK", "name": "BlackRock, Inc.", "market": "NYS"},
                {"ticker": "SOXL", "name": "SOXL ETF", "market": "AMS"},
                {"ticker": "AAPL", "name": "Apple Inc.", "market": "NAS"},
            ],
        },
    )

    board = trading_config.get_quote_board_stocks()
    assert [item["ticker"] for item in board] == ["SOXL", "005930", "BLK", "0101N0"]
    assert board[0]["name"] == "SOXL ETF"
    assert board[1]["market_group"] == "KR"
    assert board[3]["market_group"] == "KR"  # Inferred for unregistered alphanumeric KRX

    assert trading_config.get_enabled_tickers("US") == ["SOXL", "BLK"]
    assert trading_config.get_enabled_tickers("KR") == ["005930", "0101N0"]


def test_quote_board_falls_back_to_legacy_disabled_flag(monkeypatch):
    from infrastructure import trading_configuration as trading_config

    monkeypatch.setattr(
        trading_config,
        "CONFIG",
        {
            "KR": [{"ticker": "005930", "name": "삼성전자", "market": "KOSPI", "disabled": True}],
            "US": [
                {"ticker": "SOXL", "name": "SOXL", "market": "AMS", "disabled": False},
                {"ticker": "BLK", "name": "BLK", "market": "NYS", "disabled": True},
            ],
        },
    )

    assert trading_config.get_enabled_tickers("US") == ["SOXL"]
    assert trading_config.get_enabled_tickers("KR") == []
