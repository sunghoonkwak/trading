"""Shared, dependency-free redaction helpers for credentials, accounts, and order IDs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

SENSITIVE_KEYS = frozenset({
    "access_token",
    "account",
    "account_no",
    "account_number",
    "accountno",
    "accountseq",
    "acnt_name",
    "acnt_no",
    "acnt_no2",
    "acnt_prdt_cd",
    "app_key",
    "app_secret",
    "appkey",
    "appsecret",
    "approval_key",
    "authorization",
    "cano",
    "client_secret",
    "cust_id",
    "my_hts_id",
    "oder_no",
    "odno",
    "ooder_no",
    "ord_no",
    "order_id",
    "orderid",
    "orgn_odno",
    "orgorderid",
    "originalorderid",
    "originorderid",
    "personalseckey",
    "refresh_token",
    "secret",
    "secretkey",
    "token",
    "tr_key",
    "x-api-key",
    "x-tossinvest-account",
})

SENSITIVE_KEY_PREFIXES = (
    "ctx_area_",
)

_SENSITIVE_KEYS = SENSITIVE_KEYS
REDACTION_MASK = "***"


def is_sensitive_key(key: object) -> bool:
    """Return True when a field or header name denotes a credential, account, or order ID."""
    lowered = str(key).strip().lower()
    return lowered in SENSITIVE_KEYS or lowered.startswith(SENSITIVE_KEY_PREFIXES)


def redact_value(
    value: Any,
    *,
    mask: str = REDACTION_MASK,
    parse_json_strings: bool = False,
    max_string_length: int | None = None,
) -> Any:
    """Recursively mask values whose mapping key denotes sensitive data."""
    if isinstance(value, Mapping):
        return {
            key: (
                mask
                if is_sensitive_key(key)
                else redact_value(
                    item,
                    mask=mask,
                    parse_json_strings=parse_json_strings,
                    max_string_length=max_string_length,
                )
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            redact_value(
                item,
                mask=mask,
                parse_json_strings=parse_json_strings,
                max_string_length=max_string_length,
            )
            for item in value
        ]
    if isinstance(value, tuple):
        return tuple(
            redact_value(
                item,
                mask=mask,
                parse_json_strings=parse_json_strings,
                max_string_length=max_string_length,
            )
            for item in value
        )
    if parse_json_strings and isinstance(value, str):
        if not value:
            return ""
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return value[:max_string_length] if max_string_length is not None else value
        return redact_value(
            parsed,
            mask=mask,
            parse_json_strings=parse_json_strings,
            max_string_length=max_string_length,
        )
    return value
