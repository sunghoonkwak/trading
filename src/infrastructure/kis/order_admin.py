# -*- coding: utf-8 -*-
"""KIS broker adapter for open-order queries, actions, and display formatting."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from infrastructure import runtime_settings


def _get_trenv():
    from infrastructure.kis.kis_api import kis_auth as ka

    return ka.getTREnv()


def _get_domestic_order_endpoints():
    from infrastructure.kis.kis_api.domestic_stock.inquire_psbl_rvsecncl.inquire_psbl_rvsecncl import (
        inquire_psbl_rvsecncl,
    )
    from infrastructure.kis.kis_api.domestic_stock.order_rvsecncl.order_rvsecncl import (
        order_rvsecncl,
    )

    return inquire_psbl_rvsecncl, order_rvsecncl


def _get_overseas_order_endpoints():
    from infrastructure.kis.kis_api.overseas_stock.inquire_nccs.inquire_nccs import (
        inquire_nccs as inquire_nccs_overseas,
    )
    from infrastructure.kis.kis_api.overseas_stock.order_rvsecncl.order_rvsecncl import (
        order_rvsecncl as order_rvsecncl_overseas,
    )

    return inquire_nccs_overseas, order_rvsecncl_overseas


def format_kis_order_time(row_l: Dict[str, Any]) -> Optional[str]:
    """Format KIS HHMMSS ``ord_tmd`` value into ``HH:MM:SS``."""
    raw_time = row_l.get("ord_tmd", "")
    if raw_time is None or pd.isna(raw_time):
        return None

    raw_time = str(raw_time)
    if raw_time and len(raw_time) == 6:
        return f"{raw_time[:2]}:{raw_time[2:4]}:{raw_time[4:]}"
    return None


def format_kis_domestic_order_for_display(
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    """Extract display tuple ``(side, price, qty, time_str)`` for a KIS KR order."""
    side = "Buy" if row_l.get("sll_buy_dvsn_cd") == "02" else "Sell"
    price = str(int(float(row_l.get("ord_unpr", "0"))))
    qty = str(row_l.get("psbl_qty", 0))
    return side, price, qty, format_kis_order_time(row_l)


def format_kis_overseas_order_for_display(
    row_l: Dict[str, Any],
) -> Tuple[str, str, str, Optional[str]]:
    """Extract display tuple ``(side, price, qty, time_str)`` for a KIS US order."""
    side_text = row_l.get(
        "sll_buy_dvsn_cd_name",
        row_l.get("sll_buy_dvsn_name", ""),
    ).strip()
    if not side_text or side_text in ["?", "nan", "None", ""]:
        side = "Buy" if row_l.get("sll_buy_dvsn_cd") == "02" else "Sell"
    elif "매수" in side_text:
        side = side_text.replace("매수", " Buy")
    elif "매도" in side_text:
        side = side_text.replace("매도", " Sell")
    else:
        side = side_text

    p_val = row_l.get(
        "ft_ord_unpr3",
        row_l.get(
            "ft_ord_unpr4",
            row_l.get("ovrs_ord_unpr", row_l.get("ord_unpr", "0")),
        ),
    )
    try:
        p_float = float(p_val)
        price = f"{p_float:.2f}" if p_float > 0 else "Market"
    except Exception:
        price = "0"

    q_val = row_l.get(
        "nccs_qty",
        row_l.get("ft_ord_qty4", row_l.get("ord_qty", 0)),
    )
    qty = str(int(float(q_val)))
    return side, price, qty, format_kis_order_time(row_l)


def fetch_kis_open_orders() -> Tuple[pd.DataFrame, pd.DataFrame, int, int]:
    """Fetch KIS overseas and optional domestic open orders.

    Returns ``(df_us, df_kr, fetch_attempts, successful_fetches)``.
    """
    df_us = pd.DataFrame()
    df_kr = pd.DataFrame()
    fetch_attempts = 0
    successful_fetches = 0

    if not runtime_settings.is_kis_rest_api_enabled():
        return df_us, df_kr, fetch_attempts, successful_fetches

    fetch_attempts += 1
    if runtime_settings.is_kis_domestic_enabled():
        fetch_attempts += 1

    try:
        trenv = _get_trenv()
        cano = trenv.my_acct
        prod = trenv.my_prod
        inquire_nccs_overseas, _ = _get_overseas_order_endpoints()
        df_us = inquire_nccs_overseas(
            cano=cano,
            acnt_prdt_cd=prod,
            ovrs_excg_cd="NASD",
            sort_sqn="DS",
            FK200="",
            NK200="",
        )
        if not df_us.empty:
            df_us["_market"] = "US"
        successful_fetches += 1
    except Exception as exc:
        logging.error("[OrderAdmin] US order fetch failed: %s", exc)

    if runtime_settings.is_kis_domestic_enabled():
        try:
            trenv = _get_trenv()
            cano = trenv.my_acct
            prod = trenv.my_prod
            inquire_psbl_rvsecncl, _ = _get_domestic_order_endpoints()
            df_kr = inquire_psbl_rvsecncl(
                cano=cano,
                acnt_prdt_cd=prod,
                inqr_dvsn_1="0",
                inqr_dvsn_2="0",
            )
            if not df_kr.empty:
                df_kr["_market"] = "KR"
            successful_fetches += 1
        except Exception as exc:
            logging.error("[OrderAdmin] KR order fetch failed: %s", exc)

    return df_us, df_kr, fetch_attempts, successful_fetches


def _execute_kis_domestic_manage_action(
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    if not runtime_settings.is_kis_domestic_enabled():
        return None, "KIS domestic order management is disabled"

    trenv = _get_trenv()
    cano = trenv.my_acct
    prod = trenv.my_prod
    _, order_rvsecncl = _get_domestic_order_endpoints()
    return order_rvsecncl(
        env_dv="real",
        cano=cano,
        acnt_prdt_cd=prod,
        krx_fwdg_ord_orgno=order_data.get(
            "ord_gno_brno",
            order_data.get("krx_fwdg_ord_orgno", ""),
        ),
        orgn_odno=order_no,
        ord_dvsn=order_data.get("ord_dvsn_cd", order_data.get("ord_dvsn", "00")),
        rvse_cncl_dvsn_cd="02" if action_type == "2" else "01",
        ord_qty=order_data.get("psbl_qty"),
        ord_unpr=new_price if action_type == "1" else "0",
        qty_all_ord_yn="Y",
        excg_id_dvsn_cd=order_data.get("excg_id_dvsn_cd", "KRX"),
    )


def _execute_kis_overseas_manage_action(
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    trenv = _get_trenv()
    cano = trenv.my_acct
    prod = trenv.my_prod
    _, order_rvsecncl_overseas = _get_overseas_order_endpoints()

    qty = order_data.get(
        "nccs_qty",
        order_data.get("ft_ord_qty4", order_data.get("ord_qty", 0)),
    )
    return order_rvsecncl_overseas(
        cano=cano,
        acnt_prdt_cd=prod,
        ovrs_excg_cd=order_data.get("ovrs_excg_cd", "NASD"),
        pdno=order_data.get("pdno"),
        orgn_odno=order_no,
        rvse_cncl_dvsn_cd="02" if action_type == "2" else "01",
        ord_qty=str(qty),
        ovrs_ord_unpr=new_price if action_type == "1" else "0",
        mgco_aptm_odno="",
        ord_svr_dvsn_cd="0",
        env_dv="real",
    )


def execute_kis_manage_action(
    market: str,
    action_type: str,
    order_no: str,
    order_data: Dict[str, Any],
    new_price: Optional[str],
) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    """Execute a KIS domestic or overseas cancel/correction request."""
    if not runtime_settings.is_kis_rest_api_enabled():
        return None, "KIS REST API is disabled"

    if market == "KR":
        return _execute_kis_domestic_manage_action(
            action_type,
            order_no,
            order_data,
            new_price,
        )
    return _execute_kis_overseas_manage_action(
        action_type,
        order_no,
        order_data,
        new_price,
    )
