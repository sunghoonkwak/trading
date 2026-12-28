import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from domain.strategy.base import OrderSide, StrategyOrder
from infrastructure.kis import broker as kis_broker


class _FakeTREnv:
    my_acct = "12345678"
    my_prod = "01"


def _sync_order(monkeypatch, order_row):
    from infrastructure import order_admin

    captured = {}

    monkeypatch.setattr(order_admin, "clear_order_states", lambda: None)
    monkeypatch.setattr(order_admin, "add_alert", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        order_admin.trading_config,
        "update_stock_name",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        order_admin.trading_config,
        "get_stock_info",
        lambda _ticker: {"name": "DIREXION SEMICONDUCTOR"},
    )
    monkeypatch.setattr(
        order_admin,
        "fetch_open_orders",
        lambda: (pd.DataFrame([order_row]), 0, 0, 1),
    )

    def fake_update_order_state(*args, **kwargs):
        captured["kwargs"] = kwargs

    monkeypatch.setattr(order_admin, "update_order_state", fake_update_order_state)

    assert order_admin.sync_open_orders() is True
    return captured


def test_get_orderable_usd_reads_overseas_orderable_amount(monkeypatch):
    calls = {}

    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(getTREnv=lambda: _FakeTREnv()),
    )
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda ticker: {"market": "AMS"},
    )

    def fake_inquire_psamount(**kwargs):
        calls.update(kwargs)
        return pd.DataFrame([{"ovrs_ord_psbl_amt": "3023.49"}])

    monkeypatch.setattr(kis_broker, "inquire_psamount", fake_inquire_psamount)

    amount = kis_broker.get_orderable_usd("SOXL", 25.40)

    assert amount == 3023.49
    assert calls["cano"] == "12345678"
    assert calls["acnt_prdt_cd"] == "01"
    assert calls["ovrs_excg_cd"] == "AMEX"
    assert calls["ovrs_ord_unpr"] == "25.4"
    assert calls["item_cd"] == "SOXL"
    assert calls["env_dv"] == "real"


def test_get_orderable_usd_rejects_malformed_kis_amount(monkeypatch):
    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(getTREnv=lambda: _FakeTREnv()),
    )
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda ticker: {"market": "AMS"},
    )
    monkeypatch.setattr(
        kis_broker,
        "inquire_psamount",
        lambda **kwargs: pd.DataFrame([{"ovrs_ord_psbl_amt": "not-a-number"}]),
    )

    with pytest.raises(RuntimeError, match="orderable USD is not numeric"):
        kis_broker.get_orderable_usd("SOXL", 25.40)


def test_get_orderable_usd_handles_nasdaq_name_uppercase_column_and_commas(monkeypatch):
    calls = {}
    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(getTREnv=lambda: _FakeTREnv()),
    )
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda ticker: {"market": "NASDAQ"},
    )

    def fake_inquire_psamount(**kwargs):
        calls.update(kwargs)
        return pd.DataFrame([{"OVRS_ORD_PSBL_AMT": "1,234.56"}])

    monkeypatch.setattr(kis_broker, "inquire_psamount", fake_inquire_psamount)

    amount = kis_broker.get_orderable_usd("QQQM", 200.0)

    assert amount == pytest.approx(1234.56)
    assert calls["ovrs_excg_cd"] == "NASD"


def test_get_orderable_usd_is_blocked_when_kis_rest_api_disabled(monkeypatch):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(
            getTREnv=lambda: (_ for _ in ()).throw(
                AssertionError("KIS auth must not be touched")
            )
        ),
    )
    monkeypatch.setattr(
        kis_broker,
        "inquire_psamount",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("KIS REST endpoint must not be called")
        ),
    )

    with pytest.raises(RuntimeError, match="KIS REST API is disabled"):
        kis_broker.get_orderable_usd("SOXL", 25.40)


def test_place_overseas_order_is_blocked_when_kis_rest_api_disabled(monkeypatch):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    order = StrategyOrder(
        symbol="TQQQ",
        side=OrderSide.BUY,
        quantity=1,
        price=50.0,
    )
    monkeypatch.setattr(
        kis_broker,
        "order_overseas_stock",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("KIS REST endpoint must not be called")
        ),
    )

    success, message = kis_broker.place_overseas_order(order)

    assert success is False
    assert "KIS REST API is disabled" in message


def test_place_overseas_order_rejects_unknown_order_type(monkeypatch):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "true")
    order = StrategyOrder(
        symbol="TQQQ",
        side=OrderSide.BUY,
        quantity=1,
        price=50.0,
        order_type="UNSUPPORTED",
    )
    monkeypatch.setattr(
        kis_broker,
        "_get_kis_auth",
        lambda: (_ for _ in ()).throw(
            AssertionError("unsupported order type must not authenticate")
        ),
    )
    monkeypatch.setattr(
        kis_broker,
        "_get_order_overseas_stock",
        lambda: (_ for _ in ()).throw(
            AssertionError("unsupported order type must not reach KIS")
        ),
    )

    success, message = kis_broker.place_overseas_order(order)

    assert success is False
    assert "Unsupported KIS order type" in message


def test_order_admin_fetches_open_orders_without_domestic_by_default(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    calls = {}

    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: _FakeTREnv(),
    )

    def fake_inquire_psbl_rvsecncl(**kwargs):
        raise AssertionError("domestic open-order lookup must be disabled by default")

    def fake_inquire_nccs_overseas(**kwargs):
        calls["us"] = kwargs
        return pd.DataFrame([{"odno": "US1"}])

    monkeypatch.setattr(
        kis_order_admin,
        "_get_domestic_order_endpoints",
        lambda: (_ for _ in ()).throw(
            AssertionError("domestic order endpoints must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        kis_order_admin,
        "_get_overseas_order_endpoints",
        lambda: (fake_inquire_nccs_overseas, lambda **kwargs: None),
    )

    monkeypatch.setattr(toss_order_admin, "fetch_toss_open_orders", lambda: pd.DataFrame())

    df, us_count, kr_count, toss_count = order_admin.fetch_open_orders()

    assert list(df["_market"]) == ["US"]
    assert (us_count, kr_count, toss_count) == (1, 0, 0)
    assert calls["us"]["cano"] == "12345678"
    assert calls["us"]["ovrs_excg_cd"] == "NASD"


def test_order_admin_preserves_display_when_all_order_fetches_fail(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    cleared = []

    monkeypatch.setenv("KIS_ENABLE_REST_API", "true")
    monkeypatch.setenv("KIS_ENABLE_DOMESTIC", "false")
    monkeypatch.setattr(order_admin, "clear_order_states", lambda: cleared.append(True))
    monkeypatch.setattr(order_admin, "add_alert", lambda *args, **kwargs: None)
    monkeypatch.setattr(kis_order_admin, "_get_trenv", lambda: _FakeTREnv())
    monkeypatch.setattr(
        kis_order_admin,
        "_get_overseas_order_endpoints",
        lambda: (
            lambda **kwargs: (_ for _ in ()).throw(RuntimeError("KIS unavailable")),
            lambda **kwargs: None,
        ),
    )
    monkeypatch.setattr(
        toss_order_admin,
        "fetch_toss_open_orders",
        lambda: (_ for _ in ()).throw(RuntimeError("Toss unavailable")),
    )

    assert order_admin.sync_open_orders() is None
    assert cleared == []


def test_order_admin_skips_kis_open_orders_when_rest_api_disabled(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS auth must not be touched")
        ),
    )
    monkeypatch.setattr(
        kis_order_admin,
        "_get_overseas_order_endpoints",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS REST endpoints must not be loaded")
        ),
    )
    monkeypatch.setattr(
        toss_order_admin,
        "fetch_toss_open_orders",
        lambda: pd.DataFrame([{"orderId": "toss-1", "symbol": "AAPL"}]),
    )

    df, us_count, kr_count, toss_count = order_admin.fetch_open_orders()

    assert (us_count, kr_count, toss_count) == (0, 0, 1)
    assert df.iloc[0]["_market"] == "TOSS"


def test_order_admin_blocks_kis_cancel_when_rest_api_disabled(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin

    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS auth must not be touched")
        ),
    )

    result, message = order_admin.execute_manage_action(
        "US",
        "2",
        {"odno": "1", "pdno": "QQQM", "nccs_qty": "3"},
    )

    assert result is None
    assert "KIS REST API is disabled" in message


def test_order_admin_allows_toss_cancel_when_kis_rest_api_disabled(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    calls = {}
    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS auth must not be touched")
        ),
    )
    monkeypatch.setattr(toss_order_admin.auth, "load_access_token", lambda: "access-token")
    monkeypatch.setattr(toss_order_admin.account_cache, "get_default_account_seq", lambda _tok: 7)
    monkeypatch.setattr(
        toss_order_admin.toss_orders,
        "cancel_order",
        lambda **kwargs: calls.update(kwargs) or {"orderId": "toss-order-1"},
    )

    result, message = order_admin.execute_manage_action(
        "TOSS",
        "2",
        {"orderId": "toss-order-1"},
    )

    assert message is None
    assert result.iloc[0]["orderId"] == "toss-order-1"
    assert calls["order_id"] == "toss-order-1"


def test_order_admin_fetches_domestic_open_orders_when_enabled(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    calls = {}

    monkeypatch.setenv("KIS_ENABLE_DOMESTIC", "true")
    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: _FakeTREnv(),
    )

    def fake_inquire_psbl_rvsecncl(**kwargs):
        calls["kr"] = kwargs
        return pd.DataFrame([{"odno": "KR1"}])

    monkeypatch.setattr(
        kis_order_admin,
        "_get_domestic_order_endpoints",
        lambda: (fake_inquire_psbl_rvsecncl, lambda **kwargs: None),
    )
    monkeypatch.setattr(
        kis_order_admin,
        "_get_overseas_order_endpoints",
        lambda: (lambda **kwargs: pd.DataFrame(), lambda **kwargs: None),
    )
    monkeypatch.setattr(toss_order_admin, "fetch_toss_open_orders", lambda: pd.DataFrame())

    df, us_count, kr_count, toss_count = order_admin.fetch_open_orders()

    assert list(df["_market"]) == ["KR"]
    assert (us_count, kr_count, toss_count) == (0, 1, 0)
    assert calls["kr"]["acnt_prdt_cd"] == "01"


def test_order_admin_fetches_open_orders_from_toss(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        kis_order_admin,
        "_get_domestic_order_endpoints",
        lambda: (_ for _ in ()).throw(
            AssertionError("domestic order endpoints must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        kis_order_admin,
        "_get_overseas_order_endpoints",
        lambda: (lambda **kwargs: pd.DataFrame(), lambda **kwargs: None),
    )
    monkeypatch.setattr(
        toss_order_admin,
        "fetch_toss_open_orders",
        lambda: pd.DataFrame([{"orderId": "toss-1", "symbol": "AAPL"}]),
    )

    df, us_count, kr_count, toss_count = order_admin.fetch_open_orders()

    assert (us_count, kr_count, toss_count) == (0, 0, 1)
    assert df.iloc[0]["_market"] == "TOSS"
    assert df.iloc[0]["orderId"] == "toss-1"


def test_toss_order_time(monkeypatch):
    captured = _sync_order(
        monkeypatch,
        {
            "_market": "TOSS",
            "orderId": "toss-1",
            "symbol": "SOXL",
            "side": "BUY",
            "orderType": "LIMIT",
            "timeInForce": "CLS",
            "price": "297.43",
            "quantity": "3",
            "orderedAt": "2026-07-01T19:51:05.425+09:00",
        },
    )

    assert captured["kwargs"]["time_str"] == "19:51:05"


def test_kis_order_time():
    from infrastructure import order_admin

    assert order_admin._format_order_for_display(
        "US",
        {
            "ord_tmd": "195306",
            "sll_buy_dvsn_cd_name": "",
            "sll_buy_dvsn_cd": "02",
            "ft_ord_unpr3": "299.94",
            "nccs_qty": "16",
        },
    ) == ("Buy", "299.94", "16", "19:53:06")
    assert order_admin._format_order_for_display(
        "KR",
        {
            "ord_tmd": "091500",
            "sll_buy_dvsn_cd": "01",
            "ord_unpr": "50000",
            "psbl_qty": "3",
        },
    ) == ("Sell", "50000", "3", "09:15:00")


def test_order_admin_executes_toss_cancel_through_toss_endpoint(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    calls = {}

    monkeypatch.setattr(toss_order_admin.auth, "load_access_token", lambda: "access-token")
    monkeypatch.setattr(toss_order_admin.account_cache, "get_default_account_seq", lambda _tok: 7)
    monkeypatch.setattr(
        toss_order_admin.toss_orders,
        "cancel_order",
        lambda **kwargs: calls.update(kwargs) or {"orderId": "toss-order-1"},
    )

    result, message = order_admin.execute_manage_action(
        "TOSS",
        "2",
        {"odno": float("nan"), "orderId": "toss-order-1"},
    )

    assert message is None
    assert result.iloc[0]["orderId"] == "toss-order-1"
    assert calls == {
        "order_id": "toss-order-1",
        "account_seq": 7,
        "access_token": "access-token",
    }


def test_order_admin_fetches_all_paginated_toss_open_orders(monkeypatch):
    from infrastructure.toss import account_cache, auth
    from infrastructure.toss import order_admin as toss_order_admin
    from infrastructure.toss.rest import orders as toss_orders

    seen_cursors = []

    def fake_get_orders(**kwargs):
        seen_cursors.append(kwargs.get("cursor"))
        if kwargs.get("cursor") is None:
            return {
                "orders": [{"orderId": "ord-1", "symbol": "AAPL"}],
                "hasNext": True,
                "nextCursor": "cur-2",
            }
        return {
            "orders": [{"orderId": "ord-2", "symbol": "0101N0"}],
            "hasNext": False,
            "nextCursor": None,
        }

    monkeypatch.setattr(auth, "load_access_token", lambda: "token")
    monkeypatch.setattr(account_cache, "get_default_account_seq", lambda _t: 7)
    monkeypatch.setattr(toss_orders, "get_orders", fake_get_orders)

    df = toss_order_admin.fetch_toss_open_orders()

    assert seen_cursors == [None, "cur-2"]
    assert list(df["orderId"]) == ["ord-1", "ord-2"]
    assert list(df["_market"]) == ["TOSS", "TOSS"]


def test_order_admin_executes_toss_modify_for_us_and_kr_orders(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    us_calls = {}
    monkeypatch.setattr(toss_order_admin.auth, "load_access_token", lambda: "access-token")
    monkeypatch.setattr(toss_order_admin.account_cache, "get_default_account_seq", lambda _tok: 7)
    monkeypatch.setattr(
        toss_order_admin.toss_orders,
        "modify_order",
        lambda **kwargs: us_calls.update(kwargs) or {"orderId": "us-mod-1"},
    )

    res_us, msg_us = order_admin.execute_manage_action(
        "TOSS",
        "1",
        {"orderId": "us-1", "symbol": "TQQQ", "currency": "USD", "remainingQuantity": "5"},
        new_price="62.50",
    )
    assert msg_us is None
    assert res_us.iloc[0]["orderId"] == "us-mod-1"
    assert us_calls == {
        "order_id": "us-1",
        "account_seq": 7,
        "access_token": "access-token",
        "order_type": "LIMIT",
        "quantity": None,
        "price": "62.50",
    }

    kr_calls = {}
    monkeypatch.setattr(
        toss_order_admin.toss_orders,
        "modify_order",
        lambda **kwargs: kr_calls.update(kwargs) or {"orderId": "kr-mod-1"},
    )
    res_kr, msg_kr = order_admin.execute_manage_action(
        "TOSS",
        "1",
        {"orderId": "kr-1", "symbol": "0101N0", "currency": "KRW", "remainingQuantity": "10.0"},
        new_price="71000",
    )
    assert msg_kr is None
    assert res_kr.iloc[0]["orderId"] == "kr-mod-1"
    assert kr_calls == {
        "order_id": "kr-1",
        "account_seq": 7,
        "access_token": "access-token",
        "order_type": "LIMIT",
        "quantity": "10",
        "price": "71000",
    }

    res_bad, msg_bad = order_admin.execute_manage_action(
        "TOSS",
        "1",
        {"orderId": "kr-1", "symbol": "0101N0", "currency": "KRW"},
        new_price="",
    )
    assert res_bad is None
    assert "new_price" in msg_bad


def test_order_admin_formats_toss_opg_and_moc_labels():
    from infrastructure import order_admin

    assert order_admin._format_order_for_display(
        "TOSS",
        {
            "side": "BUY",
            "ordertype": "LIMIT",
            "timeinforce": "OPG",
            "price": 70000,
            "remainingquantity": "2",
            "orderedat": "2026-06-15T08:40:00+09:00",
        },
    ) == ("OPG Buy", "70000.00", "2", "08:40:00")
    assert order_admin._format_order_for_display(
        "TOSS",
        {
            "side": "SELL",
            "ordertype": "MARKET",
            "timeinforce": "CLS",
            "price": 0,
            "remainingquantity": "3",
        },
    ) == ("MOC Sell", "Market", "3", None)


def test_order_admin_executes_overseas_cancel_through_kis_endpoint(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin

    calls = {}

    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        kis_order_admin,
        "_get_domestic_order_endpoints",
        lambda: (_ for _ in ()).throw(
            AssertionError("domestic order endpoints are not needed for US cancel")
        ),
    )

    def fake_order_rvsecncl_overseas(**kwargs):
        calls["order"] = kwargs
        return pd.DataFrame([{"result": "ok"}]), "ok"

    monkeypatch.setattr(
        kis_order_admin,
        "_get_overseas_order_endpoints",
        lambda: (lambda **kwargs: None, fake_order_rvsecncl_overseas),
    )

    result, message = order_admin.execute_manage_action(
        "US",
        "2",
        {"odno": "1", "pdno": "QQQM", "nccs_qty": "3"},
    )

    assert result.iloc[0]["result"] == "ok"
    assert message == "ok"
    assert calls["order"]["orgn_odno"] == "1"
    assert calls["order"]["rvse_cncl_dvsn_cd"] == "02"
    assert calls["order"]["ord_qty"] == "3"
    assert calls["order"]["env_dv"] == "real"


def test_order_admin_executes_domestic_cancel_through_kis_endpoint(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.kis import order_admin as kis_order_admin

    calls = {}

    monkeypatch.setenv("KIS_ENABLE_DOMESTIC", "true")
    monkeypatch.setattr(
        kis_order_admin,
        "_get_trenv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        kis_order_admin,
        "_get_overseas_order_endpoints",
        lambda: (_ for _ in ()).throw(
            AssertionError("overseas order endpoints are not needed for KR cancel")
        ),
    )

    def fake_order_rvsecncl(**kwargs):
        calls["order"] = kwargs
        return pd.DataFrame([{"result": "ok"}]), "ok"

    monkeypatch.setattr(
        kis_order_admin,
        "_get_domestic_order_endpoints",
        lambda: (lambda **kwargs: None, fake_order_rvsecncl),
    )

    result, message = order_admin.execute_manage_action(
        "KR",
        "2",
        {
            "odno": "2",
            "ord_gno_brno": "001",
            "ord_dvsn_cd": "00",
            "psbl_qty": "5",
        },
    )

    assert result.iloc[0]["result"] == "ok"
    assert message == "ok"
    assert calls["order"]["orgn_odno"] == "2"
    assert calls["order"]["rvse_cncl_dvsn_cd"] == "02"
    assert calls["order"]["ord_qty"] == "5"
    assert calls["order"]["ord_unpr"] == "0"
    assert calls["order"]["env_dv"] == "real"


def test_order_admin_execute_manage_action_masks_order_id_in_all_logs(
    monkeypatch, caplog
):
    import logging

    from infrastructure import order_admin

    raw_order_no = "0008765432"

    # Success path
    monkeypatch.setattr(
        order_admin,
        "_execute_manage_action",
        lambda *_args: (pd.DataFrame([{"ok": True}]), "done"),
    )
    with caplog.at_level(logging.INFO):
        order_admin.execute_manage_action("US", "2", {"odno": raw_order_no})
    assert raw_order_no not in caplog.text
    assert "***5432" in caplog.text

    # Failure path
    caplog.clear()
    monkeypatch.setattr(
        order_admin,
        "_execute_manage_action",
        lambda *_args: (None, "rejected"),
    )
    with caplog.at_level(logging.INFO):
        order_admin.execute_manage_action("US", "2", {"odno": raw_order_no})
    assert raw_order_no not in caplog.text
    assert "***5432" in caplog.text

    # Exception path
    caplog.clear()

    def raise_error(*_args):
        raise RuntimeError("boom")

    monkeypatch.setattr(order_admin, "_execute_manage_action", raise_error)
    with caplog.at_level(logging.INFO):
        order_admin.execute_manage_action("US", "2", {"odno": raw_order_no})
    assert raw_order_no not in caplog.text
    assert "***5432" in caplog.text


def test_get_orderable_usd_rejects_missing_amount(monkeypatch):
    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(getTREnv=lambda: _FakeTREnv()),
    )
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda ticker: {"market": "NASD"},
    )
    monkeypatch.setattr(
        kis_broker,
        "inquire_psamount",
        lambda **kwargs: pd.DataFrame([{"other": "0"}]),
    )

    with pytest.raises(RuntimeError, match="orderable USD"):
        kis_broker.get_orderable_usd("TQQQ", 100.0)


def test_place_overseas_order_maps_strategy_order(monkeypatch):
    from domain.strategy.constants import ORDER_TYPE_LIMIT

    calls = {}
    order = StrategyOrder(
        symbol="TQQQ",
        side=OrderSide.BUY,
        quantity=3,
        price=50.25,
        order_type=ORDER_TYPE_LIMIT,
    )

    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(getTREnv=lambda: _FakeTREnv()),
    )
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda ticker: {"market": "NAS"},
    )

    def fake_order_overseas_stock(**kwargs):
        calls.update(kwargs)
        return pd.DataFrame([{"odno": "1"}]), None

    monkeypatch.setattr(kis_broker, "order_overseas_stock", fake_order_overseas_stock)

    success, message = kis_broker.place_overseas_order(order)

    assert success is True
    assert message == "Success"
    assert calls["cano"] == "12345678"
    assert calls["acnt_prdt_cd"] == "01"
    assert calls["ovrs_excg_cd"] == "NASD"
    assert calls["pdno"] == "TQQQ"
    assert calls["ord_qty"] == "3"
    assert calls["ovrs_ord_unpr"] == "50.25"
    assert calls["ord_dv"] == "buy"
    assert calls["ord_dvsn"] == "00"
    assert calls["env_dv"] == "real"


def test_place_overseas_order_uses_limit_price_for_zero_price_sell(monkeypatch):
    from domain.strategy.constants import ORDER_TYPE_LIMIT

    calls = {}
    order = StrategyOrder(
        symbol="BIL",
        side=OrderSide.SELL,
        quantity=2,
        price=0,
        order_type=ORDER_TYPE_LIMIT,
    )

    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(getTREnv=lambda: _FakeTREnv()),
    )
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda ticker: {"market": "NASD"},
    )
    monkeypatch.setattr(
        kis_broker,
        "order_overseas_stock",
        lambda **kwargs: (calls.update(kwargs) or pd.DataFrame([{"odno": "1"}]), None),
    )

    success, _ = kis_broker.place_overseas_order(order)

    assert success is True
    assert calls["ord_dv"] == "sell"
    assert calls["ovrs_ord_unpr"] == "0.01"
    assert calls["ord_dvsn"] == "00"


@pytest.mark.parametrize(
    ("order", "expected_fragment"),
    [
        (
            StrategyOrder("BIL", OrderSide.SELL, 2, 0.0, order_type="LOC"),
            "LOC order requires a positive limit price",
        ),
        (
            StrategyOrder("TQQQ", OrderSide.BUY, 2, 0.0, order_type="LIMIT"),
            "BUY order requires a positive limit price",
        ),
        (
            StrategyOrder("TQQQ", OrderSide.SELL, 2, -1.0, order_type="LIMIT"),
            "price cannot be negative",
        ),
        (
            StrategyOrder("TQQQ", OrderSide.HOLD, 2, 10.0, order_type="LIMIT"),
            "Unsupported KIS order side",
        ),
        (
            StrategyOrder("TQQQ", OrderSide.BUY, 0, 10.0, order_type="LIMIT"),
            "quantity must be positive",
        ),
    ],
)
def test_place_overseas_order_rejects_invalid_order_semantics(
    monkeypatch, order, expected_fragment
):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "true")
    monkeypatch.setattr(
        kis_broker,
        "_get_kis_auth",
        lambda: (_ for _ in ()).throw(
            AssertionError("invalid order must not authenticate")
        ),
    )

    success, message = kis_broker.place_overseas_order(order)

    assert success is False
    assert expected_fragment in message


def test_place_overseas_order_reports_timeout(monkeypatch):
    order = StrategyOrder(
        symbol="TQQQ",
        side=OrderSide.BUY,
        quantity=1,
        price=50.0,
    )

    monkeypatch.setattr(
        kis_broker,
        "ka",
        SimpleNamespace(getTREnv=lambda: _FakeTREnv()),
    )
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda ticker: {"market": "NASD"},
    )

    def raise_timeout(**kwargs):
        raise requests.exceptions.Timeout()

    monkeypatch.setattr(kis_broker, "order_overseas_stock", raise_timeout)

    success, message = kis_broker.place_overseas_order(order)

    assert success is False
    assert "[AMBIGUOUS]" in message


def test_strategy_broker_defaults_to_kis():
    from application.strategy_broker import StrategyBrokerService

    broker = StrategyBrokerService(load_strategy_config=lambda: {})

    assert broker.get_strategy_broker_name() == "kis"
    assert broker.get_strategy_account_name() == "한국투자증권"


def test_strategy_broker_selects_toss_from_strategy_config():
    from application.strategy_broker import StrategyBrokerService

    broker = StrategyBrokerService(
        load_strategy_config=lambda: {"strategy_broker": "toss"}
    )

    assert broker.get_strategy_broker_name() == "toss"
    assert broker.get_strategy_account_name() == "토스"


def test_strategy_broker_rejects_unknown_broker():
    from application.strategy_broker import StrategyBrokerService

    broker = StrategyBrokerService(
        load_strategy_config=lambda: {"strategy_broker": "other"}
    )

    with pytest.raises(ValueError, match="strategy_broker"):
        broker.get_strategy_broker_name()


import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from infrastructure import market_data
from infrastructure.kis.kis_api import kis_auth as ka
from infrastructure.kis.kis_api.overseas_stock.price import price as price_module
from infrastructure.portfolio.kis_source import KisPortfolioSourceAdapter


class _FakeTREnv:
    my_acct = "12345678"
    my_prod = "01"


@pytest.fixture(autouse=True)
def configure_kis_portfolio_feature_flags():
    from application.ports import OperationResult
    from infrastructure.portfolio.kis_source import (
        configure_feature_flags,
        configure_serialized_operations,
    )
    from infrastructure.runtime_settings import (
        is_kis_domestic_enabled,
        is_kis_rest_api_enabled,
    )

    configure_feature_flags(
        rest_api_enabled=is_kis_rest_api_enabled,
        domestic_enabled=is_kis_domestic_enabled,
    )
    configure_serialized_operations(
        type(
            "ImmediateOperations",
            (),
            {"execute": lambda _self, operation, **_kwargs: OperationResult(value=operation())},
        )()
    )
    yield
    configure_feature_flags(rest_api_enabled=None, domestic_enabled=None)
    configure_serialized_operations(None)


def test_portfolio_fetch_uses_real_env_even_when_paper_flag_is_true(monkeypatch):
    calls = {}

    monkeypatch.setattr(ka, "getTREnv", lambda: _FakeTREnv())
    monkeypatch.setattr(ka, "isPaperTrading", lambda: True)

    def fake_inquire_balance(**kwargs):
        raise AssertionError("domestic balance lookup must be disabled by default")

    def fake_inquire_present_balance(**kwargs):
        calls["overseas_env"] = kwargs["env_dv"]
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_balance",
        fake_inquire_balance,
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        fake_inquire_present_balance,
    )

    KisPortfolioSourceAdapter._fetch_kis_account_data()

    assert calls == {
        "overseas_env": "real",
    }


def test_portfolio_fetch_is_blocked_when_kis_rest_api_disabled(monkeypatch):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.ka.getTREnv",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS auth must not be touched")
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("KIS REST endpoint must not be called")
        ),
    )

    result = KisPortfolioSourceAdapter._fetch_kis_account_data()

    assert result["error"] == "KIS REST API is disabled"
    assert result["exchange_rate"] == 0.0
    assert result["overseas_stocks"] == []


def test_price_fetch_uses_real_env_even_when_paper_flag_is_true(monkeypatch):
    calls = {}

    monkeypatch.setattr(ka, "isPaperTrading", lambda: True)
    monkeypatch.setattr(
        market_data.kis_market_codes,
        "get_kis_exchange_code",
        lambda ticker: "NAS",
    )

    def fake_price(auth, exchange, ticker, env_dv):
        calls["price_args"] = (auth, exchange, ticker, env_dv)
        return pd.DataFrame([{"last": "123.45"}])

    monkeypatch.setattr(price_module, "price", fake_price)

    result = market_data.fetch_price("qqq")

    assert result == 123.45
    assert calls["price_args"] == ("", "NAS", "QQQ", "real")


def test_price_fetch_is_blocked_when_kis_rest_api_disabled(monkeypatch):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    monkeypatch.setattr(
        market_data,
        "_get_price_module",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS REST price module must not be loaded")
        ),
    )

    assert market_data.fetch_price("qqq") == 0.0


def test_batch_price_fallback_respects_kis_rest_api_disabled(monkeypatch):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "false")
    monkeypatch.setattr(
        "infrastructure.toss.auth.load_access_token",
        lambda: "access-token",
    )
    monkeypatch.setattr(
        "infrastructure.toss.rest.market_data.get_prices",
        lambda symbols, access_token: [],
    )
    monkeypatch.setattr(
        market_data,
        "_get_price_module",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS REST price module must not be loaded")
        ),
    )

    assert market_data.fetch_prices(["QQQ"]) == {}


def test_current_price_uses_toss_batch_prices(monkeypatch):
    calls = []

    monkeypatch.setattr(
        market_data,
        "fetch_prices",
        lambda tickers: calls.append(list(tickers)) or {"QQQ": 123.45},
    )

    assert market_data.get_current_price("QQQ") == 123.45
    assert calls == [["QQQ"]]


def test_kis_worker_blocks_rest_auth_when_rest_api_disabled(monkeypatch):
    from infrastructure.kis import worker as kis_worker
    from infrastructure.kis.worker_protocol import RequestType, ThreadRequest

    monkeypatch.setattr(
        kis_worker.RESTClient,
        "authenticate",
        lambda: (_ for _ in ()).throw(
            AssertionError("KIS REST auth must not be called")
        ),
    )

    kis_worker.configure_rest_api_enabled(lambda: False)
    try:
        response = kis_worker._handle_request(ThreadRequest(RequestType.KIS_AUTH))
    finally:
        kis_worker.configure_rest_api_enabled(None)

    assert response.success is False
    assert response.error == "KIS REST API is disabled"


def test_kis_worker_response_wait_preserves_unmatched_response(monkeypatch):
    from queue import Queue

    from infrastructure.kis import worker as kis_worker
    from infrastructure.kis.worker_protocol import ThreadResponse

    responses = Queue()
    unrelated = ThreadResponse("other", success=True)
    expected = ThreadResponse("expected", success=True)
    responses.put(unrelated)
    responses.put(expected)
    monkeypatch.setattr(kis_worker, "kis_response_queue", responses)

    assert kis_worker.wait_for_response("expected", timeout=0.1) is expected
    assert responses.get_nowait() is unrelated
    assert kis_worker.wait_for_response("missing", timeout=0.0) is None


def test_serialized_kis_operations_discards_late_read_response(monkeypatch):
    from queue import Queue

    from infrastructure.kis import worker as kis_worker

    operations = kis_worker.WorkerSerializedKisOperations()
    monkeypatch.setattr(kis_worker, "kis_request_queue", Queue())

    result = operations.execute(
        lambda: (_ for _ in ()).throw(AssertionError("late read must not run")),
        timeout=0.0,
    )

    assert result.success is False
    assert result.error == "KIS operation timed out"
    request = kis_worker.kis_request_queue.get_nowait()
    request.cancelled = True
    response = kis_worker._handle_request(request)
    assert response is None


def test_kis_worker_publishes_event_pipe_alert_through_injected_callback(monkeypatch):
    from infrastructure.kis import worker as kis_worker

    alerts = []
    monkeypatch.setattr(kis_worker._ws_manager, "initialize", lambda: True)
    kis_worker.configure_alert_publisher(
        lambda message, level: alerts.append((message, level))
    )

    assert kis_worker.initialize_websocket_and_pipe() is True
    kis_worker.configure_alert_publisher(None)

    assert alerts == [("[KIS] Event pipe linked", "SUCCESS")]


def test_kis_worker_publishes_lifecycle_state_through_injected_callback(monkeypatch):
    from infrastructure.kis import worker as kis_worker

    class StopAfterOnePoll:
        def __init__(self):
            self.polls = 0

        def is_set(self):
            self.polls += 1
            return self.polls > 1

    class EmptyRequestQueue:
        def get(self, timeout):
            raise kis_worker.Empty

    states = []
    monkeypatch.setattr(kis_worker, "_stop_event", StopAfterOnePoll())
    monkeypatch.setattr(kis_worker, "kis_request_queue", EmptyRequestQueue())
    kis_worker.configure_state_publisher(states.append)
    try:
        kis_worker._kis_thread_loop()
    finally:
        kis_worker.configure_state_publisher(None)

    assert states == ["running", "stopped"]


import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from domain.portfolio.processing import PortfolioProcessor
from infrastructure.kis.kis_api.overseas_stock.inquire_present_balance import (
    inquire_present_balance as inquire_present_balance_module,
)


class _FakeTREnv:
    my_acct = "12345678"
    my_prod = "01"


class _FailedResponse:
    def isOK(self):
        return False

    def getErrorCode(self):
        return "OPSQ1002"

    def getErrorMessage(self):
        return "SESSION FULL"

    def printError(self, url):
        return None


def test_inquire_present_balance_raises_api_error_instead_of_empty_data(monkeypatch):
    monkeypatch.setattr(
        inquire_present_balance_module.ka,
        "_url_fetch",
        lambda **kwargs: _FailedResponse(),
    )

    with pytest.raises(RuntimeError, match="OPSQ1002.*SESSION FULL"):
        inquire_present_balance_module.inquire_present_balance(
            cano="12345678",
            acnt_prdt_cd="01",
            wcrc_frcr_dvsn_cd="02",
            natn_cd="000",
            tr_mket_cd="00",
            inqr_dvsn_cd="00",
            env_dv="real",
        )


def test_fetch_portfolio_reads_exchange_rate_from_overseas_holdings(monkeypatch):
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.ka.getTREnv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_balance",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("domestic balance lookup must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        lambda **kwargs: (
            pd.DataFrame([{"pdno": "QQQ", "bass_exrt": "1375.50"}]),
            pd.DataFrame([{"frcr_drwg_psbl_amt_1": "100.00"}]),
            pd.DataFrame(),
        ),
    )

    result = KisPortfolioSourceAdapter._fetch_kis_account_data()

    assert result["exchange_rate"] == 1375.50


def test_fetch_portfolio_reads_exchange_rate_from_psamount_when_holdings_empty(monkeypatch):
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.ka.getTREnv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_balance",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("domestic balance lookup must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        lambda **kwargs: (
            pd.DataFrame(),
            pd.DataFrame([{"frcr_drwg_psbl_amt_1": "0"}]),
            pd.DataFrame(),
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_psamount",
        lambda **kwargs: pd.DataFrame(
            [{"ovrs_ord_psbl_amt": "0", "exrt": "1,512.80"}]
        ),
        raising=False,
    )

    result = KisPortfolioSourceAdapter._fetch_kis_account_data()

    assert result["exchange_rate"] == 1512.80


def test_fetch_portfolio_skips_domestic_balance_by_default(monkeypatch):
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.ka.getTREnv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_balance",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("domestic balance lookup must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        lambda **kwargs: (
            pd.DataFrame([{"pdno": "QQQM", "bass_exrt": "1,375.50"}]),
            pd.DataFrame([{"frcr_drwg_psbl_amt_1": "999.00"}]),
            pd.DataFrame(),
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_psamount",
        lambda **kwargs: pd.DataFrame([{"ovrs_ord_psbl_amt": "3,023.49"}]),
        raising=False,
    )

    result = KisPortfolioSourceAdapter._fetch_kis_account_data()

    assert result["domestic_stocks"] == []
    assert result["domestic_asset"] == {}
    assert result["krw_orderable"] == 0
    assert result["exchange_rate"] == 1375.50
    assert result["usd_orderable"] == 3023.49


def test_kis_portfolio_uses_orderable_usd_as_cash(monkeypatch):
    calls = {}

    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.ka.getTREnv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_balance",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("domestic balance lookup must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        lambda **kwargs: (
            pd.DataFrame([{"pdno": "QQQM", "bass_exrt": "1375.50"}]),
            pd.DataFrame([{"frcr_drwg_psbl_amt_1": "999.00"}]),
            pd.DataFrame(),
        ),
    )

    def fake_inquire_psamount(**kwargs):
        calls.update(kwargs)
        return pd.DataFrame([{"ovrs_ord_psbl_amt": "3023.49"}])

    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_psamount",
        fake_inquire_psamount,
        raising=False,
    )

    raw = KisPortfolioSourceAdapter._fetch_kis_account_data()
    portfolio = KisPortfolioSourceAdapter._convert_kis_to_standard(raw)

    usd_cash = [
        cash for cash in portfolio["cash_holdings"]
        if cash["currency"] == "USD"
    ]
    assert usd_cash[0]["amount"] == 3023.49
    assert calls["item_cd"] == "QQQM"
    assert calls["ovrs_excg_cd"] == "NASD"
    assert calls["ovrs_ord_unpr"] == "1"
    assert calls["env_dv"] == "real"


def test_kis_portfolio_falls_back_to_balance_cash_when_orderable_usd_fails(monkeypatch):
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.ka.getTREnv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_balance",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("domestic balance lookup must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        lambda **kwargs: (
            pd.DataFrame([{"pdno": "QQQM", "bass_exrt": "1375.50"}]),
            pd.DataFrame([{"frcr_drwg_psbl_amt_1": "999.00"}]),
            pd.DataFrame(),
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_psamount",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("orderable failed")),
        raising=False,
    )

    raw = KisPortfolioSourceAdapter._fetch_kis_account_data()
    portfolio = KisPortfolioSourceAdapter._convert_kis_to_standard(raw)

    usd_cash = [
        cash for cash in portfolio["cash_holdings"]
        if cash["currency"] == "USD"
    ]
    assert raw["error"] is None
    assert usd_cash[0]["amount"] == 999.0


def test_kis_portfolio_keeps_zero_orderable_usd(monkeypatch):
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.ka.getTREnv",
        lambda: _FakeTREnv(),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_balance",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("domestic balance lookup must be disabled by default")
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_present_balance",
        lambda **kwargs: (
            pd.DataFrame([{"pdno": "QQQM", "bass_exrt": "1375.50"}]),
            pd.DataFrame([{"frcr_drwg_psbl_amt_1": "999.00"}]),
            pd.DataFrame(),
        ),
    )
    monkeypatch.setattr(
        "infrastructure.portfolio.kis_source.inquire_psamount",
        lambda **kwargs: pd.DataFrame([{"ovrs_ord_psbl_amt": "0"}]),
        raising=False,
    )

    raw = KisPortfolioSourceAdapter._fetch_kis_account_data()
    portfolio = KisPortfolioSourceAdapter._convert_kis_to_standard(raw)

    usd_cash = [
        cash for cash in portfolio["cash_holdings"]
        if cash["currency"] == "USD"
    ]
    assert raw["usd_orderable"] == 0.0
    assert usd_cash == []


def test_merge_holdings_rejects_krw_assets_without_exchange_rate():
    raw_data = {
        "metadata": {"exchange_rate": 0.0},
        "asset_info": {"005930": {"currency": "KRW"}},
        "holdings": [
            {
                "ticker": "005930",
                "name": "Samsung Electronics",
                "qty": 1,
                "avg_price": 70000,
                "cur_price": 70000,
            }
        ],
        "cash_holdings": [],
    }

    with pytest.raises(ValueError, match="positive exchange rate"):
        PortfolioProcessor.merge_holdings(raw_data)


def test_place_overseas_order_captures_odno_onto_strategy_order(monkeypatch):
    order = StrategyOrder(symbol="SOXL", side=OrderSide.BUY, quantity=2, price=25.0)
    monkeypatch.setenv("KIS_ENABLE_REST_API", "true")
    monkeypatch.setattr(kis_broker, "ka", SimpleNamespace(getTREnv=lambda: _FakeTREnv()))
    monkeypatch.setattr(
        kis_broker.trading_config,
        "get_stock_info",
        lambda _ticker: {"market": "AMS"},
    )
    monkeypatch.setattr(
        kis_broker,
        "order_overseas_stock",
        lambda **_kwargs: (pd.DataFrame([{"ODNO": "0030123456"}]), None),
    )

    success, message = kis_broker.place_overseas_order(order)

    assert (success, message) == (True, "Success")
    assert order.broker_order_id == "0030123456"


def test_fetch_kis_order_lifecycle_events_maps_filled_canceled_and_expired_rows(
    monkeypatch,
):
    monkeypatch.setenv("KIS_ENABLE_REST_API", "true")
    monkeypatch.setattr(kis_broker, "ka", SimpleNamespace(getTREnv=lambda: _FakeTREnv()))
    monkeypatch.setattr(
        kis_broker,
        "inquire_ccnl_overseas",
        lambda **_kwargs: pd.DataFrame(
            [
                {
                    "ord_dt": "20261227",
                    "ord_tmd": "155900",
                    "odno": "0030000001",
                    "orgn_odno": "",
                    "ft_ccld_qty": "5",
                    "ft_ccld_unpr3": "25.40",
                    "ft_ccld_amt3": "127.00",
                    "nccs_qty": "0",
                    "rvse_cncl_dvsn": "",
                    "rvse_cncl_dvsn_name": "",
                    "prcs_stat_name": "완료",
                    "rjct_rson": "",
                    "rjct_rson_name": "",
                },
                {
                    "ord_dt": "20261227",
                    "ord_tmd": "160000",
                    "odno": "0030000002",
                    "orgn_odno": "",
                    "ft_ccld_qty": "0",
                    "ft_ccld_unpr3": "0",
                    "ft_ccld_amt3": "0",
                    "nccs_qty": "0",
                    "rvse_cncl_dvsn": "",
                    "rvse_cncl_dvsn_name": "",
                    "prcs_stat_name": "완료",
                    "rjct_rson": "",
                    "rjct_rson_name": "",
                },
                {
                    "ord_dt": "20261228",
                    "ord_tmd": "100000",
                    "odno": "0099999999",
                    "orgn_odno": "",
                    "ft_ccld_qty": "1",
                    "ft_ccld_unpr3": "50.00",
                    "ft_ccld_amt3": "50.00",
                    "nccs_qty": "0",
                    "rvse_cncl_dvsn": "",
                    "rvse_cncl_dvsn_name": "",
                    "prcs_stat_name": "완료",
                    "rjct_rson": "",
                    "rjct_rson_name": "",
                },
            ]
        ),
    )

    events = kis_broker.fetch_order_lifecycle_events(
        [
            {"date": "2026-12-27", "broker_order_id": "30000001"},
            {"date": "2026-12-27", "broker_order_id": "0030000002"},
        ]
    )

    assert len(events) == 2
    assert events[0].order_id == "0030000001"
    assert events[0].event_type == "FILL"
    assert events[0].filled_qty == 5.0
    assert events[0].filled_price == 25.4
    assert events[1].order_id == "0030000002"
    assert events[1].event_type == "EXPIRED"


def test_kis_same_day_expiration_respects_loc_regular_and_after_market_close():
    from datetime import datetime

    from domain.strategy.constants import TZ_ET

    base_row = {
        "ft_ccld_qty": "0",
        "nccs_qty": "0",
        "rvse_cncl_dvsn": "",
        "rvse_cncl_dvsn_name": "",
        "prcs_stat_name": "완료",
        "rjct_rson": "",
        "rjct_rson_name": "",
        "usa_amk_exts_rqst_yn": "",
    }
    at_17_et = datetime(2026, 12, 28, 17, 0, tzinfo=TZ_ET)
    at_20_15_et = datetime(2026, 12, 28, 20, 15, tzinfo=TZ_ET)

    # LOC expires after regular close (16:00 ET)
    assert (
        kis_broker._kis_event_type_from_ccnl_row(
            base_row, order_date="20261228", now_et=at_17_et, order_type="LOC"
        )
        == "EXPIRED"
    )
    # Regular LIMIT (unknown/extended after-market) stays OPEN at 17:00 ET, expires after 20:00 ET
    assert (
        kis_broker._kis_event_type_from_ccnl_row(
            base_row, order_date="20261228", now_et=at_17_et, order_type="LIMIT"
        )
        == "OPEN"
    )
    assert (
        kis_broker._kis_event_type_from_ccnl_row(
            base_row, order_date="20261228", now_et=at_20_15_et, order_type="LIMIT"
        )
        == "EXPIRED"
    )
    # Regular LIMIT explicitly marked without after-market extension expires after 16:00 ET
    assert (
        kis_broker._kis_event_type_from_ccnl_row(
            {**base_row, "usa_amk_exts_rqst_yn": "N"},
            order_date="20261228",
            now_et=at_17_et,
            order_type="LIMIT",
        )
        == "EXPIRED"
    )


def test_order_admin_notifies_order_modified_callback_on_toss_modify(monkeypatch):
    from infrastructure import order_admin
    from infrastructure.toss import order_admin as toss_order_admin

    linked = []
    order_admin.configure_order_modified_callback(
        lambda broker, old_id, new_id: linked.append((broker, old_id, new_id))
    )
    monkeypatch.setattr(toss_order_admin.auth, "load_access_token", lambda: "token")
    monkeypatch.setattr(toss_order_admin.account_cache, "get_default_account_seq", lambda _tok: 7)
    monkeypatch.setattr(
        toss_order_admin.toss_orders,
        "modify_order",
        lambda **_kw: {"orderId": "toss-new-2"},
    )
    try:
        res, err = order_admin.execute_manage_action(
            "TOSS",
            "1",
            {"orderId": "toss-old-1", "symbol": "SOXL", "currency": "USD"},
            new_price="26.00",
        )
        assert err is None
        assert res is not None
        assert linked == [("toss", "toss-old-1", "toss-new-2")]
    finally:
        order_admin.configure_order_modified_callback(None)
