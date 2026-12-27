from __future__ import annotations

import gzip
import json
import logging
import re
from typing import Any, Callable, ContextManager, Mapping, cast
from urllib import error, request

from infrastructure.toss.rate_limit import DEFAULT_RATE_LIMIT_MANAGER, TossRateLimitManager

_failure_notifier: Callable[[str], None] | None = None
_token_refresher: Callable[[str | None], str] | None = None
_RETRYABLE_AUTH_ERROR_CODES = frozenset({"expired-token", "token-revoked"})


class TossTimeoutError(RuntimeError):
    """Raised when a Toss HTTP request or response read times out."""


def configure_failure_notifier(notifier: Callable[[str], None] | None) -> None:
    """Inject best-effort notification delivery from the composition root."""
    global _failure_notifier
    _failure_notifier = notifier


def configure_token_refresher(
    refresher: Callable[[str | None], str] | None,
) -> None:
    """Inject 401 token refresh callback from the composition root."""
    global _token_refresher
    _token_refresher = refresher


def request_json(
    api_request,
    *,
    group: str,
    action_name: str,
    timeout: float,
    urlopen: Callable[..., object],
    rate_limiter: TossRateLimitManager = DEFAULT_RATE_LIMIT_MANAGER,
    max_retries: int = 3,
    notify_func: Callable[[str], None] | None = None,
    token_refresher: Callable[[str | None], str] | None = None,
) -> dict[str, object]:
    attempt = 0
    auth_retried = False
    refresher = token_refresher if token_refresher is not None else _token_refresher
    while True:
        rate_limiter.wait(group)
        _log_request(api_request, group, action_name, attempt)
        try:
            response_context = cast(
                ContextManager[Any],
                urlopen(api_request, timeout=timeout),
            )
            with response_context as response:
                raw_body = response.read().decode("utf-8")
                try:
                    payload = json.loads(raw_body) if raw_body else {}
                except json.JSONDecodeError as exc:
                    _raise_invalid_success_response(
                        group=group,
                        action_name=action_name,
                        reason="invalid JSON",
                        notify_func=notify_func,
                        cause=exc,
                    )
                if not isinstance(payload, dict):
                    _raise_invalid_success_response(
                        group=group,
                        action_name=action_name,
                        reason="response must be a JSON object",
                        notify_func=notify_func,
                    )
                headers = getattr(response, "headers", {})
                rate_limiter.update_from_headers(group, headers)
                status = int(getattr(response, "status", 200))
                _log_response(group, action_name, status, headers, payload)
                return payload
        except error.HTTPError as exc:
            headers = getattr(exc, "headers", {})
            details = _decode_http_error_body(exc.read(), headers)
            rate_limiter.update_from_headers(group, headers)
            _log_response(group, action_name, exc.code, headers, details)
            error_code = _extract_error_code(details)
            current_token = _extract_bearer_token(api_request)
            if (
                exc.code == 401
                and not auth_retried
                and group.upper() != "AUTH"
                and refresher is not None
                and current_token is not None
                and error_code in _RETRYABLE_AUTH_ERROR_CODES
            ):
                try:
                    new_token = refresher(current_token)
                except Exception as refresh_exc:
                    message = (
                        f"Toss {action_name} request failed: HTTP 401 "
                        f"({_summarize_error_details(details)}; token refresh failed: {refresh_exc})"
                    )
                    _send_failure_notification(
                        group=group,
                        action_name=action_name,
                        message=message,
                        notify_func=notify_func,
                    )
                    raise RuntimeError(message) from refresh_exc
                if not new_token:
                    message = (
                        f"Toss {action_name} request failed: HTTP 401 "
                        f"({_summarize_error_details(details)}; token refresh returned empty token)"
                    )
                    _send_failure_notification(
                        group=group,
                        action_name=action_name,
                        message=message,
                        notify_func=notify_func,
                    )
                    raise RuntimeError(message) from exc
                api_request.add_header("Authorization", f"Bearer {new_token}")
                auth_retried = True
                logging.warning(
                    "[TossAPI] auth error group=%s action=%s code=%s; refreshed token and retrying once",
                    group,
                    action_name,
                    error_code,
                )
                continue
            if exc.code != 429 or attempt >= max_retries:
                summary = _summarize_error_details(details)
                message = (
                    f"Toss {action_name} request failed: HTTP {exc.code} {summary}"
                )
                _send_failure_notification(
                    group=group,
                    action_name=action_name,
                    message=message,
                    notify_func=notify_func,
                )
                raise RuntimeError(message) from exc

            delay = rate_limiter.retry_delay(headers, attempt)
            logging.info(
                "[TossAPI] rate limited group=%s action=%s retry_after=%.3fs attempt=%s/%s",
                group,
                action_name,
                delay,
                attempt + 1,
                max_retries,
            )
            rate_limiter.sleep(delay)
            attempt += 1
        except TimeoutError as exc:
            logging.info(
                "[TossAPI] timeout group=%s action=%s reason=%s",
                group,
                action_name,
                exc,
            )
            message = f"Toss {action_name} request timed out: {exc}"
            _send_failure_notification(
                group=group,
                action_name=action_name,
                message=message,
                notify_func=notify_func,
            )
            raise TossTimeoutError(message) from exc
        except error.URLError as exc:
            logging.info(
                "[TossAPI] transport_error group=%s action=%s reason=%s",
                group,
                action_name,
                exc.reason,
            )
            message = f"Toss {action_name} request failed: {exc.reason}"
            _send_failure_notification(
                group=group,
                action_name=action_name,
                message=message,
                notify_func=notify_func,
            )
            if isinstance(exc.reason, TimeoutError):
                raise TossTimeoutError(message) from exc
            raise RuntimeError(message) from exc


def get_result(
    *,
    url: str,
    access_token: str,
    group: str,
    action_name: str,
    result_type: type,
    timeout: float,
    urlopen: Callable[..., object],
    account_seq: int | None = None,
) -> object:
    """Issue a Toss GET request and validate the type of its ``result`` field."""
    headers = {"Authorization": f"Bearer {access_token}"}
    if account_seq is not None:
        headers["X-Tossinvest-Account"] = str(account_seq)
    api_request = request.Request(url, headers=headers, method="GET")
    payload = request_json(
        api_request,
        group=group,
        action_name=action_name,
        timeout=timeout,
        urlopen=urlopen,
    )
    result = payload.get("result")
    if not isinstance(result, result_type):
        if result_type is dict:
            raise RuntimeError(f"Toss {action_name} response does not contain result object.")
        if result_type is list:
            raise RuntimeError(f"Toss {action_name} response does not contain result list.")
        raise RuntimeError(f"Toss {action_name} response has unexpected result type.")
    return result


def parse_toss_float(value: object, field_name: str) -> float:
    """Parse a Toss numeric string (with optional commas) or raise RuntimeError."""
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"Toss {field_name} is not numeric: {value!r}") from exc


def request_account_result(
    *,
    method: str,
    url: str,
    account_seq: int,
    access_token: str,
    group: str,
    action_name: str,
    timeout: float,
    urlopen: Callable[..., object],
    body: dict[str, object] | None = None,
    expect_result: bool = True,
) -> dict[str, object]:
    """Issue an account-scoped Toss REST request and optionally return ``result``."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Tossinvest-Account": str(account_seq),
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")

    api_request = request.Request(
        url,
        data=data,
        headers=headers,
        method=method,
    )
    payload = request_json(
        api_request,
        group=group,
        action_name=action_name,
        timeout=timeout,
        urlopen=urlopen,
    )
    if not expect_result:
        return {}
    result = payload.get("result")
    if not isinstance(result, dict):
        raise RuntimeError(f"Toss {action_name} response does not contain result object.")
    return result


def post_json_result(
    *,
    url: str,
    account_seq: int,
    access_token: str,
    body: dict[str, object],
    group: str,
    action_name: str,
    timeout: float,
    urlopen: Callable[..., object],
) -> dict[str, object]:
    """Issue an account-scoped Toss JSON POST request and return ``result``."""
    return request_account_result(
        method="POST",
        url=url,
        account_seq=account_seq,
        access_token=access_token,
        body=body,
        group=group,
        action_name=action_name,
        timeout=timeout,
        urlopen=urlopen,
    )


def _raise_invalid_success_response(
    *,
    group: str,
    action_name: str,
    reason: str,
    notify_func: Callable[[str], None] | None,
    cause: Exception | None = None,
) -> None:
    message = f"Toss {action_name} response failed: {reason}"
    _send_failure_notification(
        group=group,
        action_name=action_name,
        message=message,
        notify_func=notify_func,
    )
    if cause is None:
        raise RuntimeError(message)
    raise RuntimeError(message) from cause


def _decode_http_error_body(raw_body: bytes, headers: Mapping[str, object]) -> str:
    content_encoding = next(
        (
            str(value)
            for key, value in headers.items()
            if str(key).lower() == "content-encoding"
        ),
        "",
    )
    if content_encoding.lower() == "gzip":
        raw_body = gzip.decompress(raw_body)
    return raw_body.decode("utf-8", errors="replace")


def _extract_error_code(details: str) -> str | None:
    try:
        payload = json.loads(details)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    error_obj = payload.get("error")
    if isinstance(error_obj, dict):
        code = error_obj.get("code")
        if isinstance(code, str) and code.strip():
            return code.strip()
    return None


def _extract_bearer_token(api_request) -> str | None:
    for key, value in api_request.header_items():
        if str(key).lower() == "authorization" and isinstance(value, str):
            prefix = "bearer "
            if value.lower().startswith(prefix):
                token = value[len(prefix):].strip()
                return token or None
    return None


def _summarize_error_details(details: str, max_length: int = 300) -> str:
    """Return a compact, Telegram-safe summary of an HTTP error body."""
    try:
        payload = json.loads(details)
    except json.JSONDecodeError:
        text = re.sub(r"<[^>]+>", " ", details)
        text = " ".join(text.split())
        if not text:
            text = "empty body"
        if len(text) > max_length:
            text = f"{text[:max_length].rstrip()}..."
        return f"non-JSON response: {text}"

    return str(_sanitize_payload(payload))


def _send_failure_notification(
    *,
    group: str,
    action_name: str,
    message: str,
    notify_func: Callable[[str], None] | None,
) -> None:
    try:
        sender = notify_func or _failure_notifier
        if sender is None:
            return
        sender(
            "<b>Toss API query failed</b>\n"
            f"Group: {group}\n"
            f"Action: {action_name}\n"
            f"{message}"
        )
    except Exception as exc:
        logging.warning("[TossAPI] failed to send query failure notification: %s", exc)


def _log_request(api_request, group: str, action_name: str, attempt: int) -> None:
    body = getattr(api_request, "data", None)
    logging.info(
        "[TossAPI] request group=%s action=%s attempt=%s method=%s url=%s headers=%s body=%s",
        group,
        action_name,
        attempt + 1,
        getattr(api_request, "method", None) or api_request.get_method(),
        api_request.full_url,
        _sanitize_headers(dict(api_request.header_items())),
        _sanitize_body(body),
    )


def _log_response(
    group: str,
    action_name: str,
    status: int,
    headers: Mapping[str, object],
    payload: object,
) -> None:
    logging.info(
        "[TossAPI] response group=%s action=%s status=%s rate_limit=%s body=%s",
        group,
        action_name,
        status,
        _rate_limit_headers(headers),
        _sanitize_payload(payload),
    )


def _sanitize_headers(headers: Mapping[str, object]) -> dict[str, object]:
    sanitized: dict[str, object] = {}
    for key, value in headers.items():
        lowered = key.lower()
        if lowered == "authorization":
            sanitized[key] = "Bearer ***"
        elif lowered == "x-tossinvest-account":
            sanitized[key] = "***"
        else:
            sanitized[key] = value
    return sanitized


def _rate_limit_headers(headers: Mapping[str, object]) -> dict[str, object]:
    names = (
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "Retry-After",
    )
    return {name: headers.get(name) for name in names if headers.get(name) is not None}


def _sanitize_body(body: object) -> object:
    if body is None:
        return None
    if isinstance(body, bytes):
        body = body.decode("utf-8", errors="replace")
    try:
        return _sanitize_payload(json.loads(str(body)))
    except json.JSONDecodeError:
        return "<form-body>"


def _sanitize_payload(payload: object) -> object:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        return {
            key: _masked_value(key, value)
            for key, value in payload.items()
        }
    if isinstance(payload, list):
        return [_sanitize_payload(item) for item in payload]
    return payload


def _masked_value(key: object, value: object) -> object:
    lowered = str(key).lower()
    if lowered in {
        "access_token",
        "refresh_token",
        "client_secret",
        "accountno",
        "accountseq",
    }:
        return "***"
    return _sanitize_payload(value)
