"""Regression tests for shared domain order formatting helpers."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from application.ports.order_normalization import (
    extract_order_id,
    format_toss_side_label,
    normalize_broker_order_id,
    resolve_toss_order_label,
)
from domain.order_formatting import (
    first_present_value,
    format_iso_order_time,
    format_order_quantity,
    mask_order_id,
)


def test_first_present_value_skips_missing_and_sentinels():
    assert first_present_value(None, float("nan"), "", "nan", "None", "Unknown", "42") == "42"
    assert first_present_value(None, "", default="fallback") == "fallback"


def test_format_order_quantity_compacts_whole_and_preserves_fraction():
    assert format_order_quantity(None) == "0"
    assert format_order_quantity("10.000") == "10"
    assert format_order_quantity("1.2500") == "1.25"
    assert format_order_quantity(float("nan")) == "0"


def test_mask_order_id_and_extract_order_id():
    assert mask_order_id("1234") == "***"
    assert mask_order_id("12345678") == "***5678"
    assert mask_order_id("short-123") == "***-123"
    assert mask_order_id("20260701-abcdef-999999") == "202607...999999"
    assert mask_order_id("Unknown") == "Unknown"
    assert mask_order_id(None) == "***"
    assert extract_order_id({"odno": float("nan"), "orderid": "toss-1"}) == "toss-1"


def test_toss_order_labels_and_iso_time():
    assert resolve_toss_order_label("LIMIT", "CLS") == "LOC"
    assert resolve_toss_order_label("MARKET", "CLS") == "MOC"
    assert resolve_toss_order_label("LIMIT", "OPG") == "OPG"
    assert format_toss_side_label("BUY", "LIMIT", "CLS") == "LOC Buy"
    assert format_toss_side_label("SELL", "MARKET", "DAY", include_market=False) == "Sell"
    assert format_toss_side_label("SELL", "MARKET", "DAY", include_market=True) == "Market Sell"
    assert format_iso_order_time("2026-07-01T19:51:05.425+09:00") == "19:51:05"


def test_normalize_broker_order_id():
    assert normalize_broker_order_id("kis", "0030123456") == "30123456"
    assert normalize_broker_order_id("kis", "0000000000") == "0"
    assert normalize_broker_order_id("kis", "30123456") == "30123456"
    assert normalize_broker_order_id("toss", "00abc-Token") == "00abc-Token"
    assert normalize_broker_order_id("toss", None) == ""
    assert normalize_broker_order_id("kis", float("nan")) == ""
