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
    from infrastructure.toss.rest.account import get_transactions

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
    from infrastructure.toss.rest.stocks import get_investor_trading_rankings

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
    from infrastructure.toss.rest.stocks import (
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
    from infrastructure.toss.rest.stocks import get_stock_investor_trading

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
    from infrastructure.toss.rest.orders import create_order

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


def test_get_stock_warnings_validates_symbol_and_returns_list():
    from infrastructure.toss.rest.stocks import get_stock_warnings

    captured = {}

    def fake_urlopen(api_request, timeout):
        captured["url"] = api_request.full_url
        captured["headers"] = dict(api_request.header_items())
        return _Response(
            {
                "result": [
                    {
                        "warningType": "OVERHEATED",
                        "exchange": "KRX",
                        "startDate": "2026-03-20",
                        "endDate": "2026-03-27",
                    }
                ]
            }
        )

    warnings = get_stock_warnings(
        symbol=" 0101N0 ",
        access_token="token",
        base_url="https://example.test",
        urlopen=fake_urlopen,
    )
    assert warnings[0]["warningType"] == "OVERHEATED"
    assert captured["url"] == "https://example.test/api/v1/stocks/0101N0/warnings"
    assert captured["headers"]["Authorization"] == "Bearer token"

    with pytest.raises(ValueError, match="symbol"):
        get_stock_warnings(symbol="../bad", access_token="token")


def test_toss_broker_optional_buy_warning_guard(monkeypatch):
    from domain.strategy.base import OrderSide, StrategyOrder
    from domain.strategy.constants import ORDER_TYPE_LIMIT
    from infrastructure.toss import broker as toss_broker

    submitted = []
    monkeypatch.setattr(toss_broker, "load_access_token", lambda: "token")
    monkeypatch.setattr(toss_broker, "get_default_account_seq", lambda _tok: 7)
    monkeypatch.setattr(
        toss_broker,
        "create_order",
        lambda **kwargs: submitted.append(kwargs) or {"orderId": "ord-1"},
    )

    buy_order = StrategyOrder(
        symbol="005930",
        side=OrderSide.BUY,
        quantity=1,
        price=70000,
        order_type=ORDER_TYPE_LIMIT,
    )
    sell_order = StrategyOrder(
        symbol="005930",
        side=OrderSide.SELL,
        quantity=1,
        price=70000,
        order_type=ORDER_TYPE_LIMIT,
    )

    # Disabled by default -> does not query warnings
    monkeypatch.delenv("TOSS_ENABLE_BUY_WARNING_GUARD", raising=False)
    monkeypatch.setattr(
        toss_broker,
        "get_stock_warnings",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("should not query")),
    )
    assert toss_broker.place_order(buy_order) == (True, "Success")
    assert len(submitted) == 1

    # Enabled + blocking warning -> blocks BUY without submitting
    monkeypatch.setenv("TOSS_ENABLE_BUY_WARNING_GUARD", "true")
    monkeypatch.setattr(
        toss_broker,
        "get_stock_warnings",
        lambda **_kwargs: [{"warningType": "VI_STATIC"}, {"warningType": "OVERHEATED"}],
    )
    ok, msg = toss_broker.place_order(buy_order)
    assert ok is False
    assert "OVERHEATED, VI_STATIC" in msg
    assert len(submitted) == 1

    # Enabled + SELL -> does not block sells
    assert toss_broker.place_order(sell_order) == (True, "Success")
    assert len(submitted) == 2

    # Enabled + empty warnings -> submits BUY
    monkeypatch.setattr(toss_broker, "get_stock_warnings", lambda **_kwargs: [])
    assert toss_broker.place_order(buy_order) == (True, "Success")
    assert len(submitted) == 3

    # Enabled + warnings API failure -> fails closed
    monkeypatch.setattr(
        toss_broker,
        "get_stock_warnings",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("warnings down")),
    )
    ok, msg = toss_broker.place_order(buy_order)
    assert ok is False
    assert "warnings down" in msg
    assert len(submitted) == 3


def test_toss_broker_captures_order_id_and_reconciles_order_details(monkeypatch):
    from domain.strategy.base import OrderSide, StrategyOrder
    from infrastructure.toss import broker as toss_broker

    monkeypatch.delenv("TOSS_ENABLE_BUY_WARNING_GUARD", raising=False)
    monkeypatch.setattr(toss_broker, "load_access_token", lambda: "token")
    monkeypatch.setattr(toss_broker, "get_default_account_seq", lambda _tok: 7)
    monkeypatch.setattr(
        toss_broker,
        "create_order",
        lambda **_kw: {"orderId": "toss-opaque-123", "clientOrderId": "corr-1"},
    )

    order = StrategyOrder(
        symbol="SOXL",
        side=OrderSide.BUY,
        quantity=2,
        price=25.0,
        correlation_id="corr-1",
    )
    assert toss_broker.place_order(order) == (True, "Success")
    assert order.broker_order_id == "toss-opaque-123"

    monkeypatch.setattr(
        toss_broker,
        "get_order",
        lambda **_kw: {
            "orderId": "toss-opaque-123",
            "status": "FILLED",
            "orderedAt": "2026-12-28T23:30:00+09:00",
            "canceledAt": None,
            "execution": {
                "filledQuantity": "2",
                "averageFilledPrice": "24.85",
                "filledAmount": "49.7",
                "commission": "0.05",
                "tax": "0",
                "filledAt": "2026-12-29T06:00:01+09:00",
            },
        },
    )
    events = toss_broker.fetch_order_lifecycle_events(
        [{"broker_order_id": "toss-opaque-123"}]
    )
    assert len(events) == 1
    assert events[0].event_type == "FILL"
    assert events[0].filled_qty == 2.0
    assert events[0].filled_price == 24.85
    assert events[0].filled_amount == 49.7
    assert events[0].commission == 0.05
    assert events[0].filled_at == "2026-12-29T06:00:01+09:00"
