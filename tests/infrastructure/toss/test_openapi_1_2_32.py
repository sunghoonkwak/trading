import json

import pytest


class _Response:
    def __init__(self, payload: object):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = 200
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


def test_get_transactions_builds_validated_query():
    from infrastructure.toss.get_transactions import get_transactions

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        captured["headers"] = dict(api_request.header_items())
        captured["timeout"] = timeout
        return _Response({"result": {"transactions": [], "nextCursor": None, "hasNext": False}})

    result = get_transactions(
        account_seq=7,
        access_token="token",
        transaction_types=["buy", "dividend", "fee"],
        date_from="2026-09-01",
        date_to="2026-09-30",
        cursor="cur-1",
        limit=50,
        base_url="https://example.test",
        urlopen=fake_urlopen,
    )

    assert result == {"transactions": [], "nextCursor": None, "hasNext": False}
    assert captured["url"] == (
        "https://example.test/api/v1/transactions?"
        "transactionTypes=BUY%2CDIVIDEND%2CFEE&from=2026-09-01&to=2026-09-30&"
        "cursor=cur-1&limit=50"
    )
    assert captured["headers"]["Authorization"] == "Bearer token"
    assert captured["headers"]["X-tossinvest-account"] == "7"
    assert captured["timeout"] == 10.0

    with pytest.raises(ValueError, match="sequence"):
        get_transactions(account_seq=7, access_token="token", transaction_types="BUY")
    with pytest.raises(ValueError, match="Unsupported transaction type"):
        get_transactions(account_seq=7, access_token="token", transaction_types=["BUY", ""])
    with pytest.raises(ValueError, match="date_from"):
        get_transactions(account_seq=7, access_token="token", date_from="2026/09/01")
    with pytest.raises(ValueError, match="later than"):
        get_transactions(
            account_seq=7,
            access_token="token",
            date_from="2026-10-01",
            date_to="2026-09-30",
        )
    with pytest.raises(ValueError, match="limit"):
        get_transactions(account_seq=7, access_token="token", limit=101)
    with pytest.raises(ValueError, match="limit"):
        get_transactions(account_seq=7, access_token="token", limit=True)


def test_get_investor_trading_rankings_builds_validated_query():
    from infrastructure.toss.get_rankings import get_investor_trading_rankings

    urls = []

    def fake_urlopen(api_request, timeout):
        urls.append(api_request.full_url)
        return _Response({"result": {"foreign": {}, "institution": {}, "individual": {}}})

    assert get_investor_trading_rankings(
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"foreign": {}, "institution": {}, "individual": {}}
    assert get_investor_trading_rankings(
        access_token="token",
        count=20,
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"foreign": {}, "institution": {}, "individual": {}}

    assert urls == [
        "https://example.test/api/v1/rankings/investor-trading",
        "https://example.test/api/v1/rankings/investor-trading?count=20",
    ]
    with pytest.raises(ValueError, match="count"):
        get_investor_trading_rankings(access_token="token", count=0)
    with pytest.raises(ValueError, match="count"):
        get_investor_trading_rankings(access_token="token", count=False)


def test_sector_helpers_build_validated_queries():
    from infrastructure.toss.get_sectors import (
        get_sector_detail,
        get_sector_etfs,
        get_sector_rankings,
        get_sector_stocks,
        get_sectors,
    )

    urls = []

    def fake_urlopen(api_request, timeout):
        urls.append(api_request.full_url)
        return _Response({"result": {"ok": True}})

    kwargs = {
        "access_token": "token",
        "base_url": "https://example.test",
        "urlopen": fake_urlopen,
    }
    assert get_sectors(**kwargs) == {"ok": True}
    assert get_sector_detail(sector_id="100", market_country="kr", **kwargs) == {"ok": True}
    assert get_sector_stocks(sector_id="100", market_country="us", **kwargs) == {"ok": True}
    assert get_sector_etfs(sector_id="100", market_country="KR", **kwargs) == {"ok": True}
    assert get_sector_rankings(
        ranking_type="top_gainers",
        market_country="us",
        duration="1mo",
        **kwargs,
    ) == {"ok": True}

    assert urls == [
        "https://example.test/api/v1/sectors",
        "https://example.test/api/v1/sectors/100?marketCountry=KR",
        "https://example.test/api/v1/sectors/100/stocks?marketCountry=US",
        "https://example.test/api/v1/sectors/100/etfs?marketCountry=KR",
        "https://example.test/api/v1/sectors/rankings?type=TOP_GAINERS&marketCountry=US&duration=1mo",
    ]

    with pytest.raises(ValueError, match="sector_id"):
        get_sector_detail(sector_id="../bad", market_country="KR", access_token="token")
    with pytest.raises(ValueError, match="market_country"):
        get_sector_stocks(sector_id="100", market_country="JP", access_token="token")
    with pytest.raises(ValueError, match="ranking_type"):
        get_sector_rankings(
            ranking_type="TOP_LOSERS",
            market_country="US",
            duration="1d",
            access_token="token",
        )
    with pytest.raises(ValueError, match="duration"):
        get_sector_rankings(
            ranking_type="TOP_GAINERS",
            market_country="US",
            duration="realtime",
            access_token="token",
        )


def test_stock_trading_trends_accepts_alphanumeric_krx_symbol():
    from infrastructure.toss.get_stock_trading_trends import get_stock_investor_trading

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        return _Response({"result": {"nextUntil": None, "records": []}})

    assert get_stock_investor_trading(
        symbol="0101N0",
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"nextUntil": None, "records": []}
    assert captured["url"] == "https://example.test/api/v1/stocks/0101N0/investor-trading"

    with pytest.raises(ValueError, match="symbol"):
        get_stock_investor_trading(symbol="GOOGLL", access_token="token")


def test_rate_limit_defaults_include_openapi_1_2_32_groups():
    from infrastructure.toss.rate_limit import DEFAULT_GROUP_LIMITS

    for group, expected in {
        "TRANSACTION": 5,
        "STOCK_ALL": 1,
        "STOCK_TRADING_TREND": 10,
        "MARKET_DATA": 15,
        "MARKET_DATA_CHART": 20,
        "RANKING": 5,
        "MARKET_INDICATOR_PRICE": 10,
        "MARKET_INDICATOR": 10,
        "MARKET_INDICATOR_CHART": 5,
        "SECTOR": 5,
        "SECTOR_RANKING": 5,
        "ORDER": 10,
        "CONDITIONAL_ORDER": 5,
        "CONDITIONAL_ORDER_HISTORY": 10,
    }.items():
        assert DEFAULT_GROUP_LIMITS[group] == expected


def test_create_order_supports_opg_time_in_force():
    from infrastructure.toss.create_order import create_order

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["body"] = json.loads(api_request.data)
        return _Response({"result": {"orderId": "ord-1"}})

    result = create_order(
        account_seq=1,
        access_token="token",
        symbol="005930",
        side="BUY",
        order_type="LIMIT",
        quantity="1",
        price="70000",
        time_in_force="opg",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    )
    assert result == {"orderId": "ord-1"}
    assert captured["body"]["timeInForce"] == "OPG"
