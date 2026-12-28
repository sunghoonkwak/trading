# -*- coding: utf-8 -*-
"""Packet handling infrastructure for KIS WebSocket events."""
import logging
from collections import OrderedDict
from datetime import datetime
from threading import Lock, Thread
from typing import NotRequired, TypedDict
from zoneinfo import ZoneInfo

import pandas as pd

from application.ports.contracts import (
    BrokerOrderEvent,
    OperatorNotification,
    OrderAttribution,
)
from domain.order_formatting import mask_order_id
from domain.portfolio.symbols import is_krx_symbol
from infrastructure import trading_configuration as trading_config
from infrastructure.display import add_alert, remove_order_state
from infrastructure.event_bus import print_viewer
from infrastructure.kis.constants import US_EXCHANGE_CODES
from infrastructure.kis.market_codes import strip_market_prefix
from infrastructure.kis.ws_parser import mask_dict_for_log
from infrastructure.text_format import format_number, get_fixed_width

_MAX_RECENT_ORDER_EVENTS = 1_000
_recent_order_events: OrderedDict[tuple[str, ...], None] = OrderedDict()
_notification_sender = None
_order_event_recorder = None
_open_order_syncer = None
_order_sync_lock = Lock()
_order_sync_running = False

_KIS_TAG_TO_LIFECYCLE = {
    "ODR": "OPEN",
    "EXE": "FILL",
    "CAN": "CANCELED",
    "COR": "REPLACED",
    "REJ": "REJECTED",
}


def configure_notification_sender(sender) -> None:
    """Inject notification delivery after the control plane starts."""
    global _notification_sender
    _notification_sender = sender


def configure_order_event_recorder(recorder) -> None:
    """Inject strategy-order lifecycle recorder for KIS WebSocket order events."""
    global _order_event_recorder
    _order_event_recorder = recorder


def configure_open_order_syncer(syncer) -> None:
    """Inject cross-broker open-order synchronization for KIS order events."""
    global _open_order_syncer
    _open_order_syncer = syncer


def _record_order_event(
    *,
    order_no: str,
    orig_order_no: str,
    order_val: str,
    qty_v: float | None,
    price_v: float | None,
    time_v: str,
    reason: str | None = None,
) -> tuple[bool, OrderAttribution | None]:
    if _order_event_recorder is None:
        return False, None
    lifecycle_type = _KIS_TAG_TO_LIFECYCLE.get(order_val)
    if not lifecycle_type:
        return True, None
    clean_orig = str(orig_order_no or "").strip()
    if clean_orig and clean_orig.isdigit() and clean_orig.lstrip("0") == "":
        clean_orig = ""
    fill_key = (
        f"{order_no}:{time_v}:{qty_v}:{price_v}"
        if lifecycle_type == "FILL"
        else None
    )
    event = BrokerOrderEvent(
        broker="kis",
        order_id=str(order_no or "").strip(),
        original_order_id=clean_orig or None,
        event_type=lifecycle_type,
        filled_qty=qty_v if lifecycle_type == "FILL" else None,
        filled_price=price_v if lifecycle_type == "FILL" else None,
        is_cumulative=False,
        reason=reason or None,
        fill_key=fill_key,
    )
    try:
        return True, _order_event_recorder(event)
    except Exception as exc:
        logging.warning(
            "[KIS] Failed to record order lifecycle event for %s: %s",
            mask_order_id(order_no),
            exc,
        )
        return True, None


def _send_notification(message: str) -> None:
    if _notification_sender is not None:
        _notification_sender(message)


def _run_open_order_sync() -> None:
    global _order_sync_running
    try:
        if _open_order_syncer is not None:
            _open_order_syncer()
    except Exception as error:
        logging.error("[KIS] Open-order sync failed: %s", error)
    finally:
        with _order_sync_lock:
            _order_sync_running = False


def _schedule_open_order_sync() -> None:
    global _order_sync_running
    with _order_sync_lock:
        if _order_sync_running:
            return
        _order_sync_running = True

    try:
        Thread(
            target=_run_open_order_sync,
            daemon=True,
            name="OpenOrderSyncThread",
        ).start()
    except Exception as error:
        with _order_sync_lock:
            _order_sync_running = False
        logging.error("[KIS] Failed to start open-order sync: %s", error)


class _MarketState(TypedDict):
    price: float
    ask: float
    bid: float
    change: float
    rate: float
    vol: float
    time: str
    sign_str: NotRequired[str]
    low: NotRequired[float]
    high: NotRequired[float]


class _MarketStateUpdate(TypedDict, total=False):
    price: float
    ask: float
    bid: float
    change: float
    rate: float
    vol: float
    time: str
    sign_str: str
    low: float
    high: float


def _format_mkt_message(
    *,
    name: str,
    ticker: str,
    price: float,
    vol: float,
    change: float,
    rate: float,
    sign_str: str = "",
    low: float = 0.0,
    high: float = 0.0,
    decimals: int = 0,
) -> str:
    """Format 6-column MKT line aligned with Toss WS and Web UI:
    ``Name|Ticker|Last(Vol)|Diff(Rate%)|Low~High|MyPnL%``
    """
    fixed_name = get_fixed_width(name, 20)
    fmt = f",.{decimals}f" if decimals > 0 else ","

    if price > 0:
        price_val = int(price) if decimals == 0 else price
        price_s = format(price_val, fmt)
        vol_s = format(int(vol), ",") if vol > 0 else ""
        last_col = f"{price_s}({vol_s})" if vol_s else price_s
    else:
        last_col = "---"

    if price > 0:
        clean_sign = sign_str.strip()
        if clean_sign == "+" or (not clean_sign and change > 0):
            prefix = "+"
        elif clean_sign == "-" or (not clean_sign and change < 0):
            prefix = "-"
        else:
            prefix = ""
        diff_val = int(abs(change)) if decimals == 0 else abs(change)
        diff_s = (
            f"{prefix}{format(diff_val, fmt)}"
            if prefix
            else format(0 if decimals == 0 else 0.0, fmt)
        )
        rate_s = f"{prefix}{abs(rate):.2f}%" if prefix else "0.00%"
        diff_col = f"{diff_s}({rate_s})"
    else:
        diff_col = "---"

    if low > 0 and high > 0:
        low_val = int(low) if decimals == 0 else low
        high_val = int(high) if decimals == 0 else high
        range_col = f"{format(low_val, fmt)}~{format(high_val, fmt)}"
    else:
        range_col = "---"

    return f"{fixed_name}|{ticker:<6}|{last_col}|{diff_col}|{range_col}|-"


def _is_duplicate_order_event(tr_id: str, row) -> bool:
    order_no = str(row.get("ODER_NO", "")).strip()
    if not order_no:
        return False

    event_key = (
        tr_id,
        order_no,
        str(row.get("STCK_SHRN_ISCD", "")).strip(),
        str(row.get("STCK_CNTG_HOUR", "")).strip(),
        str(row.get("CNTG_YN", "")).strip(),
        str(row.get("RCTF_CLS", "")).strip(),
        str(row.get("RFUS_YN", "")).strip(),
        str(row.get("CNTG_QTY", "")).strip(),
        str(row.get("CNTG_UNPR", "")).strip(),
    )
    if event_key in _recent_order_events:
        _recent_order_events.move_to_end(event_key)
        return True

    _recent_order_events[event_key] = None
    if len(_recent_order_events) > _MAX_RECENT_ORDER_EVENTS:
        _recent_order_events.popitem(last=False)
    return False


def _handle_domestic_market(tr_id: str, row) -> bool:
    """Handle domestic market data (H0UNASP0: orderbook, H0UNCNT0: tick)."""
    code = row['MKSC_SHRN_ISCD']

    # DEBUG: Log suspicious codes (not a 6-character KRX symbol)
    if not is_krx_symbol(code):
        logging.warning(
            f"[DEBUG-CORRUPTION] Invalid code detected! code={repr(code)}, "
            f"tr_id={tr_id}, row_keys={list(row.keys())}, "
            f"row_values={[str(v)[:20] for v in row.values()][:5]}"
        )
        return True  # Skip corrupted data

    state: _MarketState = {
        'price': 0,
        'ask': 0,
        'bid': 0,
        'change': 0,
        'rate': 0.0,
        'vol': 0,
        'time': '000000',
    }
    level = "DEBUG"

    if tr_id == "H0UNASP0":
        try:
            state.update({
                'time': row['BSOP_HOUR'],
                'ask': int(float(row['ASKP1'])),
                'bid': int(float(row['BID_PRC1'] if 'BID_PRC1' in row else row['BIDP1'])),
            })
        except:
            return True

    elif tr_id == "H0UNCNT0":
        try:
            sign = row['PRDY_VRSS_SIGN']
            update_kr: _MarketStateUpdate = {
                'time': row['STCK_CNTG_HOUR'],
                'price': int(float(row['STCK_PRPR'])),
                'vol': int(float(row['CNTG_VOL'])),
                'change': int(float(row['PRDY_VRSS'])),
                'rate': float(row['PRDY_CTRT']),
                'sign_str': "+" if sign in ['1', '2'] else "-" if sign in ['4', '5'] else " ",
            }
            if 'STCK_LWPR' in row and 'STCK_HGPR' in row:
                update_kr['low'] = int(float(row['STCK_LWPR']))
                update_kr['high'] = int(float(row['STCK_HGPR']))
            state.update(update_kr)
            level = "INFO"
        except:
            return True

    cfg = trading_config.get_stock_info(strip_market_prefix(code))
    if not cfg:
        return True

    msg = _format_mkt_message(
        name=cfg.get("name", "Unknown"),
        ticker=code,
        price=state.get('price', 0),
        vol=state.get('vol', 0),
        change=state.get('change', 0),
        rate=state.get('rate', 0.0),
        sign_str=state.get('sign_str', ""),
        low=state.get('low', 0),
        high=state.get('high', 0),
        decimals=0,
    )
    print_viewer("MKT", level, msg)
    return True


def _handle_overseas_market(tr_id: str, row) -> bool:
    """Handle overseas market data (HDFSASP0: orderbook, HDFSCNT0: tick)."""
    code = row.get('symb', row.get('SYMB'))
    if not code:
        return True

    # DEBUG: Log suspicious codes (longer than reasonable 12 chars, or all-numeric long codes)
    # Overseas codes: AAPL, NASDTSLA, etc. Usually alphanumeric.
    if len(code) > 12 or (len(code) > 6 and code.isdigit()):
        logging.warning(
            f"[DEBUG-CORRUPTION-OS] Suspicious overseas code! code={repr(code)}, "
            f"tr_id={tr_id}, row_values={[str(v)[:20] for v in row.values()][:5]}"
        )
        return True

    state: _MarketState = {
        'price': 0.0,
        'ask': 0.0,
        'bid': 0.0,
        'change': 0.0,
        'rate': 0.0,
        'vol': 0.0,
        'time': '000000',
    }
    level = "DEBUG"

    if tr_id == "HDFSASP0":
        try:
            state.update({
                'time': row.get('xhms', '000000'),
                'ask': float(row['pask1']),
                'bid': float(row['pbid1']),
            })
        except:
            return True

    elif tr_id == "HDFSCNT0":
        try:
            update: _MarketStateUpdate = {
                'time': row.get('XHMS', '000000'),
                'price': float(row['LAST']),
                'change': float(row['DIFF']),
                'rate': float(row['RATE']),
                'vol': float(row['EVOL']),
            }
            if 'PBID' in row:
                update['bid'] = float(row['PBID'])
            if 'PASK' in row:
                update['ask'] = float(row['PASK'])
            if 'LOW' in row and 'HIGH' in row:
                update['low'] = float(row['LOW'])
                update['high'] = float(row['HIGH'])
            sign = row.get('SIGN', '3')
            update['sign_str'] = "+" if sign in ['1', '2'] else "-" if sign in ['4', '5'] else " "
            state.update(update)
            level = "INFO"
        except:
            return True

    cfg = trading_config.get_stock_info(strip_market_prefix(code))
    if not cfg:
        return True

    msg = _format_mkt_message(
        name=cfg.get("name", "Unknown"),
        ticker=strip_market_prefix(code),
        price=state.get('price', 0.0),
        vol=state.get('vol', 0.0),
        change=state.get('change', 0.0),
        rate=state.get('rate', 0.0),
        sign_str=state.get('sign_str', ""),
        low=state.get('low', 0.0),
        high=state.get('high', 0.0),
        decimals=2,
    )
    print_viewer("MKT", level, msg)
    return True


def _handle_domestic_order(row) -> bool:
    """Handle domestic order notifications (H0STCNI0)."""
    try:
        code = row['STCK_SHRN_ISCD']
        time_v = row['STCK_CNTG_HOUR']
        time_s = f"{time_v[:2]}:{time_v[2:4]}:{time_v[4:6]}"

        logging.info(f"--- H0STCNI0 FULL DUMP ---\n{mask_dict_for_log(row.to_dict())}")

        cntg_yn = row['CNTG_YN']
        rctf_cls = row['RCTF_CLS']
        rfus_yn = row.get('RFUS_YN', '0')
        order_no = row['ODER_NO']

        cfg = trading_config.get_stock_info(strip_market_prefix(code))

        price = format_number(str(row.get('CNTG_UNPR', '0')).strip())
        qty = format_number(row['CNTG_QTY'])

        extra_info = ""
        if rfus_yn in ['Y', '1']:
            order_val = "REJ"
            remark = str(row.get('RM', '')).strip()
            if remark:
                extra_info = f" ({remark})"
        elif cntg_yn == '2':
            order_val = "EXE"
        else:
            if rctf_cls in ['0', '00']:
                order_val = "ODR"
            elif rctf_cls in ['1', '01']:
                order_val = "COR"
            elif rctf_cls in ['2', '02']:
                order_val = "CAN"
            else:
                order_val = "OTH"

        name = cfg.get("name", row.get('CNTG_ISNM40', 'Unknown')).strip()
        fixed_name = get_fixed_width(name, 20)
        side_code = "BUY" if row['SELN_BYOV_CLS'] == '02' else "SEL"

        def _parse_dom_num(raw):
            try:
                return float(str(raw).replace(",", "").strip())
            except (TypeError, ValueError):
                return None

        recorder_enabled, attribution = _record_order_event(
            order_no=str(order_no),
            orig_order_no=str(row.get("OODER_NO", "")),
            order_val=order_val,
            qty_v=_parse_dom_num(row.get("CNTG_QTY")),
            price_v=_parse_dom_num(row.get("CNTG_UNPR")),
            time_v=str(time_v),
            reason=str(row.get("RM", "")).strip() or None,
        )
        origin_prefix = (
            f"[KIS][{attribution.label}]"
            if attribution is not None
            else ("[KIS][MANUAL]" if recorder_enabled else "")
        )

        msg = (
            f"{time_s}|{side_code}|{order_val}|"
            f"{f'{origin_prefix}|' if origin_prefix else ''}"
            f"{fixed_name}|{code:<6}|"
            f"Qty:{qty:>6}|Prc:{price:>9}|No:{mask_order_id(order_no)}{extra_info}"
        )
        logging.info(msg)

        # Use descriptive side text if available
        side_desc = str(row.get('SLL_BUY_DVSN_CD_NAME', row.get('SLL_BUY_DVSN_NAME', ''))).strip()
        if side_desc and side_desc not in ['', '?', 'nan', 'None']:
            side = side_desc
        else:
            side = "Buy" if row['SELN_BYOV_CLS'] == '02' else "Sell"

        # Notify via alert area
        tag = order_val
        add_alert(
            f"{origin_prefix}[{tag}] {side} {code} {qty} @ {price}",
            level="INFO" if tag != "REJ" else "ERROR",
        )

        # Send to Telegram
        emoji = {"ODR": "📝", "EXE": "✅", "CAN": "❌", "COR": "✏️", "REJ": "🚫"}.get(tag, "📌")
        tg_header = f"{origin_prefix} {tag}" if origin_prefix else tag
        _send_notification(
            OperatorNotification(
                emoji=emoji,
                title=tg_header,
                header_suffix=f"{side} {name}",
                body_lines=(f"Qty: {qty} @ {price}",),
            )
        )

        # Immediate UI update: remove from list if canceled or executed
        if tag in ["CAN", "EXE"]:
            remove_order_state(order_no)

        _schedule_open_order_sync()
        return True
    except Exception as e:
        print_viewer("SYS", "ERROR", f"Error parsing H0STCNI0: {e}")
        return True


def _handle_overseas_order(tr_id: str, row) -> bool:
    """Handle overseas order notifications (H0GSCNI0, H0GSCNI9)."""
    try:
        raw_dict = row.to_dict() if hasattr(row, 'to_dict') else dict(row)
        logging.info(f"--- {tr_id} FULL DUMP ---\n{mask_dict_for_log(raw_dict)}")

        code = str(row.get('STCK_SHRN_ISCD', 'Unknown')).strip()
        if code.startswith('000') and len(code) > 8:
            code = code.lstrip('0') or "Unknown"

        cfg = trading_config.get_stock_info(strip_market_prefix(code))
        time_v = str(row.get('STCK_CNTG_HOUR', '000000')).strip()

        if not time_v or time_v in ["0", "000000"]:
            market = str((cfg or {}).get('market', '')).strip().upper()
            if market in US_EXCHANGE_CODES:
                time_s = datetime.now(ZoneInfo("America/New_York")).strftime("%H:%M:%S")
            else:
                time_s = datetime.now().strftime("%H:%M:%S")
        else:
            time_s = f"{time_v[:2]}:{time_v[2:4]}:{time_v[4:6]}" if len(time_v) >= 6 else time_v.zfill(6)

        cntg_yn = str(row.get('CNTG_YN', '1')).strip()
        rctf_cls = str(row.get('RCTF_CLS', '01')).strip()
        rfus_yn = str(row.get('RFUS_YN', 'N')).strip()
        order_no = str(row.get('ODER_NO', '0'))

        def get_val(key, default=0):
            v = row.get(key, default)
            try:
                return float(v)
            except:
                return 0

        price_v = get_val('CNTG_UNPR')
        if price_v >= 10000:
            price_v = price_v / 10000.0
        qty_v = get_val('CNTG_QTY')
        if qty_v > 1000000:
            qty_v = get_val('ODER_QTY')

        price = f"${price_v:,.2f}"
        qty = format(qty_v, ",.0f")

        if rfus_yn in ['Y', '1']:
            order_val = "REJ"
        elif cntg_yn == '2':
            order_val = "EXE"
        else:
            if rctf_cls in ['0', '00']:
                order_val = "ODR"
            elif rctf_cls in ['1', '01']:
                order_val = "COR"
            elif rctf_cls in ['2', '02']:
                order_val = "CAN"
            else:
                order_val = "OTH"

        # For US stocks, ODER_KIND2 represents the order type
        kind_code = str(row.get('ODER_KIND2', '')).strip().upper()
        kind_map = {
            '2': '',  # Normal Limit
            'D': 'LOC',
            'E': 'MOO',
            'F': 'LOO',
            'G': 'MOC',
            '32': 'MOX',
            '34': 'LOC'
        }
        type_val = kind_map.get(kind_code, '')

        is_buy = str(row.get('SELN_BYOV_CLS', row.get('SELN_BYOV_CLS_CD', ''))) == '02'
        base_side = "Buy" if is_buy else "Sell"

        if type_val:
            side = f"{type_val} {base_side}"
        else:
            side_val = str(row.get('SLL_BUY_DVSN_CD_NAME', row.get('SLL_BUY_DVSN_NAME', ''))).strip()
            if side_val and side_val not in ['', '?', 'nan', 'None']:
                side = side_val
            else:
                side = base_side

        name = cfg.get("name", row.get('CNTG_ISNM', 'Unknown')).strip()
        fixed_name = get_fixed_width(name, 20)

        recorder_enabled, attribution = _record_order_event(
            order_no=order_no,
            orig_order_no=str(row.get("OODER_NO", "")),
            order_val=order_val,
            qty_v=qty_v,
            price_v=price_v,
            time_v=time_v,
        )
        origin_prefix = (
            f"[KIS][{attribution.label}]"
            if attribution is not None
            else ("[KIS][MANUAL]" if recorder_enabled else "")
        )

        msg = (
            f"{time_s}|{side}|{order_val}|"
            f"{f'{origin_prefix}|' if origin_prefix else ''}"
            f"{fixed_name}|{code:<8}|"
            f"Qty:{qty:>6}|Prc:{price:>9}|No:{mask_order_id(order_no)}"
        )
        logging.info(msg)

        # Notify via alert area
        tag = order_val
        add_alert(
            f"{origin_prefix}[{tag}] {side} {code} {qty} @ {price}",
            level="INFO" if tag != "REJ" else "ERROR",
        )

        # Send to Telegram
        emoji = {"ODR": "📝", "EXE": "✅", "CAN": "❌", "COR": "✏️", "REJ": "🚫"}.get(tag, "📌")
        tg_header = f"{origin_prefix} {tag}" if origin_prefix else tag
        _send_notification(
            OperatorNotification(
                emoji=emoji,
                title=tg_header,
                header_suffix=f"{side} {code}",
                body_lines=(f"Qty: {qty} @ {price}",),
            )
        )

        # Immediate UI update: remove from list if canceled or executed
        if tag in ["CAN", "EXE"]:
            remove_order_state(order_no)

        _schedule_open_order_sync()
        return True
    except Exception as e:
        print_viewer("SYS", "ERROR", f"Error parsing overseas notification: {e}")
        return True


def on_result(ws, tr_id, df: pd.DataFrame, dm: dict):
    """Main WebSocket result handler - routes to specific handlers by tr_id."""
    # Handle PINGPONG for testing (displays even when market is closed)
    if tr_id == "PINGPONG":
        print_viewer("SYS", "INFO", "[KIS] PINGPONG received")
        return

    if df.empty:
        print_viewer("SYS", "ERROR", f"System Message received for TR: {tr_id}")
        return

    tr_id = tr_id.strip()
    for i in range(len(df)):
        row = df.iloc[i]

        if tr_id in ["H0UNASP0", "H0UNCNT0"]:
            _handle_domestic_market(tr_id, row)

        elif tr_id in ["HDFSASP0", "HDFSCNT0"]:
            _handle_overseas_market(tr_id, row)

        elif tr_id in ["H0STCNI0", "H0STCNI9"]:  # Real + Demo trading
            if _is_duplicate_order_event(tr_id, row):
                logging.info(
                    "Skipping duplicate KIS order event: %s",
                    mask_order_id(row.get("ODER_NO")),
                )
                continue
            _handle_domestic_order(row)

        elif tr_id in ["H0GSCNI0", "H0GSCNI9"]:
            if _is_duplicate_order_event(tr_id, row):
                logging.info(
                    "Skipping duplicate KIS order event: %s",
                    mask_order_id(row.get("ODER_NO")),
                )
                continue
            _handle_overseas_order(tr_id, row)

        else:
            if i == 0:
                print_viewer("SYS", "DEBUG", f"Unhandled TR_ID: {tr_id}")
