import gzip
import io
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib import error, request

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))


class TossPortfolioApiTest(unittest.TestCase):
    def test_default_account_seq_is_cached_per_access_token(self):
        from infrastructure.toss.account_cache import (
            clear_default_account_cache,
            get_default_account_seq,
        )

        clear_default_account_cache()
        self.addCleanup(clear_default_account_cache)
        calls = []

        def fake_urlopen(request, timeout):
            calls.append((request.full_url, timeout))
            return _response(
                {
                    "result": [
                        {
                            "accountNo": "12345678901",
                            "accountSeq": 7,
                            "accountType": "BROKERAGE",
                        }
                    ]
                }
            )

        first = get_default_account_seq("access-token", urlopen=fake_urlopen)
        second = get_default_account_seq("access-token", urlopen=fake_urlopen)

        self.assertEqual(first, 7)
        self.assertEqual(second, 7)
        self.assertEqual(len(calls), 1)

    def test_get_holdings_sends_account_header(self):
        from infrastructure.toss.rest.account import get_holdings

        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["timeout"] = timeout
            return _response(
                {
                    "result": {
                        "items": [
                            {
                                "symbol": "005930",
                                "name": "삼성전자",
                                "quantity": "10",
                            }
                        ]
                    }
                }
            )

        holdings = get_holdings(
            account_seq=1,
            access_token="access-token",
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )

        self.assertEqual(captured["url"], "https://example.test/api/v1/holdings")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(captured["headers"]["X-tossinvest-account"], "1")
        self.assertEqual(captured["timeout"], 10.0)
        self.assertEqual(holdings["items"][0]["symbol"], "005930")

    def test_get_buying_power_sends_currency_and_account_header(self):
        from infrastructure.toss.rest.orders import get_buying_power

        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["timeout"] = timeout
            return _response(
                {"result": {"currency": "USD", "cashBuyingPower": "3500.5"}}
            )

        buying_power = get_buying_power(
            account_seq=1,
            currency="USD",
            access_token="access-token",
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )

        self.assertEqual(
            captured["url"],
            "https://example.test/api/v1/buying-power?currency=USD",
        )
        self.assertEqual(captured["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(captured["headers"]["X-tossinvest-account"], "1")
        self.assertEqual(captured["timeout"], 10.0)
        self.assertEqual(buying_power["cashBuyingPower"], "3500.5")


class TossAuthTest(unittest.TestCase):
    def test_load_config_reads_credentials_file(self):
        from cryptography.fernet import Fernet

        from infrastructure.credentials import generate_key_from_password, load_credentials
        from infrastructure.toss.auth import configure_auth_configuration, load_config

        config_root = self._temporary_directory()
        (config_root / "password.txt").write_text("test-password\n", encoding="utf-8")
        fernet = Fernet(generate_key_from_password("test-password"))
        (config_root / "credentials.enc").write_bytes(
            fernet.encrypt(
                b"kis-key,kis-secret,hts-id,dummy-client-id,dummy-client-secret"
            )
        )

        configure_auth_configuration(
            config_root=config_root,
            credentials_loader=load_credentials,
        )
        config = load_config(config_root=config_root)

        self.assertEqual(config.client_id, "dummy-client-id")
        self.assertEqual(config.client_secret, "dummy-client-secret")
        self.assertEqual(config.base_url, "https://openapi.tossinvest.com")

    def test_issue_token_posts_form_urlencoded_request(self):
        from infrastructure.toss.auth import TossAuthConfig, issue_token

        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["data"] = request.data.decode("utf-8")
            captured["timeout"] = timeout
            return _response(
                {
                    "access_token": "issued-access-token",
                    "token_type": "Bearer",
                    "expires_in": 86400,
                }
            )

        token = issue_token(
            TossAuthConfig(
                client_id="client-id",
                client_secret="client-secret",
                base_url="https://example.test",
            ),
            urlopen=fake_urlopen,
        )

        self.assertEqual(captured["url"], "https://example.test/oauth2/token")
        self.assertEqual(
            captured["headers"]["Content-type"],
            "application/x-www-form-urlencoded",
        )
        self.assertEqual(
            captured["data"],
            "grant_type=client_credentials&client_id=client-id&client_secret=client-secret",
        )
        self.assertEqual(captured["timeout"], 10.0)
        self.assertEqual(token.access_token, "issued-access-token")

    def test_ensure_daily_token_issues_after_date_changes(self):
        from infrastructure.toss.auth import TossAuthConfig, TossToken, ensure_daily_token

        token_dir = self._temporary_directory()
        (token_dir / "TOSS20260611_235959.json").write_text(
            '{"access_token": "yesterday-token"}\n',
            encoding="utf-8",
        )

        calls = []

        def fake_issue(config):
            calls.append(config.client_id)
            return TossToken(
                access_token="new-token",
                token_type="Bearer",
                expires_in=86400,
            )

        token_path = ensure_daily_token(
            TossAuthConfig(client_id="client-id", client_secret="client-secret"),
            token_dir=token_dir,
            now=datetime(2026, 6, 12, 0, 1, tzinfo=timezone.utc),
            issue_token_func=fake_issue,
        )

        self.assertEqual(calls, ["client-id"])
        self.assertEqual(token_path.name, "TOSS20260612_000100.json")
        self.assertEqual(
            json.loads(token_path.read_text(encoding="utf-8"))["access_token"],
            "new-token",
        )

    def test_ensure_daily_token_reissues_expired_today_token(self):
        from infrastructure.toss.auth import TossAuthConfig, TossToken, ensure_daily_token

        token_dir = self._temporary_directory()
        (token_dir / "TOSS20260612_000403.json").write_text(
            json.dumps(
                {
                    "access_token": "expired-token",
                    "token_type": "Bearer",
                    "expires_in": 60,
                    "issued_at": "2026-06-12T00:04:03+00:00",
                    "expires_at": "2026-06-12T00:05:03+00:00",
                }
            ),
            encoding="utf-8",
        )

        calls = []

        def fake_issue(config):
            calls.append(config.client_id)
            return TossToken(
                access_token="new-token",
                token_type="Bearer",
                expires_in=86400,
            )

        token_path = ensure_daily_token(
            TossAuthConfig(client_id="client-id", client_secret="client-secret"),
            token_dir=token_dir,
            now=datetime(2026, 6, 12, 0, 36, tzinfo=timezone.utc),
            issue_token_func=fake_issue,
        )

        self.assertEqual(calls, ["client-id"])
        self.assertEqual(token_path.name, "TOSS20260612_003600.json")
        self.assertEqual(
            json.loads(token_path.read_text(encoding="utf-8"))["access_token"],
            "new-token",
        )

    def test_load_access_token_renews_expired_token(self):
        from infrastructure.toss.auth import TossAuthConfig, TossToken, load_access_token

        token_dir = self._temporary_directory()
        (token_dir / "TOSS20260612_000403.json").write_text(
            json.dumps(
                {
                    "access_token": "expired-token",
                    "token_type": "Bearer",
                    "expires_in": 86399,
                    "issued_at": "2026-06-12T00:04:03+09:00",
                    "expires_at": "2026-06-13T00:04:02+09:00",
                }
            ),
            encoding="utf-8",
        )

        def fake_issue(config):
            self.assertEqual(config.client_id, "client-id")
            return TossToken(
                access_token="renewed-token",
                token_type="Bearer",
                expires_in=86400,
            )

        access_token = load_access_token(
            token_dir=token_dir,
            config=TossAuthConfig(
                client_id="client-id",
                client_secret="client-secret",
            ),
            now=datetime(2026, 6, 13, 0, 36, tzinfo=timezone(timedelta(hours=9))),
            issue_token_func=fake_issue,
        )

        self.assertEqual(access_token, "renewed-token")
        self.assertEqual(
            json.loads((token_dir / "TOSS20260613_003600.json").read_text(
                encoding="utf-8",
            ))["access_token"],
            "renewed-token",
        )

    def test_refresh_access_token_reissues_and_reuses_fresh_token(self):
        from infrastructure.toss.auth import (
            TossAuthConfig,
            TossToken,
            refresh_access_token,
        )

        token_dir = self._temporary_directory()
        now = datetime(2026, 6, 13, 10, 0, tzinfo=timezone(timedelta(hours=9)))
        (token_dir / "TOSS20260613_090000.json").write_text(
            json.dumps(
                {
                    "access_token": "stale-token",
                    "token_type": "Bearer",
                    "expires_in": 86400,
                    "issued_at": "2026-06-13T09:00:00+09:00",
                    "expires_at": "2026-06-14T09:00:00+09:00",
                }
            ),
            encoding="utf-8",
        )

        issued = []

        def fake_issue(config):
            issued.append(config.client_id)
            return TossToken(
                access_token="fresh-token",
                token_type="Bearer",
                expires_in=86400,
            )

        cfg = TossAuthConfig(client_id="client-id", client_secret="client-secret")
        first = refresh_access_token(
            failed_token="stale-token",
            config=cfg,
            token_dir=token_dir,
            now=now,
            issue_token_func=fake_issue,
        )
        second = refresh_access_token(
            failed_token="stale-token",
            config=cfg,
            token_dir=token_dir,
            now=now,
            issue_token_func=fake_issue,
        )

        self.assertEqual(first, "fresh-token")
        self.assertEqual(second, "fresh-token")
        self.assertEqual(issued, ["client-id"])

    def _temporary_directory(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)


class TossOrderApiTest(unittest.TestCase):
    def test_create_order_preserves_fractional_market_sell_quantity(self):
        from infrastructure.toss.rest.orders import create_order

        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _response({"result": {"orderId": "order-1"}})

        result = create_order(
            account_seq=1,
            access_token="access-token",
            symbol="AAPL",
            side="SELL",
            order_type="MARKET",
            quantity="0.500001",
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )

        self.assertEqual(captured["url"], "https://example.test/api/v1/orders")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(captured["headers"]["X-tossinvest-account"], "1")
        self.assertEqual(captured["headers"]["Content-type"], "application/json")
        self.assertEqual(
            captured["body"],
            {
                "symbol": "AAPL",
                "side": "SELL",
                "orderType": "MARKET",
                "quantity": "0.500001",
            },
        )
        self.assertEqual(captured["timeout"], 10.0)
        self.assertEqual(result["orderId"], "order-1")

    def test_toss_broker_reads_usd_buying_power(self):
        from infrastructure.toss import broker as toss_broker

        calls = {}

        def fake_get_buying_power(**kwargs):
            calls.update(kwargs)
            return {"cashBuyingPower": "3500.5"}

        original_load = toss_broker.load_access_token
        original_account = toss_broker.get_default_account_seq
        original_buying_power = toss_broker.get_buying_power
        try:
            toss_broker.load_access_token = lambda: "access-token"
            toss_broker.get_default_account_seq = lambda access_token: 3
            toss_broker.get_buying_power = fake_get_buying_power

            amount = toss_broker.get_orderable_usd("AAPL", 200.0)
        finally:
            toss_broker.load_access_token = original_load
            toss_broker.get_default_account_seq = original_account
            toss_broker.get_buying_power = original_buying_power

        self.assertEqual(amount, 3500.5)
        self.assertEqual(
            calls,
            {
                "account_seq": 3,
                "currency": "USD",
                "access_token": "access-token",
            },
        )

    def test_toss_broker_rejects_malformed_buying_power(self):
        from infrastructure.toss import broker as toss_broker

        original_load = toss_broker.load_access_token
        original_account = toss_broker.get_default_account_seq
        original_buying_power = toss_broker.get_buying_power
        try:
            toss_broker.load_access_token = lambda: "access-token"
            toss_broker.get_default_account_seq = lambda access_token: 3
            toss_broker.get_buying_power = lambda **kwargs: {
                "cashBuyingPower": "not-a-number"
            }

            with self.assertRaisesRegex(RuntimeError, "cashBuyingPower is not numeric"):
                toss_broker.get_orderable_usd("AAPL", 200.0)
        finally:
            toss_broker.load_access_token = original_load
            toss_broker.get_default_account_seq = original_account
            toss_broker.get_buying_power = original_buying_power

    def test_toss_broker_maps_strategy_limit_order(self):
        from domain.strategy.base import OrderSide, StrategyOrder
        from domain.strategy.constants import ORDER_TYPE_LIMIT
        from infrastructure.toss import broker as toss_broker

        calls = {}

        def fake_create_order(**kwargs):
            calls.update(kwargs)
            return {"orderId": "order-1"}

        original_load = toss_broker.load_access_token
        original_account = toss_broker.get_default_account_seq
        original_create_order = toss_broker.create_order
        try:
            toss_broker.load_access_token = lambda: "access-token"
            toss_broker.get_default_account_seq = lambda access_token: 3
            toss_broker.create_order = fake_create_order

            success, message = toss_broker.place_order(
                StrategyOrder(
                    symbol="AAPL",
                    side=OrderSide.BUY,
                    quantity=2,
                    price=185.12,
                    order_type=ORDER_TYPE_LIMIT,
                )
            )
        finally:
            toss_broker.load_access_token = original_load
            toss_broker.get_default_account_seq = original_account
            toss_broker.create_order = original_create_order

        self.assertTrue(success)
        self.assertEqual(message, "Success")
        self.assertEqual(calls["account_seq"], 3)
        self.assertEqual(calls["access_token"], "access-token")
        self.assertEqual(calls["symbol"], "AAPL")
        self.assertEqual(calls["side"], "BUY")
        self.assertEqual(calls["order_type"], "LIMIT")
        self.assertEqual(calls["quantity"], "2")
        self.assertEqual(calls["price"], "185.12")
        self.assertNotIn("time_in_force", calls)

    def test_toss_broker_maps_strategy_loc_order(self):
        from domain.strategy.base import OrderSide, StrategyOrder
        from domain.strategy.constants import ORDER_TYPE_LOC
        from infrastructure.toss import broker as toss_broker

        calls = {}

        original_load = toss_broker.load_access_token
        original_account = toss_broker.get_default_account_seq
        original_create_order = toss_broker.create_order
        try:
            toss_broker.load_access_token = lambda: "access-token"
            toss_broker.get_default_account_seq = lambda access_token: 3
            toss_broker.create_order = lambda **kwargs: calls.update(kwargs) or {
                "orderId": "order-1"
            }

            success, message = toss_broker.place_order(
                StrategyOrder(
                    symbol="AAPL",
                    side=OrderSide.SELL,
                    quantity=2,
                    price=190.0,
                    order_type=ORDER_TYPE_LOC,
                )
            )
        finally:
            toss_broker.load_access_token = original_load
            toss_broker.get_default_account_seq = original_account
            toss_broker.create_order = original_create_order

        self.assertTrue(success)
        self.assertEqual(message, "Success")
        self.assertEqual(calls["side"], "SELL")
        self.assertEqual(calls["order_type"], "LIMIT")
        self.assertEqual(calls["time_in_force"], "CLS")

    def test_toss_broker_rejects_unknown_order_type_without_request(self):
        from domain.strategy.base import OrderSide, StrategyOrder
        from infrastructure.toss import broker as toss_broker

        original_load = toss_broker.load_access_token
        original_account = toss_broker.get_default_account_seq
        original_create_order = toss_broker.create_order
        try:
            toss_broker.load_access_token = lambda: self.fail(
                "unsupported order type must not load a Toss token"
            )
            toss_broker.get_default_account_seq = lambda access_token: self.fail(
                "unsupported order type must not look up a Toss account"
            )
            toss_broker.create_order = lambda **kwargs: self.fail(
                "unsupported order type must not reach Toss"
            )

            success, message = toss_broker.place_order(
                StrategyOrder(
                    symbol="AAPL",
                    side=OrderSide.BUY,
                    quantity=1,
                    price=185.12,
                    order_type="UNSUPPORTED",
                )
            )
        finally:
            toss_broker.load_access_token = original_load
            toss_broker.get_default_account_seq = original_account
            toss_broker.create_order = original_create_order

        self.assertFalse(success)
        self.assertIn("Unsupported Toss order type", message)

    def test_toss_broker_rejects_invalid_order_semantics_without_request(self):
        from domain.strategy.base import OrderSide, StrategyOrder
        from domain.strategy.constants import ORDER_TYPE_LIMIT, ORDER_TYPE_LOC
        from infrastructure.toss import broker as toss_broker

        invalid_cases = [
            (
                StrategyOrder("AAPL", OrderSide.BUY, 1, 0.0, order_type=ORDER_TYPE_LIMIT),
                "BUY order requires a positive limit price",
            ),
            (
                StrategyOrder("AAPL", OrderSide.SELL, 1, 0.0, order_type=ORDER_TYPE_LOC),
                "LOC order requires a positive limit price",
            ),
            (
                StrategyOrder("AAPL", OrderSide.SELL, 1, -5.0, order_type=ORDER_TYPE_LIMIT),
                "price cannot be negative",
            ),
            (
                StrategyOrder("AAPL", OrderSide.HOLD, 1, 100.0, order_type=ORDER_TYPE_LIMIT),
                "Unsupported Toss order side",
            ),
            (
                StrategyOrder("AAPL", OrderSide.BUY, 0, 100.0, order_type=ORDER_TYPE_LIMIT),
                "quantity must be positive",
            ),
        ]

        original_load = toss_broker.load_access_token
        try:
            toss_broker.load_access_token = lambda: self.fail(
                "invalid order must not load a Toss token"
            )
            for order, expected in invalid_cases:
                success, message = toss_broker.place_order(order)
                self.assertFalse(success)
                self.assertIn(expected, message)
        finally:
            toss_broker.load_access_token = original_load

    def test_toss_broker_reports_ambiguous_on_timeout(self):
        from domain.strategy.base import OrderSide, StrategyOrder
        from domain.strategy.constants import ORDER_TYPE_LIMIT
        from infrastructure.toss import broker as toss_broker
        from infrastructure.toss.client import TossTimeoutError

        original_load = toss_broker.load_access_token
        original_account = toss_broker.get_default_account_seq
        original_create_order = toss_broker.create_order
        try:
            toss_broker.load_access_token = lambda: "access-token"
            toss_broker.get_default_account_seq = lambda _token: 3

            def raise_timeout(**_kwargs):
                raise TossTimeoutError("Toss create order request timed out")

            toss_broker.create_order = raise_timeout
            success, message = toss_broker.place_order(
                StrategyOrder(
                    symbol="AAPL",
                    side=OrderSide.BUY,
                    quantity=1,
                    price=185.0,
                    order_type=ORDER_TYPE_LIMIT,
                    correlation_id="corr-123",
                )
            )
        finally:
            toss_broker.load_access_token = original_load
            toss_broker.get_default_account_seq = original_account
            toss_broker.create_order = original_create_order

        self.assertFalse(success)
        self.assertTrue(message.startswith("[AMBIGUOUS]"))
        self.assertIn("corr-123", message)

    def test_toss_client_raises_timeout_error_on_read_and_urlerror_timeout(self):
        from infrastructure.toss.client import TossTimeoutError, request_json

        class _TimedOutResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                raise TimeoutError("timed out reading body")

        api_req = request.Request("https://example.test/api/v1/orders", method="POST")

        with self.assertRaises(TossTimeoutError):
            request_json(
                api_req,
                group="ORDER",
                action_name="create order",
                timeout=1.0,
                urlopen=lambda _req, timeout: _TimedOutResponse(),
            )

        with self.assertRaises(TossTimeoutError):
            request_json(
                api_req,
                group="ORDER",
                action_name="create order",
                timeout=1.0,
                urlopen=lambda _req, timeout: (_ for _ in ()).throw(
                    error.URLError(TimeoutError("connect timed out"))
                ),
            )

    def test_cancel_order_posts_empty_json_body(self):
        from infrastructure.toss.rest.orders import cancel_order

        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _response({"result": {"orderId": "cancel-order"}})

        result = cancel_order(
            order_id="modified/order",
            account_seq=1,
            access_token="access-token",
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )

        self.assertEqual(
            captured["url"],
            "https://example.test/api/v1/orders/modified%2Forder/cancel",
        )
        self.assertEqual(captured["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(captured["headers"]["X-tossinvest-account"], "1")
        self.assertEqual(captured["headers"]["Content-type"], "application/json")
        self.assertEqual(captured["body"], {})
        self.assertEqual(captured["timeout"], 10.0)
        self.assertEqual(result["orderId"], "cancel-order")

    def test_get_orders_sends_open_order_filters(self):
        from infrastructure.toss.rest.orders import get_orders

        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["timeout"] = timeout
            return _response(
                {
                    "result": {
                        "orders": [{"orderId": "order-1", "symbol": "AAPL"}],
                        "nextCursor": None,
                        "hasNext": False,
                    }
                }
            )

        orders = get_orders(
            account_seq=1,
            status="OPEN",
            access_token="access-token",
            symbol="AAPL",
            limit=20,
            base_url="https://example.test",
            urlopen=fake_urlopen,
        )

        self.assertEqual(
            captured["url"],
            "https://example.test/api/v1/orders?status=OPEN&symbol=AAPL&limit=20",
        )
        self.assertEqual(captured["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(captured["headers"]["X-tossinvest-account"], "1")
        self.assertEqual(captured["timeout"], 10.0)
        self.assertEqual(orders["orders"][0]["orderId"], "order-1")


class TossRateLimitTest(unittest.TestCase):
    def test_request_json_respects_explicit_min_request_interval(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        clock = FakeClock()
        manager = TossRateLimitManager(
            min_request_interval=1.0,
            sleep_func=clock.sleep,
            monotonic_func=clock.monotonic,
        )
        request_times = []

        def fake_urlopen(api_request, timeout):
            request_times.append(clock.monotonic())
            return _response({"result": {"ok": True}})

        api_request = request.Request(
            "https://example.test/api/v1/orders",
            method="GET",
        )

        request_json(
            api_request,
            group="ORDER",
            action_name="orders",
            timeout=10.0,
            urlopen=fake_urlopen,
            rate_limiter=manager,
        )
        request_json(
            api_request,
            group="ORDER",
            action_name="orders",
            timeout=10.0,
            urlopen=fake_urlopen,
            rate_limiter=manager,
        )

        self.assertEqual(request_times, [0.0, 1.0])
        self.assertEqual(clock.sleeps, [1.0])

    def test_default_rate_limiter_uses_group_bucket_without_global_one_second_sleep(self):
        from infrastructure.toss.rate_limit import TossRateLimitManager

        clock = FakeClock()
        manager = TossRateLimitManager(
            sleep_func=clock.sleep,
            monotonic_func=clock.monotonic,
        )

        # MARKET_DATA default is 15 TPS: 3 rapid calls should not sleep.
        for _ in range(3):
            manager.wait("MARKET_DATA")
        # Independent group (MARKET_INFO) should also not sleep behind MARKET_DATA.
        manager.wait("MARKET_INFO")

        self.assertEqual(clock.sleeps, [])

    def test_order_info_peak_caps_limit_to_three_tps_during_kr_open(self):
        from infrastructure.toss.rate_limit import KST, TossRateLimitManager

        clock = FakeClock()
        peak_time = datetime(2026, 6, 15, 9, 5, tzinfo=KST)
        manager = TossRateLimitManager(
            sleep_func=clock.sleep,
            monotonic_func=clock.monotonic,
            now_kst_func=lambda: peak_time,
        )

        # ORDER_INFO starts with 6 tokens, capped to 3 during 09:00-09:10 KST.
        for _ in range(4):
            manager.wait("ORDER_INFO")

        self.assertEqual(len(clock.sleeps), 1)
        self.assertAlmostEqual(clock.sleeps[0], 1.0 / 3.0, places=6)

    def test_update_from_headers_accepts_case_insensitive_rate_limit_headers(self):
        from infrastructure.toss.rate_limit import TossRateLimitManager

        clock = FakeClock()
        manager = TossRateLimitManager(
            sleep_func=clock.sleep,
            monotonic_func=clock.monotonic,
        )

        manager.update_from_headers(
            "MARKET_DATA",
            {
                "x-ratelimit-limit": "10",
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": "2",
            },
        )
        manager.wait("MARKET_DATA")

        self.assertEqual(len(clock.sleeps), 1)
        self.assertAlmostEqual(clock.sleeps[0], 2.0, places=6)

    def test_request_json_retries_once_after_401_token_revoked(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)
        notifications = []
        seen_auth_headers = []
        refreshed_inputs = []

        def fake_urlopen(api_request, timeout):
            auth_header = dict(api_request.header_items()).get("Authorization")
            seen_auth_headers.append(auth_header)
            if len(seen_auth_headers) == 1:
                raise error.HTTPError(
                    api_request.full_url,
                    401,
                    "Unauthorized",
                    {},
                    io.BytesIO(b'{"error":{"code":"token-revoked"}}'),
                )
            return _response({"result": {"ok": True}})

        def fake_refresh(failed_token):
            refreshed_inputs.append(failed_token)
            return "fresh-token"

        api_request = request.Request(
            "https://example.test/api/v1/holdings",
            headers={"Authorization": "Bearer old-token"},
            method="GET",
        )
        payload = request_json(
            api_request,
            group="ASSET",
            action_name="holdings",
            timeout=10.0,
            urlopen=fake_urlopen,
            rate_limiter=manager,
            notify_func=lambda msg: notifications.append(str(msg)),
            token_refresher=fake_refresh,
        )

        self.assertEqual(payload["result"], {"ok": True})
        self.assertEqual(refreshed_inputs, ["old-token"])
        self.assertEqual(
            seen_auth_headers,
            ["Bearer old-token", "Bearer fresh-token"],
        )
        self.assertEqual(notifications, [])

    def test_request_json_does_not_refresh_for_non_retryable_401_or_twice(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)
        refreshes = []

        def invalid_token_urlopen(api_request, timeout):
            raise error.HTTPError(
                api_request.full_url,
                401,
                "Unauthorized",
                {},
                io.BytesIO(b'{"error":{"code":"invalid-token"}}'),
            )

        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            request_json(
                request.Request(
                    "https://example.test/api/v1/holdings",
                    headers={"Authorization": "Bearer old-token"},
                    method="GET",
                ),
                group="ASSET",
                action_name="holdings",
                timeout=10.0,
                urlopen=invalid_token_urlopen,
                rate_limiter=manager,
                token_refresher=lambda tok: refreshes.append(tok) or "new-token",
            )
        self.assertEqual(refreshes, [])

        # Repeated expired-token must stop after 1 retry.
        attempts = []

        def always_expired_urlopen(api_request, timeout):
            attempts.append(dict(api_request.header_items()).get("Authorization"))
            raise error.HTTPError(
                api_request.full_url,
                401,
                "Unauthorized",
                {},
                io.BytesIO(b'{"error":{"code":"expired-token"}}'),
            )

        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            request_json(
                request.Request(
                    "https://example.test/api/v1/holdings",
                    headers={"Authorization": "Bearer old-token"},
                    method="GET",
                ),
                group="ASSET",
                action_name="holdings",
                timeout=10.0,
                urlopen=always_expired_urlopen,
                rate_limiter=manager,
                token_refresher=lambda tok: refreshes.append(tok) or "new-token",
            )
        self.assertEqual(refreshes, ["old-token"])
        self.assertEqual(attempts, ["Bearer old-token", "Bearer new-token"])

    def test_request_json_retries_429_after_retry_after(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        clock = FakeClock()
        manager = TossRateLimitManager(
            sleep_func=clock.sleep,
            monotonic_func=clock.monotonic,
            jitter_func=lambda _start, _end: 0.0,
        )
        calls = []

        def fake_urlopen(api_request, timeout):
            calls.append((api_request.full_url, timeout))
            if len(calls) == 1:
                raise error.HTTPError(
                    api_request.full_url,
                    429,
                    "Too Many Requests",
                    {"Retry-After": "2"},
                    None,
                )
            return _response({"result": {"ok": True}})

        payload = request_json(
            request.Request("https://example.test/api/v1/orders", method="GET"),
            group="ORDER",
            action_name="orders",
            timeout=10.0,
            urlopen=fake_urlopen,
            rate_limiter=manager,
            max_retries=1,
        )

        self.assertEqual(payload["result"], {"ok": True})
        self.assertEqual(len(calls), 2)
        self.assertEqual(clock.sleeps, [2.0])

    def test_request_json_uses_backoff_for_malformed_retry_after(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        clock = FakeClock()
        manager = TossRateLimitManager(
            sleep_func=clock.sleep,
            monotonic_func=clock.monotonic,
            jitter_func=lambda _start, _end: 0.0,
        )
        calls = []

        def fake_urlopen(api_request, timeout):
            calls.append(api_request.full_url)
            if len(calls) == 1:
                raise error.HTTPError(
                    api_request.full_url,
                    429,
                    "Too Many Requests",
                    {"Retry-After": "soon"},
                    None,
                )
            return _response({"result": {"ok": True}})

        request_json(
            request.Request("https://example.test/api/v1/orders", method="GET"),
            group="ORDER",
            action_name="orders",
            timeout=10.0,
            urlopen=fake_urlopen,
            rate_limiter=manager,
            max_retries=1,
        )

        self.assertEqual(len(calls), 2)
        self.assertEqual(clock.sleeps, [1.0])

    def test_request_json_stops_after_retry_limit(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        clock = FakeClock()
        manager = TossRateLimitManager(
            sleep_func=clock.sleep,
            monotonic_func=clock.monotonic,
            jitter_func=lambda _start, _end: 0.0,
        )
        calls = []

        def fake_urlopen(api_request, timeout):
            calls.append(api_request.full_url)
            raise error.HTTPError(
                api_request.full_url,
                429,
                "Too Many Requests",
                {"Retry-After": "2"},
                None,
            )

        with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
            request_json(
                request.Request("https://example.test/api/v1/orders", method="GET"),
                group="ORDER",
                action_name="orders",
                timeout=10.0,
                urlopen=fake_urlopen,
                rate_limiter=manager,
                max_retries=1,
            )

        self.assertEqual(len(calls), 2)
        self.assertEqual(clock.sleeps, [2.0])

    def test_request_json_notifies_on_final_http_failure(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        notifications = []
        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)

        def fake_urlopen(api_request, timeout):
            raise error.HTTPError(
                api_request.full_url,
                401,
                "Unauthorized",
                {},
                io.BytesIO(b'{"error":{"code":"expired-token"}}'),
            )

        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            request_json(
                request.Request("https://example.test/api/v1/holdings", method="GET"),
                group="ASSET",
                action_name="holdings",
                timeout=10.0,
                urlopen=fake_urlopen,
                rate_limiter=manager,
                notify_func=lambda msg: notifications.append(str(msg)),
            )

        self.assertEqual(len(notifications), 1)
        self.assertIn("Toss API query failed", notifications[0])
        self.assertIn("Group: ASSET", notifications[0])
        self.assertIn("Action: holdings", notifications[0])
        self.assertIn("expired-token", notifications[0])

    def test_request_json_sanitizes_html_http_failure(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        notifications = []
        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)
        html_body = b"""<!DOCTYPE HTML>
<HTML><HEAD><TITLE>ERROR: The request could not be satisfied</TITLE></HEAD>
<BODY><H1>403 ERROR</H1><PRE>Request ID: abc</PRE></BODY></HTML>"""

        def fake_urlopen(api_request, timeout):
            raise error.HTTPError(
                api_request.full_url,
                403,
                "Forbidden",
                {},
                io.BytesIO(html_body),
            )

        with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
            request_json(
                request.Request(
                    "https://example.test/api/v1/buying-power?currency=USD",
                    method="GET",
                ),
                group="ORDER_INFO",
                action_name="buying-power",
                timeout=10.0,
                urlopen=fake_urlopen,
                rate_limiter=manager,
                notify_func=lambda msg: notifications.append(str(msg)),
            )

        self.assertEqual(len(notifications), 1)
        self.assertIn("non-JSON response", notifications[0])
        self.assertIn("403 ERROR", notifications[0])
        self.assertNotIn("<!DOCTYPE", notifications[0])
        self.assertNotIn("<HTML", notifications[0])

    def test_request_json_decodes_gzip_http_failure(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        notifications = []
        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)
        error_body = gzip.compress(
            json.dumps(
                {
                    "error": {
                        "code": "insufficient-cash",
                        "message": "Insufficient buying power.",
                    }
                }
            ).encode("utf-8")
        )

        def fake_urlopen(api_request, timeout):
            raise error.HTTPError(
                api_request.full_url,
                422,
                "Unprocessable Content",
                {"Content-Encoding": "gzip"},
                io.BytesIO(error_body),
            )

        with self.assertRaisesRegex(RuntimeError, "insufficient-cash"):
            request_json(
                request.Request("https://example.test/api/v1/orders", method="POST"),
                group="ORDER",
                action_name="create order",
                timeout=10.0,
                urlopen=fake_urlopen,
                rate_limiter=manager,
                notify_func=lambda msg: notifications.append(str(msg)),
            )

        self.assertEqual(len(notifications), 1)
        self.assertIn("insufficient-cash", notifications[0])
        self.assertIn("Insufficient buying power.", notifications[0])

    def test_request_json_notifies_on_transport_failure(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        notifications = []
        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)

        def fake_urlopen(api_request, timeout):
            raise error.URLError("network down")

        with self.assertRaisesRegex(RuntimeError, "network down"):
            request_json(
                request.Request("https://example.test/api/v1/holdings", method="GET"),
                group="ASSET",
                action_name="holdings",
                timeout=10.0,
                urlopen=fake_urlopen,
                rate_limiter=manager,
                notify_func=lambda msg: notifications.append(str(msg)),
            )

        self.assertEqual(len(notifications), 1)
        self.assertIn("Toss API query failed", notifications[0])
        self.assertIn("network down", notifications[0])

    def test_request_json_rejects_malformed_success_payload(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        notifications = []
        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)

        class MalformedResponse:
            headers = {}
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def read(self):
                return b"{"

        with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
            request_json(
                request.Request("https://example.test/api/v1/stocks", method="GET"),
                group="STOCK",
                action_name="stocks",
                timeout=10.0,
                urlopen=lambda *_args, **_kwargs: MalformedResponse(),
                rate_limiter=manager,
                notify_func=lambda msg: notifications.append(str(msg)),
            )

        self.assertEqual(len(notifications), 1)
        self.assertIn("invalid JSON", notifications[0])

    def test_request_json_rejects_non_object_success_payload(self):
        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        notifications = []
        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)

        with self.assertRaisesRegex(RuntimeError, "must be a JSON object"):
            request_json(
                request.Request("https://example.test/api/v1/stocks", method="GET"),
                group="STOCK",
                action_name="stocks",
                timeout=10.0,
                urlopen=lambda *_args, **_kwargs: _response([]),
                rate_limiter=manager,
                notify_func=lambda msg: notifications.append(str(msg)),
            )

        self.assertEqual(len(notifications), 1)
        self.assertIn("must be a JSON object", notifications[0])

    def test_market_helpers_use_independent_group_buckets_by_default(self):
        from infrastructure.toss.rate_limit import DEFAULT_RATE_LIMIT_MANAGER
        from infrastructure.toss.rest.market_data import get_orderbook
        from infrastructure.toss.rest.market_info import get_exchange_rate

        clock = FakeClock()
        manager = DEFAULT_RATE_LIMIT_MANAGER
        original_sleep = manager._sleep
        original_monotonic = manager._monotonic
        original_buckets = manager._buckets
        original_next_request_at = manager._next_request_at
        try:
            manager._sleep = clock.sleep
            manager._monotonic = clock.monotonic
            manager._buckets = {}
            manager._next_request_at = 0.0

            request_times = []

            def fake_urlopen(api_request, timeout):
                request_times.append(clock.monotonic())
                return _response({"result": {"ok": True}})

            get_orderbook(
                symbol="AAPL",
                access_token="access-token",
                base_url="https://example.test",
                urlopen=fake_urlopen,
            )
            get_exchange_rate(
                base_currency="USD",
                quote_currency="KRW",
                access_token="access-token",
                base_url="https://example.test",
                urlopen=fake_urlopen,
            )
        finally:
            manager._sleep = original_sleep
            manager._monotonic = original_monotonic
            manager._buckets = original_buckets
            manager._next_request_at = original_next_request_at

        self.assertEqual(request_times, [0.0, 0.0])

    def test_toss_client_masks_order_ids_and_credentials_in_logs(self):
        import logging

        from infrastructure.toss.client import request_json
        from infrastructure.toss.rate_limit import TossRateLimitManager

        manager = TossRateLimitManager(sleep_func=lambda _seconds: None)
        api_req = request.Request(
            "https://example.test/api/v1/orders/20260701-secret-order-99/cancel",
            data=json.dumps({"orderId": "20260701-secret-order-99"}).encode("utf-8"),
            headers={
                "Authorization": "Bearer secret-access-token",
                "X-Tossinvest-Account": "7",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        with self.assertLogs(level=logging.INFO) as cm:
            payload = request_json(
                api_req,
                group="ORDER",
                action_name="cancel order",
                timeout=10.0,
                urlopen=lambda *_args, **_kwargs: _response(
                    {
                        "result": {
                            "orderId": "20260701-secret-order-99",
                            "orgOrderId": "20260701-orig-order-88",
                            "accountNo": "12345678901",
                            "symbol": "SOXL",
                        }
                    }
                ),
                rate_limiter=manager,
            )

        self.assertEqual(payload["result"]["orderId"], "20260701-secret-order-99")
        joined_logs = "\n".join(cm.output)
        self.assertNotIn("20260701-secret-order-99", joined_logs)
        self.assertNotIn("20260701-orig-order-88", joined_logs)
        self.assertNotIn("secret-access-token", joined_logs)
        self.assertNotIn("12345678901", joined_logs)
        self.assertIn("/api/v1/orders/***/cancel", joined_logs)
        self.assertIn("'orderId': '***'", joined_logs)
        self.assertIn("'orgOrderId': '***'", joined_logs)
        self.assertIn("SOXL", joined_logs)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _response(payload):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self):
            return json.dumps(payload).encode("utf-8")

    return FakeResponse()
