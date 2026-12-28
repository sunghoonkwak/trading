"""Google Sheets source adapter and cache for external portfolio holdings."""

import logging
import math
import re
import threading
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Tuple

import gspread
from google.oauth2.service_account import Credentials

from domain.portfolio.gsheet_sync import SheetRowRecord
from domain.portfolio.scope import empty_portfolio_source

_ALLOWED_UPDATE_RANGE_RE = re.compile(
    r"^(?:C(?P<c_row>[1-9]\d*)(?::D(?P<cd_row>[1-9]\d*))?|D(?P<d_row>[1-9]\d*))$"
)

_service_account_file: Optional[str] = None
_portfolio_cache_lock = threading.Lock()
_portfolio_cache: Optional[Dict[str, Any]] = None
_portfolio_cache_error: Optional[str] = None
_portfolio_cache_updated_at: Optional[datetime] = None
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]
SPREADSHEET_NAME = "financial portfolio"


def configure_service_account_file(path: Optional[str]) -> None:
    """Inject the private Google service-account file path."""
    global _service_account_file
    _service_account_file = path


def _normalize_account_name(raw_name: str) -> str:
    """Create a normalized account name for source records."""
    return raw_name.strip()


def connect_google_spreadsheet():
    """Connect to the configured Google Sheets workbook."""
    if _service_account_file is None:
        raise RuntimeError("Google service-account file is not configured")
    credentials = Credentials.from_service_account_file(
        _service_account_file,
        scopes=SCOPES,
    )
    client = gspread.authorize(credentials)
    return client.open(SPREADSHEET_NAME)


def connect_google_sheet(sheet_name: str):
    """Connect to a configured Google Sheets worksheet."""
    try:
        spreadsheet = connect_google_spreadsheet()
        return spreadsheet.worksheet(sheet_name)
    except Exception as error:
        print(f"Failed to connect to Google Sheets ({sheet_name}): {error}")
        return None


def _parse_sheet_number(raw_value: Any) -> float:
    """Parse an unformatted or display-formatted Google Sheets numeric cell."""
    if isinstance(raw_value, bool):
        raise ValueError("Boolean cell is not numeric")
    if isinstance(raw_value, (int, float)):
        number = float(raw_value)
        if not math.isfinite(number):
            raise ValueError("Non-finite numeric cell")
        return number

    cleaned = (
        str(raw_value)
        .strip()
        .replace(",", "")
        .replace("$", "")
        .replace("₩", "")
        .replace("\\", "")
    )
    if not cleaned:
        return 0.0
    number = float(cleaned)
    if not math.isfinite(number):
        raise ValueError("Non-finite numeric cell")
    return number


def _get_unformatted_rows(worksheet: Any) -> list[list[Any]]:
    """Read raw numeric values when supported, falling back to plain get_all_values."""
    try:
        return worksheet.get_all_values(value_render_option="UNFORMATTED_VALUE")
    except TypeError:
        return worksheet.get_all_values()


def read_worksheet_rows(worksheet: Any, sheet_name: str) -> list[SheetRowRecord]:
    """Read worksheet rows with 1-indexed row numbers for targeted sync updates."""
    records: list[SheetRowRecord] = []
    for row_number, row in enumerate(_get_unformatted_rows(worksheet)[2:], start=3):
        if len(row) < 6:
            continue

        ticker = str(row[0]).strip()
        stock_name = str(row[1]).strip()
        raw_account_name = str(row[5]).strip()
        if not ticker or not raw_account_name:
            continue

        try:
            quantity = _parse_sheet_number(row[2])
            average_price = _parse_sheet_number(row[3])
        except ValueError:
            continue

        account_name = _normalize_account_name(raw_account_name)
        is_cash = "예수금" in ticker or "예수금" in stock_name
        records.append(
            SheetRowRecord(
                sheet_name=sheet_name,
                row_number=row_number,
                ticker=ticker,
                name=stock_name or ticker,
                qty=quantity,
                avg_price=average_price,
                account_name=account_name,
                is_cash=is_cash,
            )
        )
    return records


def fetch_sync_rows(
    sheet_names: tuple[str, ...] = ("USD", "KRW"),
) -> Tuple[list[SheetRowRecord], Optional[str]]:
    """Fetch row metadata across worksheets for Toss-to-GSheet sync."""
    try:
        spreadsheet = connect_google_spreadsheet()
    except Exception as error:
        return [], f"Failed to connect to Google Sheets: {error}"

    rows: list[SheetRowRecord] = []
    for sheet_name in sheet_names:
        try:
            worksheet = spreadsheet.worksheet(sheet_name)
            rows.extend(read_worksheet_rows(worksheet, sheet_name))
        except Exception as error:
            return [], f"Failed to read {sheet_name} sheet: {error}"
    return rows, None


def _validate_cell_update_entry(entry: dict[str, Any]) -> None:
    """Enforce that writes only target numeric values in columns C and/or D."""
    cell_range = str(entry.get("range", "")).strip()
    match = _ALLOWED_UPDATE_RANGE_RE.fullmatch(cell_range)
    if not match:
        raise ValueError(f"Disallowed GSheet update range: {cell_range!r}")

    c_row = match.group("c_row")
    cd_row = match.group("cd_row")
    if c_row and cd_row and c_row != cd_row:
        raise ValueError(f"Cross-row GSheet update range is not allowed: {cell_range!r}")

    expected_cols = 2 if (c_row and cd_row) else 1
    values = entry.get("values")
    if (
        not isinstance(values, list)
        or len(values) != 1
        or not isinstance(values[0], list)
        or len(values[0]) != expected_cols
    ):
        raise ValueError(f"Invalid GSheet update payload for range {cell_range!r}")

    for item in values[0]:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            raise ValueError(f"Non-numeric GSheet update value for range {cell_range!r}")


def apply_cell_updates(updates_by_sheet: dict[str, list[dict[str, Any]]]) -> int:
    """Apply validated C/D numeric cell updates via worksheet batch_update."""
    validated: dict[str, list[dict[str, Any]]] = {}
    for sheet_name, entries in updates_by_sheet.items():
        if not entries:
            continue
        for entry in entries:
            _validate_cell_update_entry(entry)
        validated[sheet_name] = list(entries)

    if not validated:
        return 0

    spreadsheet = connect_google_spreadsheet()
    updated_count = 0
    for sheet_name, entries in validated.items():
        worksheet = spreadsheet.worksheet(sheet_name)
        worksheet.batch_update(entries, value_input_option="RAW")
        updated_count += len(entries)
    return updated_count


def parse_worksheet_data(worksheet: Any, currency: str) -> dict[str, Any]:
    """Parse a worksheet into the established normalized portfolio source."""
    holdings = []
    accounts: dict[str, dict[str, str]] = {}
    asset_info: dict[str, dict[str, str]] = {}
    cash_holdings = []

    for row in worksheet.get_all_values()[2:]:
        if len(row) < 6:
            continue

        ticker = row[0].strip()
        stock_name = row[1].strip()
        qty_text = row[2].strip().replace(",", "")
        average_price_text = (
            row[3]
            .strip()
            .replace(",", "")
            .replace("$", "")
            .replace("₩", "")
            .replace("\\", "")
        )
        raw_account_name = row[5].strip()
        if not ticker or not raw_account_name:
            continue

        try:
            quantity = float(qty_text) if qty_text else 0.0
            average_price = float(average_price_text) if average_price_text else 0.0
        except ValueError:
            continue

        account_name = _normalize_account_name(raw_account_name)
        accounts.setdefault(account_name, {"name": account_name})
        if "예수금" in ticker or "예수금" in stock_name:
            cash_holdings.append(
                {
                    "account_name": account_name,
                    "account_key": account_name,
                    "amount": quantity,
                    "currency": currency,
                }
            )
            continue
        if quantity <= 0:
            continue

        asset_info.setdefault(
            ticker,
            {
                "name": stock_name or ticker,
                "market": "US" if currency == "USD" else "KR",
                "asset_type": "Stock",
                "currency": currency,
            },
        )
        holdings.append(
            {
                "account_key": account_name,
                "ticker": ticker,
                "name": stock_name or ticker,
                "qty": quantity,
                "avg_price": average_price,
            }
        )

    return {
        "holdings": holdings,
        "accounts": accounts,
        "asset_info": asset_info,
        "cash_holdings": cash_holdings,
    }


_empty_source = empty_portfolio_source


def fetch_portfolio() -> Tuple[Dict[str, Any], Optional[str]]:
    """Fetch passive portfolio holdings from Google Sheets."""
    source = _empty_source()
    errors = []
    for currency in ["USD", "KRW"]:
        sheet = connect_google_sheet(currency)
        if sheet:
            parsed = parse_worksheet_data(sheet, currency)
            source["accounts"].update(parsed["accounts"])
            source["holdings"].extend(parsed["holdings"])
            source["asset_info"].update(parsed["asset_info"])
            source["cash_holdings"].extend(parsed["cash_holdings"])
        else:
            errors.append(f"Failed to connect {currency} sheet")

    return source, " | ".join(errors) if errors else None


def invalidate_portfolio_cache() -> None:
    """Clear the in-memory Google Sheets portfolio cache."""
    global _portfolio_cache, _portfolio_cache_error, _portfolio_cache_updated_at

    with _portfolio_cache_lock:
        _portfolio_cache = None
        _portfolio_cache_error = None
        _portfolio_cache_updated_at = None


def refresh_portfolio_cache(
    fetcher: Callable[[], Tuple[Dict[str, Any], Optional[str]]] = fetch_portfolio,
) -> Dict[str, Any]:
    """Refresh the Google Sheets cache and retain the last safe source on failure."""
    global _portfolio_cache, _portfolio_cache_error, _portfolio_cache_updated_at

    try:
        source, error = fetcher()
    except Exception as refresh_error:
        logging.warning("[Portfolio] GSheet cache refresh failed: %s", refresh_error)
        with _portfolio_cache_lock:
            _portfolio_cache_error = str(refresh_error)
            if _portfolio_cache is None:
                _portfolio_cache = _empty_source()
            cached = deepcopy(_portfolio_cache)
            cached_at = _portfolio_cache_updated_at
        return {
            "success": False,
            "holdings_count": len(cached.get("holdings", [])),
            "cash_count": len(cached.get("cash_holdings", [])),
            "accounts_count": len(cached.get("accounts", {})),
            "error": str(refresh_error),
            "last_updated": cached_at.isoformat() if cached_at else None,
        }

    updated_at = datetime.now(timezone.utc)
    with _portfolio_cache_lock:
        _portfolio_cache = deepcopy(source)
        _portfolio_cache_error = error
        _portfolio_cache_updated_at = updated_at

    return {
        "success": error is None,
        "holdings_count": len(source.get("holdings", [])),
        "cash_count": len(source.get("cash_holdings", [])),
        "accounts_count": len(source.get("accounts", {})),
        "error": error,
        "last_updated": updated_at.isoformat(),
    }


def get_cached_portfolio(
    fetcher: Callable[[], Tuple[Dict[str, Any], Optional[str]]] = fetch_portfolio,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Return cached Google Sheets data, loading it once when needed."""
    with _portfolio_cache_lock:
        cached = deepcopy(_portfolio_cache) if _portfolio_cache is not None else None
        error = _portfolio_cache_error

    if cached is None:
        refresh_portfolio_cache(fetcher)
        with _portfolio_cache_lock:
            cached = (
                deepcopy(_portfolio_cache)
                if _portfolio_cache is not None
                else _empty_source()
            )
            error = _portfolio_cache_error

    return cached, error
