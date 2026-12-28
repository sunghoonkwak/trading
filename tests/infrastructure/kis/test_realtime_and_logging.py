import importlib.util
import sys
import types
from pathlib import Path

import pandas as pd

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
sys.path.insert(0, str(SRC_DIR))


def _load_event_handler(monkeypatch):
    from infrastructure import text_format

    fake_infrastructure = types.ModuleType("infrastructure")
    fake_infrastructure.text_format = text_format
    fake_kis = types.ModuleType("infrastructure.kis")
    fake_event_bus = types.ModuleType("infrastructure.event_bus")
    fake_event_bus.print_viewer = lambda *args, **kwargs: None
    fake_event_pipe = types.ModuleType("infrastructure.event_pipe")
    fake_event_pipe.print_viewer = lambda *args, **kwargs: None
    fake_display = types.ModuleType("infrastructure.display")
    fake_display.add_alert = lambda *args, **kwargs: None
    fake_display.remove_order_state = lambda *args, **kwargs: None
    fake_trading_config = types.ModuleType("infrastructure.trading_configuration")
    fake_trading_config.get_stock_info = lambda _code: None
    fake_kis_market_codes = types.ModuleType("infrastructure.kis.market_codes")
    fake_kis_market_codes.strip_market_prefix = lambda value: value
    fake_ws_parser = types.ModuleType("infrastructure.kis.ws_parser")
    fake_ws_parser.mask_dict_for_log = lambda value: value
    fake_kis_constants = types.ModuleType("infrastructure.kis.constants")
    fake_kis_constants.US_EXCHANGE_CODES = frozenset(
        {"NAS", "NASD", "NASDAQ", "NYS", "NYSE", "AMS", "AMEX"}
    )
    fake_kis.ws_parser = fake_ws_parser
    fake_kis.constants = fake_kis_constants
    fake_kis.market_codes = fake_kis_market_codes
    fake_infrastructure.kis = fake_kis
    fake_order_admin = types.ModuleType("infrastructure.order_admin")
    fake_order_admin.sync_open_orders = lambda: None

    monkeypatch.setitem(sys.modules, "infrastructure", fake_infrastructure)
    monkeypatch.setitem(sys.modules, "infrastructure.kis", fake_kis)
    monkeypatch.setitem(sys.modules, "infrastructure.kis.market_codes", fake_kis_market_codes)
    monkeypatch.setitem(sys.modules, "infrastructure.event_bus", fake_event_bus)
    monkeypatch.setitem(sys.modules, "infrastructure.event_pipe", fake_event_pipe)
    monkeypatch.setitem(sys.modules, "infrastructure.display", fake_display)
    monkeypatch.setitem(
        sys.modules,
        "infrastructure.trading_configuration",
        fake_trading_config,
    )
    monkeypatch.setitem(sys.modules, "infrastructure.kis.constants", fake_kis_constants)
    monkeypatch.setitem(sys.modules, "infrastructure.kis.ws_parser", fake_ws_parser)
    monkeypatch.setitem(sys.modules, "infrastructure.order_admin", fake_order_admin)

    spec = importlib.util.spec_from_file_location(
        "event_handler_under_test",
        SRC_DIR / "infrastructure" / "kis" / "event_handler.py",
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_domestic_tick_logs_from_websocket_row(monkeypatch):
    event_handler = _load_event_handler(monkeypatch)
    messages = []

    monkeypatch.setattr(
        event_handler.trading_config,
        "get_stock_info",
        lambda code: {"name": "Samsung"} if code == "005930" else None,
    )
    monkeypatch.setattr(
        event_handler,
        "print_viewer",
        lambda category, level, message: messages.append((category, level, message)),
    )

    row = pd.Series(
        {
            "MKSC_SHRN_ISCD": "005930",
            "STCK_CNTG_HOUR": "091500",
            "STCK_PRPR": "70000",
            "CNTG_VOL": "12",
            "PRDY_VRSS": "100",
            "PRDY_CTRT": "0.14",
            "PRDY_VRSS_SIGN": "2",
        }
    )

    assert event_handler._handle_domestic_market("H0UNCNT0", row) is True

    assert len(messages) == 1
    assert messages[0][0] == "MKT"
    assert messages[0][1] == "INFO"
    assert "005930" in messages[0][2]
    assert "70,000" in messages[0][2]


import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))


def test_kis_logger_logs_response_headers_and_body(caplog):
    from infrastructure.kis.logger import wrap_http_request_for_kis_logging

    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return FakeResponse(
            500,
            {"tr_id": "TTTC8434R", "authorization": "secret"},
            '{"rt_cd":"1","msg_cd":"EGW00201","msg1":"초당 거래건수를 초과하였습니다."}',
        )

    wrapped = wrap_http_request_for_kis_logging(fake_request)

    with caplog.at_level(logging.DEBUG):
        response = wrapped(
            "GET",
            "https://openapi.koreainvestment.com:9443/uapi/domestic-stock/v1/trading/inquire-balance",
            headers={"authorization": "Bearer token", "appkey": "app-key"},
            params={"CANO": "12345678", "ACNT_PRDT_CD": "01"},
        )

    assert response.status_code == 500
    assert calls[0][0] == "GET"
    log_text = caplog.text
    assert "[KISAPI] response" in log_text
    assert "EGW00201" in log_text
    assert "초당 거래건수를 초과하였습니다." in log_text
    assert "tr_id" in log_text
    assert "secret" not in log_text
    assert "Bearer token" not in log_text
    assert "app-key" not in log_text
    assert "12345678" not in log_text


def test_kis_logger_masks_json_string_payloads(caplog):
    from infrastructure.kis.logger import wrap_http_request_for_kis_logging

    def fake_request(method, url, **kwargs):
        return FakeResponse(
            200,
            {},
            '{"ctx_area_fk100":"12345678^01^cursor","rt_cd":"0"}',
        )

    wrapped = wrap_http_request_for_kis_logging(fake_request)

    with caplog.at_level(logging.DEBUG):
        wrapped(
            "POST",
            "https://openapi.koreainvestment.com:9443/oauth2/Approval",
            data='{"appkey":"app-key","secretkey":"secret-key"}',
        )

    log_text = caplog.text
    assert "app-key" not in log_text
    assert "secret-key" not in log_text
    assert "12345678" not in log_text
    assert "'appkey': '***'" in log_text
    assert "'ctx_area_fk100': '***'" in log_text


def test_sanitize_for_log_masks_existing_kis_sensitive_shapes():
    from infrastructure.kis.logger import sanitize_for_log

    payload = {
        "authorization": "Bearer token",
        "my_hts_id": "hts-id",
        "tr_key": "real-key",
        "approval_key": "approval",
        "body": {
            "input": {
                "CANO": "12345678",
                "ACNT_PRDT_CD": "01",
                "ctx_area_fk100": "12345678^01^cursor",
                "STCK_SHRN_ISCD": "SOXL",
            }
        },
    }

    assert sanitize_for_log(payload) == {
        "authorization": "***",
        "my_hts_id": "***",
        "tr_key": "***",
        "approval_key": "***",
        "body": {
            "input": {
                "CANO": "***",
                "ACNT_PRDT_CD": "***",
                "ctx_area_fk100": "***",
                "STCK_SHRN_ISCD": "SOXL",
            }
        },
    }


def test_kis_logger_logs_websocket_send_with_sanitized_payload(caplog):
    from infrastructure.kis.logger import log_ws_send

    message = {
        "header": {"approval_key": "approval"},
        "body": {"input": {"tr_id": "H0STCNI0", "tr_key": "real-key"}},
    }

    with caplog.at_level(logging.INFO):
        log_ws_send(message)

    log_text = caplog.text
    assert "send message >>" in log_text
    assert '"approval_key": "***"' in log_text
    assert "real-key" not in log_text
    assert "H0STCNI0" in log_text


class FakeResponse:
    def __init__(self, status_code, headers, text):
        self.status_code = status_code
        self.headers = headers
        self.text = text

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
sys.path.insert(0, str(SRC_DIR))

from infrastructure.kis.ws_parser import (
    build_schema_drift_alert,
    mask_dict_for_log,
    mask_record_for_log,
    normalize_record,
    should_log_normalization,
    should_send_schema_drift_alert,
    split_records,
)


def test_normalize_record_pads_missing_trailing_fields():
    record, note = normalize_record(["a", "b"], ["A", "B", "C"])

    assert record == ["a", "b", ""]
    assert "padded 1 missing field" in note
    assert "C" in note


def test_normalize_record_truncates_extra_fields():
    record, note = normalize_record(["a", "b", "c"], ["A", "B"])

    assert record == ["a", "b"]
    assert note == "truncated 1 extra field(s)"


def test_split_records_keeps_single_record_extra_fields_together():
    records = split_records(["a", "b", "c"], count=1, real_size=2)

    assert records == [["a", "b", "c"]]


def test_split_records_chunks_multiple_records_and_skips_incomplete_tail():
    records = split_records(["a", "b", "c", "d", "tail"], count=2, real_size=2)

    assert records == [["a", "b"], ["c", "d"]]


def test_mask_record_for_log_preserves_positions_and_masks_sensitive_fields():
    record = ["cust", "acct", "order", "ticker", "10"]
    columns = ["CUST_ID", "ACNT_NO", "ODER_NO", "STCK_SHRN_ISCD", "CNTG_QTY"]

    masked = mask_record_for_log(record, columns)

    assert masked == ["***", "***", "***", "ticker", "10"]


def test_mask_dict_for_log_masks_sensitive_fields():
    data = {
        "CUST_ID": "customer",
        "ACNT_NO": "account",
        "ODER_NO": "order",
        "ACNT_NAME": "name",
        "STCK_SHRN_ISCD": "SOXL",
        "nested": {"orderId": "toss-12345"},
    }

    masked = mask_dict_for_log(data)

    assert masked == {
        "CUST_ID": "***",
        "ACNT_NO": "***",
        "ODER_NO": "***",
        "ACNT_NAME": "***",
        "STCK_SHRN_ISCD": "SOXL",
        "nested": {"orderId": "***"},
    }


def test_should_not_log_expected_compatibility_truncation():
    assert should_log_normalization("truncated 54 extra field(s)", True) is False


def test_should_log_padding_even_with_compatibility_fix():
    assert should_log_normalization("padded 1 missing field(s): ['CNTG_UNPR12']", True) is True


def test_should_rate_limit_schema_drift_alerts_by_tr_id():
    sent_at = {}

    assert should_send_schema_drift_alert(sent_at, "H0GSCNI0", now=100.0) is True
    assert should_send_schema_drift_alert(sent_at, "H0GSCNI0", now=200.0) is False
    assert should_send_schema_drift_alert(sent_at, "H0GSCNI0", now=3701.0) is True


def test_build_schema_drift_alert_has_summary_without_raw_record():
    alert = build_schema_drift_alert(
        "H0GSCNI0",
        "padded 1 missing field(s): ['CNTG_UNPR12']",
        field_count=24,
        column_count=25,
    )
    rendered = str(alert)

    assert "KIS WebSocket schema drift" in rendered
    assert "TR: H0GSCNI0" in rendered
    assert "fields=24 columns=25" in rendered
    assert "record=" not in rendered


def test_ws_manager_keeps_thread_reference_when_stop_times_out(monkeypatch):
    from infrastructure.kis.ws_manager import WSManager

    class FakeThread:
        join_timeout = None

        def is_alive(self):
            return True

        def join(self, timeout=None):
            self.join_timeout = timeout

    class FakeWS:
        stopped = False

        def stop(self):
            self.stopped = True

    manager = WSManager()
    manager._ws_instance = FakeWS()
    manager._ws_thread = FakeThread()

    manager.stop()

    assert manager._ws_instance is not None
    assert manager._ws_thread is not None
    assert manager._ws_instance.stopped is True
    assert manager._ws_thread.join_timeout == 5.0
