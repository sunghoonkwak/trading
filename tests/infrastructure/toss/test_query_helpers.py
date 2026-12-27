import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))


@pytest.mark.parametrize(
    ("interval", "count", "message"),
    [
        ("5m", None, "interval"),
        ("1m", 0, "count"),
        ("1d", 201, "count"),
    ],
)
def test_get_candles_validates_interval_and_count(interval, count, message):
    from infrastructure.toss.rest.market_data import get_candles

    with pytest.raises(ValueError, match=message):
        get_candles(
            symbol="AAPL",
            interval=interval,
            count=count,
            access_token="token",
        )


def test_get_candles_builds_all_query_options(monkeypatch):
    from infrastructure.toss.rest import market_data

    captured = {}

    def fake_get_result(**kwargs):
        captured.update(kwargs)
        return {"items": []}

    monkeypatch.setattr(market_data, "get_result", fake_get_result)

    result = market_data.get_candles(
        symbol=" AAPL ",
        interval="1d",
        count=20,
        before="2026-07-09T00:00:00Z",
        adjusted=False,
        access_token="token",
        base_url="https://example.test/",
    )

    assert result == {"items": []}
    assert captured["url"] == (
        "https://example.test/api/v1/candles?"
        "symbol=AAPL&interval=1d&count=20&"
        "before=2026-07-09T00%3A00%3A00Z&adjusted=false"
    )
    assert captured["group"] == "MARKET_DATA_CHART"


@pytest.mark.parametrize(
    ("function_name", "country"),
    [
        ("get_kr_market_calendar", "KR"),
        ("get_us_market_calendar", "US"),
    ],
)
def test_market_calendar_builds_optional_date(
    monkeypatch,
    function_name,
    country,
):
    from infrastructure.toss.rest import market_info

    captured = {}
    monkeypatch.setattr(
        market_info,
        "get_result",
        lambda **kwargs: captured.update(kwargs) or {"days": []},
    )

    result = getattr(market_info, function_name)(
        access_token="token",
        date="2026-07-09",
        base_url="https://example.test/",
    )

    assert result == {"days": []}
    assert captured["url"] == (
        f"https://example.test/api/v1/market-calendar/{country}"
        "?date=2026-07-09"
    )
    assert captured["group"] == "MARKET_INFO"


@pytest.mark.parametrize(
    ("count", "message"),
    [(0, "between 1 and 50"), (51, "between 1 and 50")],
)
def test_get_trades_validates_count(count, message):
    from infrastructure.toss.rest.market_data import get_trades

    with pytest.raises(ValueError, match=message):
        get_trades(symbol="AAPL", count=count, access_token="token")


def test_get_trades_builds_query(monkeypatch):
    from infrastructure.toss.rest import market_data

    captured = {}
    monkeypatch.setattr(
        market_data,
        "get_result",
        lambda **kwargs: captured.update(kwargs) or [{"price": "200"}],
    )

    result = market_data.get_trades(
        symbol=" AAPL ",
        count=50,
        access_token="token",
        base_url="https://example.test",
    )

    assert result == [{"price": "200"}]
    assert captured["url"].endswith("/api/v1/trades?symbol=AAPL&count=50")
    assert captured["result_type"] is list


def test_get_price_limit_builds_query(monkeypatch):
    from infrastructure.toss.rest import market_data

    captured = {}
    monkeypatch.setattr(
        market_data,
        "get_result",
        lambda **kwargs: captured.update(kwargs) or {"upper": "300"},
    )

    result = market_data.get_price_limit(
        symbol=" AAPL ",
        access_token="token",
        base_url="https://example.test/",
    )

    assert result == {"upper": "300"}
    assert captured["url"] == (
        "https://example.test/api/v1/price-limits?symbol=AAPL"
    )
    assert captured["group"] == "MARKET_DATA"


def test_get_commissions_builds_account_request(monkeypatch):
    from infrastructure.toss import client
    from infrastructure.toss.rest.orders import get_commissions

    captured = {}

    def fake_request_json(api_request, **kwargs):
        captured["request"] = api_request
        captured.update(kwargs)
        return {"result": [{"market": "US"}]}

    monkeypatch.setattr(client, "request_json", fake_request_json)

    result = get_commissions(
        account_seq=7,
        access_token="token",
        base_url="https://example.test/",
    )

    assert result == [{"market": "US"}]
    assert captured["request"].full_url.endswith("/api/v1/commissions")
    assert captured["request"].headers["X-tossinvest-account"] == "7"
    assert captured["group"] == "ORDER_INFO"


def test_get_commissions_rejects_missing_result(monkeypatch):
    from infrastructure.toss import client
    from infrastructure.toss.rest.orders import get_commissions

    monkeypatch.setattr(
        client,
        "request_json",
        lambda *_args, **_kwargs: {"result": {}},
    )

    with pytest.raises(RuntimeError, match="result list"):
        get_commissions(
            account_seq=7,
            access_token="token",
        )


def test_get_order_encodes_id_and_builds_account_request(monkeypatch):
    from infrastructure.toss import client
    from infrastructure.toss.rest.orders import get_order

    captured = {}

    def fake_request_json(api_request, **kwargs):
        captured["request"] = api_request
        captured.update(kwargs)
        return {"result": {"id": "order/id"}}

    monkeypatch.setattr(client, "request_json", fake_request_json)

    result = get_order(
        order_id=" order/id ",
        account_seq=3,
        access_token="token",
        base_url="https://example.test",
    )

    assert result == {"id": "order/id"}
    assert captured["request"].full_url.endswith("/api/v1/orders/order%2Fid")
    assert captured["request"].headers["X-tossinvest-account"] == "3"
    assert captured["group"] == "ORDER_HISTORY"


def test_get_order_validates_id_and_result(monkeypatch):
    from infrastructure.toss import client
    from infrastructure.toss.rest.orders import get_order

    with pytest.raises(ValueError, match="order_id"):
        get_order(
            order_id=" ",
            account_seq=3,
            access_token="token",
        )

    monkeypatch.setattr(
        client,
        "request_json",
        lambda *_args, **_kwargs: {"result": []},
    )
    with pytest.raises(RuntimeError, match="result object"):
        get_order(
            order_id="id",
            account_seq=3,
            access_token="token",
        )


def test_get_sellable_quantity_builds_request_and_validates(monkeypatch):
    from infrastructure.toss import client
    from infrastructure.toss.rest.orders import get_sellable_quantity

    captured = {}

    def fake_request_json(api_request, **kwargs):
        captured["request"] = api_request
        captured.update(kwargs)
        return {"result": {"quantity": "5"}}

    monkeypatch.setattr(
        client,
        "request_json",
        fake_request_json,
    )

    result = get_sellable_quantity(
        account_seq=9,
        symbol=" AAPL ",
        access_token="token",
        base_url="https://example.test",
    )

    assert result == {"quantity": "5"}
    assert captured["request"].full_url.endswith(
        "/api/v1/sellable-quantity?symbol=AAPL",
    )
    assert captured["request"].headers["X-tossinvest-account"] == "9"

    with pytest.raises(ValueError, match="symbol"):
        get_sellable_quantity(
            account_seq=9,
            symbol=" ",
            access_token="token",
        )


def test_get_sellable_quantity_rejects_missing_result(monkeypatch):
    from infrastructure.toss import client
    from infrastructure.toss.rest.orders import get_sellable_quantity

    monkeypatch.setattr(
        client,
        "request_json",
        lambda *_args, **_kwargs: {"result": []},
    )

    with pytest.raises(RuntimeError, match="result object"):
        get_sellable_quantity(
            account_seq=9,
            symbol="AAPL",
            access_token="token",
        )


def test_modify_order_normalizes_body_and_encodes_id(monkeypatch):
    from infrastructure.toss.rest import orders

    captured = {}
    monkeypatch.setattr(
        orders,
        "post_json_result",
        lambda **kwargs: captured.update(kwargs) or {"id": "changed"},
    )

    result = orders.modify_order(
        order_id=" order/id ",
        account_seq=2,
        access_token="token",
        order_type="limit",
        quantity="3",
        price="200",
        confirm_high_value_order=True,
        base_url="https://example.test/",
    )

    assert result == {"id": "changed"}
    assert captured["url"].endswith("/api/v1/orders/order%2Fid/modify")
    assert captured["body"] == {
        "orderType": "LIMIT",
        "quantity": "3",
        "price": "200",
        "confirmHighValueOrder": True,
    }
