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

    with pytest.raises(ValueError, match="market"):
        list_stocks(market="KRX", access_token="token")

