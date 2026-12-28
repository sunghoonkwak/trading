import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from infrastructure.kis import event_handler as kis_event_handler


def _domestic_execution_row(quantity="1", time="091500"):
    return {
        "STCK_SHRN_ISCD": "005930",
        "STCK_CNTG_HOUR": time,
        "CNTG_YN": "2",
        "RCTF_CLS": "0",
        "RFUS_YN": "0",
        "ODER_NO": "12345678",
        "SELN_BYOV_CLS": "02",
        "CNTG_QTY": quantity,
        "CNTG_UNPR": "70000",
    }


def _capture_domestic_order_effects(monkeypatch):
    effects = {"alerts": [], "notifications": [], "removed": [], "syncs": 0}
    kis_event_handler._recent_order_events.clear()
    monkeypatch.setattr(
        kis_event_handler.trading_config,
        "get_stock_info",
        lambda _code: {"name": "Samsung"},
    )
    monkeypatch.setattr(
        kis_event_handler,
        "add_alert",
        lambda *args, **kwargs: effects["alerts"].append((args, kwargs)),
    )
    kis_event_handler.configure_notification_sender(effects["notifications"].append)
    monkeypatch.setattr(
        kis_event_handler,
        "remove_order_state",
        lambda order_no: effects["removed"].append(order_no),
    )
    monkeypatch.setattr(
        kis_event_handler,
        "_schedule_open_order_sync",
        lambda: effects.__setitem__("syncs", effects["syncs"] + 1),
    )
    return effects


def test_on_result_suppresses_duplicate_order_notifications(monkeypatch):
    effects = _capture_domestic_order_effects(monkeypatch)
    frame = pd.DataFrame([_domestic_execution_row()])

    kis_event_handler.on_result(None, "H0STCNI0", frame, {})
    kis_event_handler.on_result(None, "H0STCNI0", frame, {})

    assert len(effects["alerts"]) == 1
    assert len(effects["notifications"]) == 1
    assert effects["removed"] == ["12345678"]
    assert effects["syncs"] == 1


def test_order_sync_is_started_after_websocket_callback_returns(monkeypatch):
    started = []
    synced = []

    class FakeThread:
        def __init__(self, *, target, daemon, name):
            self._target = target
            started.append(self)

        def start(self):
            return None

    monkeypatch.setattr(kis_event_handler, "Thread", FakeThread)
    kis_event_handler.configure_open_order_syncer(lambda: synced.append(True))
    try:
        kis_event_handler._schedule_open_order_sync()

        assert len(started) == 1
        assert synced == []
        started[0]._target()
        assert synced == [True]
    finally:
        kis_event_handler.configure_open_order_syncer(None)


def test_on_result_keeps_distinct_partial_fills(monkeypatch):
    effects = _capture_domestic_order_effects(monkeypatch)

    kis_event_handler.on_result(
        None,
        "H0STCNI0",
        pd.DataFrame([_domestic_execution_row(quantity="1", time="091500")]),
        {},
    )
    kis_event_handler.on_result(
        None,
        "H0STCNI0",
        pd.DataFrame([_domestic_execution_row(quantity="2", time="091501")]),
        {},
    )

    assert len(effects["alerts"]) == 2
    assert len(effects["notifications"]) == 2
    assert effects["syncs"] == 2


def test_on_result_reports_empty_frames_without_dispatching(monkeypatch):
    messages = []
    monkeypatch.setattr(
        kis_event_handler,
        "print_viewer",
        lambda *args: messages.append(args),
    )

    kis_event_handler.on_result(None, "H0STCNI0", pd.DataFrame(), {})

    assert messages == [("SYS", "ERROR", "System Message received for TR: H0STCNI0")]


def test_domestic_order_parse_error_has_no_notification_side_effect(monkeypatch):
    messages = []

    def unexpected_side_effect(*args, **kwargs):
        raise AssertionError("unexpected notification side effect")

    monkeypatch.setattr(
        kis_event_handler,
        "print_viewer",
        lambda *args: messages.append(args),
    )
    monkeypatch.setattr(
        kis_event_handler,
        "add_alert",
        unexpected_side_effect,
    )
    kis_event_handler.configure_notification_sender(unexpected_side_effect)
    kis_event_handler.configure_open_order_syncer(unexpected_side_effect)

    row = pd.Series({"STCK_SHRN_ISCD": "005930"})

    assert kis_event_handler._handle_domestic_order(row)
    assert messages[0][0:2] == ("SYS", "ERROR")
    assert messages[0][2].startswith("Error parsing H0STCNI0:")


def test_domestic_market_accepts_alphanumeric_krx_symbol(monkeypatch):
    messages = []
    monkeypatch.setattr(
        kis_event_handler.trading_config,
        "get_stock_info",
        lambda code: {"name": "KRX ETN"} if code == "0101N0" else None,
    )
    monkeypatch.setattr(
        kis_event_handler,
        "print_viewer",
        lambda *args: messages.append(args),
    )

    row = pd.Series(
        {
            "MKSC_SHRN_ISCD": "0101N0",
            "STCK_CNTG_HOUR": "093000",
            "STCK_PRPR": "12500",
            "CNTG_VOL": "10",
            "PRDY_VRSS": "100",
            "PRDY_CTRT": "0.80",
            "PRDY_VRSS_SIGN": "2",
        }
    )

    assert kis_event_handler._handle_domestic_market("H0UNCNT0", row) is True
    assert len(messages) == 1
    parts = [part.strip() for part in messages[0][2].split("|")]
    assert len(parts) == 6
    assert parts[1] == "0101N0"
    assert parts[2] == "12,500(10)"
    assert parts[3] == "+100(+0.80%)"
    assert parts[4] == "---"
    assert parts[5] == "-"


def test_overseas_market_formats_canonical_six_column_mkt_schema(monkeypatch):
    messages = []
    monkeypatch.setattr(
        kis_event_handler.trading_config,
        "get_stock_info",
        lambda code: {"name": "Apple Inc.", "market": "NAS"} if code == "AAPL" else None,
    )
    monkeypatch.setattr(
        kis_event_handler,
        "print_viewer",
        lambda *args: messages.append(args),
    )

    row = pd.Series(
        {
            "SYMB": "DNASAAPL",
            "XHMS": "101500",
            "LAST": "178.50",
            "EVOL": "25",
            "DIFF": "-1.50",
            "RATE": "-0.83",
            "SIGN": "5",
            "LOW": "177.00",
            "HIGH": "180.00",
        }
    )

    assert kis_event_handler._handle_overseas_market("HDFSCNT0", row) is True
    assert len(messages) == 1
    assert messages[0][0:2] == ("MKT", "INFO")
    parts = [part.strip() for part in messages[0][2].split("|")]
    assert parts == [
        "Apple Inc.",
        "AAPL",
        "178.50(25)",
        "-1.50(-0.83%)",
        "177.00~180.00",
        "-",
    ]


def test_overseas_order_fallback_timestamp_recognizes_short_us_exchange_codes(
    monkeypatch, caplog
):
    import logging
    from datetime import datetime as real_datetime

    seen_tzs = []

    class FakeDateTime:
        @classmethod
        def now(cls, tz=None):
            seen_tzs.append(getattr(tz, "key", None))
            return real_datetime(2026, 7, 15, 10, 30, 45, tzinfo=tz)

    monkeypatch.setattr(kis_event_handler, "datetime", FakeDateTime)
    monkeypatch.setattr(
        kis_event_handler.trading_config,
        "get_stock_info",
        lambda code: {"name": "QQQM", "market": "NAS"} if code == "QQQM" else None,
    )
    monkeypatch.setattr(kis_event_handler, "add_alert", lambda *args, **kwargs: None)
    kis_event_handler.configure_notification_sender(lambda _msg: None)
    monkeypatch.setattr(kis_event_handler, "_schedule_open_order_sync", lambda: None)

    row = pd.Series(
        {
            "STCK_SHRN_ISCD": "QQQM",
            "STCK_CNTG_HOUR": "000000",
            "CNTG_YN": "1",
            "RCTF_CLS": "01",
            "RFUS_YN": "N",
            "ODER_NO": "98765432",
            "SELN_BYOV_CLS": "02",
            "CNTG_QTY": "1",
            "CNTG_UNPR": "200.00",
        }
    )

    with caplog.at_level(logging.INFO):
        assert kis_event_handler._handle_overseas_order("H0GSCNI0", row) is True
    assert seen_tzs == ["America/New_York"]
    assert "10:30:45|Buy|COR|" in caplog.text


def test_pingpong_logs_kis_prefix(monkeypatch):
    messages = []
    monkeypatch.setattr(
        kis_event_handler,
        "print_viewer",
        lambda *args: messages.append(args),
    )

    kis_event_handler.on_result(None, "PINGPONG", pd.DataFrame(), {})

    assert messages == [("SYS", "INFO", "[KIS] PINGPONG received")]


def test_kis_order_logs_mask_raw_order_numbers(monkeypatch, caplog):
    import logging

    effects = _capture_domestic_order_effects(monkeypatch)
    domestic_row = _domestic_execution_row()
    domestic_row["ODER_NO"] = "0009876543"
    frame = pd.DataFrame([domestic_row])

    with caplog.at_level(logging.INFO):
        kis_event_handler.on_result(None, "H0STCNI0", frame, {})
        kis_event_handler.on_result(None, "H0STCNI0", frame, {})

    assert "0009876543" not in caplog.text
    assert "No:***6543" in caplog.text
    assert "Skipping duplicate KIS order event: ***6543" in caplog.text
    # UI removal still receives the raw order number.
    assert effects["removed"] == ["0009876543"]

    caplog.clear()
    overseas_row = pd.Series(
        {
            "STCK_SHRN_ISCD": "QQQM",
            "STCK_CNTG_HOUR": "101500",
            "CNTG_YN": "2",
            "RCTF_CLS": "00",
            "RFUS_YN": "N",
            "ODER_NO": "0001122334",
            "SELN_BYOV_CLS": "02",
            "CNTG_QTY": "1",
            "CNTG_UNPR": "200.00",
        }
    )
    overseas_frame = pd.DataFrame([overseas_row])
    with caplog.at_level(logging.INFO):
        kis_event_handler.on_result(None, "H0GSCNI0", overseas_frame, {})
        kis_event_handler.on_result(None, "H0GSCNI0", overseas_frame, {})

    assert "0001122334" not in caplog.text
    assert "No:***2334" in caplog.text
    assert "Skipping duplicate KIS order event: ***2334" in caplog.text


def test_kis_overseas_order_tags_strategy_and_manual_when_recorder_configured(
    monkeypatch,
):
    from application.ports.contracts import OrderAttribution

    effects = _capture_domestic_order_effects(monkeypatch)
    recorded_events = []

    def fake_recorder(event):
        recorded_events.append(event)
        if event.order_id == "0030123456":
            return OrderAttribution(
                broker="kis",
                date="2026-12-28",
                strategy_key="raoeo",
                label="RAOEO",
                reason="RAOEO Buy",
                correlation_id="corr-1",
                execution_status="FILLED",
            )
        return None

    kis_event_handler.configure_order_event_recorder(fake_recorder)
    try:
        strategy_row = pd.DataFrame(
            [
                {
                    "STCK_SHRN_ISCD": "SOXL",
                    "STCK_CNTG_HOUR": "101500",
                    "CNTG_YN": "2",
                    "RCTF_CLS": "00",
                    "RFUS_YN": "N",
                    "ODER_NO": "0030123456",
                    "OODER_NO": "0000000000",
                    "SELN_BYOV_CLS": "02",
                    "CNTG_QTY": "5",
                    "CNTG_UNPR": "254000",
                }
            ]
        )
        manual_row = pd.DataFrame(
            [
                {
                    "STCK_SHRN_ISCD": "AAPL",
                    "STCK_CNTG_HOUR": "101600",
                    "CNTG_YN": "2",
                    "RCTF_CLS": "00",
                    "RFUS_YN": "N",
                    "ODER_NO": "0030999999",
                    "OODER_NO": "0000000000",
                    "SELN_BYOV_CLS": "02",
                    "CNTG_QTY": "1",
                    "CNTG_UNPR": "2000000",
                }
            ]
        )
        kis_event_handler.on_result(None, "H0GSCNI0", strategy_row, {})
        kis_event_handler.on_result(None, "H0GSCNI0", manual_row, {})
    finally:
        kis_event_handler.configure_order_event_recorder(None)

    assert len(recorded_events) == 2
    assert recorded_events[0].order_id == "0030123456"
    assert recorded_events[0].original_order_id is None
    assert recorded_events[0].filled_qty == 5.0
    assert recorded_events[0].filled_price == 25.4
    assert "[KIS][RAOEO] EXE" in str(effects["notifications"][0])
    assert "[KIS][MANUAL] EXE" in str(effects["notifications"][1])
    assert effects["alerts"][0][0][0].startswith("[KIS][RAOEO][EXE]")
    assert effects["alerts"][1][0][0].startswith("[KIS][MANUAL][EXE]")
