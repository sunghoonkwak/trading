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


def test_list_stocks_builds_validated_query():
    from infrastructure.toss.list_stocks import list_stocks

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        captured["headers"] = dict(api_request.header_items())
        captured["timeout"] = timeout
        return _Response({"result": [{"symbol": "005930"}]})

    assert list_stocks(
        market="kospi",
        status="active",
        security_type="stock",
        common_share=True,
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == [{"symbol": "005930"}]
    assert captured["url"] == (
        "https://example.test/api/v1/stocks/all?market=KOSPI&status=ACTIVE&"
        "securityType=STOCK&commonShare=true"
    )
    assert captured["headers"] == {"Authorization": "Bearer token"}
    assert captured["timeout"] == 10.0

    assert list_stocks(
        market="KOSPI",
        common_share=False,
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == [{"symbol": "005930"}]
    assert captured["url"] == "https://example.test/api/v1/stocks/all?market=KOSPI&commonShare=false"
    with pytest.raises(ValueError, match="market"):
        list_stocks(market="KRX", access_token="token")
    with pytest.raises(ValueError, match="common_share"):
        list_stocks(
            market="KOSPI",
            common_share=1,
            access_token="token",
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )


def test_get_stock_investor_trading_builds_validated_query():
    from infrastructure.toss.get_stock_trading_trends import get_stock_investor_trading

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        return _Response({"result": {"nextUntil": None, "records": []}})

    assert get_stock_investor_trading(
        symbol="005930",
        count=20,
        until="2026-07-16",
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"nextUntil": None, "records": []}
    assert captured["url"] == (
        "https://example.test/api/v1/stocks/005930/investor-trading?"
        "count=20&until=2026-07-16"
    )

    with pytest.raises(ValueError, match="symbol"):
        get_stock_investor_trading(symbol="AAPL", access_token="token")
    with pytest.raises(ValueError, match="symbol"):
        get_stock_investor_trading(symbol="１２３４５６", access_token="token")
    with pytest.raises(ValueError, match="count"):
        get_stock_investor_trading(symbol="005930", count=101, access_token="token")
    with pytest.raises(ValueError, match="count"):
        get_stock_investor_trading(
            symbol="005930",
            count=True,
            access_token="token",
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )
    with pytest.raises(ValueError, match="count"):
        get_stock_investor_trading(
            symbol="005930",
            count=1.5,
            access_token="token",
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )


def test_get_stock_program_trades_builds_query():
    from infrastructure.toss.get_stock_trading_trends import get_stock_program_trades

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        return _Response({"result": {"nextUntil": "2026-07-15", "records": []}})

    assert get_stock_program_trades(
        symbol="005930",
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"nextUntil": "2026-07-15", "records": []}
    assert captured["url"] == "https://example.test/api/v1/stocks/005930/program-trades"


def test_get_stock_short_selling_builds_query():
    from infrastructure.toss.get_stock_trading_trends import get_stock_short_selling

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        return _Response({"result": {"nextUntil": None, "records": []}})

    assert get_stock_short_selling(
        symbol="005930",
        count=1,
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"nextUntil": None, "records": []}
    assert captured["url"] == (
        "https://example.test/api/v1/stocks/005930/short-selling?count=1"
    )


def test_get_stock_credit_trades_builds_query():
    from infrastructure.toss.get_stock_trading_trends import get_stock_credit_trades

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        return _Response({"result": {"nextUntil": None, "records": []}})

    assert get_stock_credit_trades(
        symbol="005930",
        until="2026-07-16",
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"nextUntil": None, "records": []}
    assert captured["url"] == (
        "https://example.test/api/v1/stocks/005930/credit-trades?until=2026-07-16"
    )


def test_get_stock_securities_lending_builds_query():
    from infrastructure.toss.get_stock_trading_trends import get_stock_securities_lending

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        return _Response({"result": {"nextUntil": None, "records": []}})

    assert get_stock_securities_lending(
        symbol="005930",
        count=100,
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    ) == {"nextUntil": None, "records": []}
    assert captured["url"] == (
        "https://example.test/api/v1/stocks/005930/securities-lending?count=100"
    )
