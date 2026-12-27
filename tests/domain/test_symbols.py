"""Tests for KR/US symbol and metadata classification."""

from domain.portfolio.symbols import is_kr_asset, is_krx_symbol


def test_is_krx_symbol_accepts_numeric_and_alphanumeric_six_char_codes():
    assert is_krx_symbol("005930") is True
    assert is_krx_symbol("0101N0") is True
    assert is_krx_symbol("00593A") is True
    assert is_krx_symbol("AAPL") is False
    assert is_krx_symbol("GOOGLL") is False
    assert is_krx_symbol("BRK.B") is False
    assert is_krx_symbol("") is False
    assert is_krx_symbol(None) is False


def test_is_kr_asset_prefers_metadata_over_symbol_shape():
    assert is_kr_asset(ticker="0101N0") is True
    assert is_kr_asset(ticker="AAPL", currency="KRW") is True
    assert is_kr_asset(ticker="005930", currency="USD") is False
    assert is_kr_asset(ticker="CUSTOM", market="KOSDAQ") is True
    assert is_kr_asset(ticker="0101N0", market="NASDAQ") is False
