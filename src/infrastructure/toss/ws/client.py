"""Toss Invest WebSocket client (`wss://openapi-ws.tossinvest.com/ws/v1`).

Implements Toss AsyncAPI 1.2.3 connection lifecycle rules:
- Bearer token authentication during the TLS handshake (reusing the REST token)
- Declarative full-replace JSON array subscriptions (up to 100 topics/connection)
- Periodic plain-text ``PING`` keepalive frames (60s interval, 180s server idle timeout)
- Proactive token refresh before expiry and reactive refresh on ``auth-revoked`` / HTTP 401
- Clean socket close before reconnecting with exponential backoff + jitter
- Post-reconnect callback hook for REST open-order resynchronization
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Optional

import websockets

from application.ports.contracts import OperatorNotification
from infrastructure.event_bus import print_viewer
from infrastructure.toss.account_cache import get_default_account_seq
from infrastructure.toss.auth import (
    load_access_token,
    load_latest_token,
    refresh_access_token,
    token_expires_at,
)

DEFAULT_WS_URL = "wss://openapi-ws.tossinvest.com/ws/v1"
PING_INTERVAL_SECONDS = 60.0
PONG_TIMEOUT_SECONDS = 30.0
PROACTIVE_TOKEN_REFRESH_MARGIN_SECONDS = 300.0
MAX_SUBSCRIPTIONS_PER_CONNECTION = 100
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 60.0
GRACEFUL_RECONNECT_DELAY_SECONDS = 1.0
RATE_LIMIT_RETRY_DELAY_SECONDS = 1.1
MAX_RATE_LIMIT_RETRIES = 3
RECONNECTION_ALERT_THRESHOLD = 3

SubscriptionSpec = tuple[str, list[str]]
_RNG = secrets.SystemRandom()


def _mask_topic(topic: str) -> str:
    """Mask sensitive accountSeq segments in personal channel topics/targets."""
    if topic.startswith("personal:") and ":" in topic:
        prefix, _sep, _code = topic.rpartition(":")
        if prefix:
            return f"{prefix}:***"
    return topic


def build_declaration_payload(
    subscriptions: Sequence[tuple[str, Sequence[str]]],
    *,
    request_id: str | None = None,
) -> list[dict[str, Any]]:
    """Build a Toss full-replace subscription declaration array.

    Raises ``ValueError`` if total channel-code pairs exceed 100.
    """
    payload: list[dict[str, Any]] = []
    if request_id:
        payload.append({"id": request_id})

    grouped: dict[str, list[str]] = {}
    for channel_type, codes in subscriptions:
        clean_type = str(channel_type).strip()
        if not clean_type:
            continue
        bucket = grouped.setdefault(clean_type, [])
        for raw_code in codes:
            clean_code = str(raw_code).strip()
            if clean_code and clean_code not in bucket:
                bucket.append(clean_code)

    total_topics = sum(len(codes) for codes in grouped.values())
    if total_topics > MAX_SUBSCRIPTIONS_PER_CONNECTION:
        raise ValueError(
            f"Toss WebSocket supports at most {MAX_SUBSCRIPTIONS_PER_CONNECTION} "
            f"subscriptions per connection (requested {total_topics})."
        )

    for channel_type, codes in grouped.items():
        if codes:
            payload.append({"type": channel_type, "codes": codes})

    return payload


def filter_rejected_subscriptions(
    subscriptions: Sequence[tuple[str, Sequence[str]]],
    rejected: Sequence[Mapping[str, Any]],
) -> tuple[list[SubscriptionSpec], set[tuple[str, str]]]:
    """Remove rejected targets from the subscription list to prevent retry loops."""
    rejected_pairs: set[tuple[str, str]] = set()
    for item in rejected:
        target = str(item.get("target", "")).strip()
        if ":" not in target:
            continue
        channel_type, code = target.rsplit(":", 1)
        if channel_type and code:
            rejected_pairs.add((channel_type, code))

    filtered: list[SubscriptionSpec] = []
    for channel_type, codes in subscriptions:
        clean_type = str(channel_type).strip()
        remaining = [
            str(code).strip()
            for code in codes
            if str(code).strip() and (clean_type, str(code).strip()) not in rejected_pairs
        ]
        if remaining:
            filtered.append((clean_type, remaining))

    return filtered, rejected_pairs


def _default_token_expiry_provider() -> datetime | None:
    try:
        payload = load_latest_token()
    except Exception:
        return None
    if not isinstance(payload, Mapping):
        return None
    return token_expires_at(payload)


def _default_personal_order_subscriptions(access_token: str) -> list[SubscriptionSpec]:
    account_seq = get_default_account_seq(access_token)
    return [("personal:order", [str(account_seq)])]


def _extract_http_status_code(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    if response is not None:
        status_code = getattr(response, "status_code", None)
        if isinstance(status_code, int):
            return status_code
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code
    return None


def _compute_backoff_delay(
    failure_count: int,
    *,
    base_seconds: float = BACKOFF_BASE_SECONDS,
    max_seconds: float = BACKOFF_MAX_SECONDS,
) -> float:
    exponent = max(0, failure_count - 1)
    delay = min(max_seconds, base_seconds * (2**exponent))
    jitter = _RNG.uniform(0.0, min(0.5, delay * 0.25))
    return delay + jitter


class TossWebSocketClient:
    """Background asyncio client managing a single Toss WebSocket connection."""

    def __init__(
        self,
        *,
        on_message: Callable[[dict[str, Any]], None],
        token_provider: Callable[[], str] = load_access_token,
        token_refresher: Callable[[str | None], str] = refresh_access_token,
        token_expiry_provider: Callable[[], datetime | None] | None = (
            _default_token_expiry_provider
        ),
        subscription_provider: Callable[[str], Sequence[tuple[str, Sequence[str]]]] = (
            _default_personal_order_subscriptions
        ),
        on_reconnected: Callable[[], None] | None = None,
        on_subscribed: Callable[[str, list[str]], None] | None = None,
        on_state_change: Callable[[str, str | None], None] | None = None,
        on_alert: Callable[[str, str], None] | None = None,
        on_notification: Callable[[str], None] | None = None,
        emit_viewer: Callable[..., Any] = print_viewer,
        ws_url: str = DEFAULT_WS_URL,
        ping_interval: float = PING_INTERVAL_SECONDS,
        pong_timeout: float = PONG_TIMEOUT_SECONDS,
        proactive_refresh_margin: float = PROACTIVE_TOKEN_REFRESH_MARGIN_SECONDS,
        backoff_base: float = BACKOFF_BASE_SECONDS,
        backoff_max: float = BACKOFF_MAX_SECONDS,
        connect_fn: Callable[..., Any] | None = None,
    ) -> None:
        if not ws_url.startswith("wss://"):
            raise ValueError("Toss WebSocket URL must use TLS (wss://).")
        self._ws_url = ws_url
        self._on_message = on_message
        self._token_provider = token_provider
        self._token_refresher = token_refresher
        self._token_expiry_provider = token_expiry_provider
        self._subscription_provider = subscription_provider
        self._on_reconnected = on_reconnected
        self._on_subscribed = on_subscribed
        self._on_state_change = on_state_change
        self._on_alert = on_alert
        self._on_notification = on_notification
        self._emit_viewer = emit_viewer
        self._ping_interval = ping_interval
        self._pong_timeout = pong_timeout
        self._proactive_refresh_margin = proactive_refresh_margin
        self._backoff_base = backoff_base
        self._backoff_max = backoff_max
        self._connect_fn = connect_fn or websockets.connect

        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._active_ws: Any = None
        self._stop_requested = threading.Event()
        self._async_stop: Optional[asyncio.Event] = None
        self._request_seq = 0

    def start(self) -> bool:
        """Start the Toss WebSocket daemon thread if not already running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                logging.info("[TossWS] WebSocket client already running")
                return True

            self._stop_requested.clear()
            self._thread = threading.Thread(
                target=self._run_thread,
                daemon=True,
                name="TossWSThread",
            )
            self._thread.start()

        self._publish_state("connecting")
        self._publish_alert("[TOSS] WebSocket connecting...", "INFO")
        logging.info("[TossWS] WebSocket thread started")
        return True

    def is_alive(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 5.0) -> None:
        """Close the active WebSocket cleanly and stop the background thread."""
        self._stop_requested.set()
        with self._lock:
            loop = self._loop
            active_ws = self._active_ws
            async_stop = self._async_stop
            thread = self._thread

        if loop is not None and not loop.is_closed():
            if async_stop is not None:
                loop.call_soon_threadsafe(async_stop.set)
            if active_ws is not None:
                try:
                    asyncio.run_coroutine_threadsafe(active_ws.close(), loop)
                except Exception:
                    pass

        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            if thread.is_alive():
                logging.warning("[TossWS] WebSocket thread did not stop within %.1fs", timeout)
                self._publish_alert(
                    "[TOSS] WebSocket stop requested; thread still running",
                    "WARNING",
                )
                return

        with self._lock:
            self._thread = None
            self._loop = None
            self._active_ws = None
            self._async_stop = None

        self._publish_state("disconnected")
        self._publish_alert("[TOSS] WebSocket stopped", "INFO")

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        async_stop = asyncio.Event()
        with self._lock:
            self._loop = loop
            self._async_stop = async_stop
        if self._stop_requested.is_set():
            async_stop.set()
        try:
            loop.run_until_complete(self._run_forever(async_stop))
        except Exception as exc:
            logging.error("[TossWS] Unexpected event loop exit: %s", exc)
            self._publish_state("error", str(exc))
        finally:
            try:
                loop.close()
            except Exception:
                pass
            with self._lock:
                self._loop = None
                self._active_ws = None
                self._async_stop = None

    def _next_request_id(self) -> str:
        self._request_seq += 1
        return f"toss-ws-{self._request_seq}"

    def _publish_state(self, status: str, error: str | None = None) -> None:
        if self._on_state_change is None:
            return
        try:
            self._on_state_change(status, error)
        except Exception as exc:
            logging.warning("[TossWS] State publication failed: %s", exc)

    def _publish_alert(self, message: str, level: str = "INFO") -> None:
        if self._on_alert is None:
            return
        try:
            self._on_alert(message, level)
        except Exception as exc:
            logging.warning("[TossWS] Alert publication failed: %s", exc)

    def _publish_notification(self, message: str) -> None:
        if self._on_notification is None:
            return
        try:
            self._on_notification(message)
        except Exception as exc:
            logging.warning("[TossWS] Notification delivery failed: %s", exc)

    def _trigger_reconnected_callback(self) -> None:
        if self._on_reconnected is None:
            return
        try:
            self._on_reconnected()
        except Exception as exc:
            logging.error("[TossWS] Post-reconnect callback failed: %s", exc)

    def _trigger_subscribed_callback(
        self,
        access_token: str,
        subscribed_topics: list[str],
    ) -> None:
        if self._on_subscribed is None:
            return
        try:
            self._on_subscribed(access_token, subscribed_topics)
        except Exception as exc:
            logging.error("[TossWS] Post-subscribe callback failed: %s", exc)

    def _token_nearing_expiry(self) -> bool:
        if self._token_expiry_provider is None:
            return False
        try:
            expires_at = self._token_expiry_provider()
        except Exception:
            return False
        if expires_at is None:
            return False
        now = datetime.now(expires_at.tzinfo).astimezone(expires_at.tzinfo)
        return expires_at <= now + timedelta(seconds=self._proactive_refresh_margin)

    def _resolve_token(self, *, force_refresh: bool, last_token: str | None) -> str:
        if force_refresh:
            return self._token_refresher(last_token)
        return self._token_provider()

    def _resolve_subscriptions(
        self,
        access_token: str,
        excluded: set[tuple[str, str]],
    ) -> list[SubscriptionSpec]:
        raw = self._subscription_provider(access_token)
        resolved: list[SubscriptionSpec] = []
        for channel_type, codes in raw:
            clean_type = str(channel_type).strip()
            allowed = [
                str(code).strip()
                for code in codes
                if str(code).strip() and (clean_type, str(code).strip()) not in excluded
            ]
            if allowed:
                resolved.append((clean_type, allowed))
        return resolved

    async def _run_forever(self, async_stop: asyncio.Event) -> None:
        failure_count = 0
        has_connected_once = False
        needs_token_refresh = False
        last_token: str | None = None
        rejected_targets: set[tuple[str, str]] = set()

        while not self._stop_requested.is_set() and not async_stop.is_set():
            graceful_reconnect = False
            try:
                token = await asyncio.to_thread(
                    self._resolve_token,
                    force_refresh=needs_token_refresh,
                    last_token=last_token,
                )
                last_token = token
                needs_token_refresh = False

                subscriptions = await asyncio.to_thread(
                    self._resolve_subscriptions,
                    token,
                    rejected_targets,
                )
                if not subscriptions:
                    raise RuntimeError("No valid Toss WebSocket subscriptions available")

                self._publish_state("reconnecting" if has_connected_once else "connecting")
                logging.info("[TossWS] Connecting to %s", self._ws_url)

                headers = {"Authorization": f"Bearer {token}"}
                async with self._connect_fn(
                    self._ws_url,
                    additional_headers=headers,
                    ping_interval=None,
                    close_timeout=5,
                ) as ws:
                    with self._lock:
                        self._active_ws = ws

                    try:
                        was_reconnect = has_connected_once
                        if failure_count >= RECONNECTION_ALERT_THRESHOLD:
                            self._publish_notification(
                                OperatorNotification(
                                    emoji="✅",
                                    title="[TOSS] WebSocket Reconnected",
                                    body_lines=(
                                        f"Successfully reconnected after {failure_count} failed attempt(s).",
                                    ),
                                )
                            )
                        failure_count = 0
                        has_connected_once = True
                        self._publish_state("connected")
                        self._publish_alert("[TOSS] WebSocket Connected!", "SUCCESS")
                        logging.info("[TossWS] Connected")

                        outcome = await self._run_session(
                            ws=ws,
                            access_token=token,
                            subscriptions=subscriptions,
                            rejected_targets=rejected_targets,
                            was_reconnect=was_reconnect,
                            async_stop=async_stop,
                        )
                    finally:
                        with self._lock:
                            self._active_ws = None

                if outcome == "stopped":
                    break
                if outcome == "auth-revoked":
                    needs_token_refresh = True
                    graceful_reconnect = True
                elif outcome in {"server-shutdown", "proactive-refresh"}:
                    if outcome == "proactive-refresh":
                        needs_token_refresh = True
                    graceful_reconnect = True
                else:
                    # Unexpected EOF / timeout treated as failure
                    failure_count += 1
                    self._record_reconnect_failure(failure_count, outcome)

            except asyncio.CancelledError:
                break
            except Exception as exc:
                if self._stop_requested.is_set() or async_stop.is_set():
                    break
                status_code = _extract_http_status_code(exc)
                if status_code == 401:
                    logging.warning(
                        "[TossWS] Handshake HTTP 401; will refresh token before reconnecting"
                    )
                    needs_token_refresh = True
                elif status_code == 403:
                    logging.error(
                        "[TossWS] Handshake HTTP 403; verify allowlisted IP in Toss Open API settings"
                    )
                    self._publish_alert(
                        "[TOSS] WebSocket HTTP 403 (IP allowlist check required)",
                        "ERROR",
                    )
                failure_count += 1
                self._record_reconnect_failure(failure_count, exc)

            if self._stop_requested.is_set() or async_stop.is_set():
                break

            delay = (
                GRACEFUL_RECONNECT_DELAY_SECONDS
                if graceful_reconnect
                else _compute_backoff_delay(
                    failure_count,
                    base_seconds=self._backoff_base,
                    max_seconds=self._backoff_max,
                )
            )
            self._publish_state("reconnecting")
            logging.info("[TossWS] Reconnecting in %.2fs...", delay)
            try:
                await asyncio.wait_for(async_stop.wait(), timeout=delay)
                break
            except asyncio.TimeoutError:
                continue

        self._publish_state("disconnected")

    def _record_reconnect_failure(self, failure_count: int, error: object) -> None:
        self._publish_state("reconnecting", str(error))
        logging.warning("[TossWS] Connection lost (#%s): %s", failure_count, error)
        self._publish_alert(f"[TOSS] Connection error (#{failure_count}): {error}", "WARNING")
        if failure_count >= RECONNECTION_ALERT_THRESHOLD:
            self._publish_notification(
                OperatorNotification(
                    emoji="❌",
                    title="[TOSS] WebSocket Reconnection Failed",
                    body_lines=(
                        f"Attempt {failure_count} failed.",
                        f"Error: {error}",
                    ),
                )
            )

    async def _send_declaration(
        self,
        ws: Any,
        subscriptions: Sequence[tuple[str, Sequence[str]]],
    ) -> str:
        request_id = self._next_request_id()
        payload = build_declaration_payload(subscriptions, request_id=request_id)
        await ws.send(json.dumps(payload, ensure_ascii=False))
        logging.info(
            "[TossWS] Sent subscription declaration id=%s channels=%s",
            request_id,
            [(ch, len(codes)) for ch, codes in subscriptions],
        )
        return request_id

    async def _run_session(
        self,
        *,
        ws: Any,
        access_token: str,
        subscriptions: list[SubscriptionSpec],
        rejected_targets: set[tuple[str, str]],
        was_reconnect: bool,
        async_stop: asyncio.Event,
    ) -> str:
        active_subscriptions = list(subscriptions)
        await self._send_declaration(ws, active_subscriptions)

        session_outcome: dict[str, str] = {"reason": "closed"}
        pong_state: dict[str, float | None] = {"pending_since": None}
        rate_limit_retries = 0
        resync_triggered = False

        async def keepalive_loop() -> None:
            while not self._stop_requested.is_set() and not async_stop.is_set():
                try:
                    await asyncio.wait_for(async_stop.wait(), timeout=self._ping_interval)
                    session_outcome["reason"] = "stopped"
                    await ws.close()
                    return
                except asyncio.TimeoutError:
                    pass

                if self._token_nearing_expiry():
                    logging.info(
                        "[TossWS] Access token nearing expiry; closing for proactive refresh"
                    )
                    session_outcome["reason"] = "proactive-refresh"
                    await ws.close()
                    return

                pending_since = pong_state["pending_since"]
                if (
                    pending_since is not None
                    and (time.monotonic() - pending_since) >= self._pong_timeout
                ):
                    logging.warning("[TossWS] Keepalive pong timed out; reconnecting")
                    session_outcome["reason"] = "pong-timeout"
                    await ws.close()
                    return

                try:
                    # Toss AsyncAPI requires plain text "PING" (not JSON-quoted).
                    await ws.send("PING")
                    if pong_state["pending_since"] is None:
                        pong_state["pending_since"] = time.monotonic()
                except Exception as exc:
                    session_outcome["reason"] = f"ping-failed: {exc}"
                    return

        keepalive_task = asyncio.create_task(keepalive_loop())
        try:
            async for raw_message in ws:
                if self._stop_requested.is_set() or async_stop.is_set():
                    session_outcome["reason"] = "stopped"
                    break

                if isinstance(raw_message, bytes):
                    raw_text = raw_message.decode("utf-8", errors="replace")
                else:
                    raw_text = str(raw_message)

                try:
                    frame = json.loads(raw_text)
                except json.JSONDecodeError:
                    logging.warning("[TossWS] Ignoring non-JSON frame")
                    continue

                if not isinstance(frame, dict):
                    logging.warning("[TossWS] Ignoring non-object JSON frame")
                    continue

                frame_type = frame.get("type")
                if frame_type == "pong":
                    pong_state["pending_since"] = None
                    try:
                        self._emit_viewer("SYS", "INFO", "[TOSS] PONG received")
                    except Exception as exc:
                        logging.debug("[TossWS] Failed to emit pong viewer log: %s", exc)
                    continue

                if frame_type == "subscriptions":
                    subscribed = frame.get("subscribed")
                    rejected = frame.get("rejected")
                    subscribed_list = subscribed if isinstance(subscribed, list) else []
                    rejected_list = rejected if isinstance(rejected, list) else []
                    logging.info(
                        "[TossWS] Subscription ack id=%s subscribed=%s rejected=%s",
                        frame.get("id"),
                        [_mask_topic(str(item)) for item in subscribed_list],
                        len(rejected_list),
                    )
                    if rejected_list:
                        for item in rejected_list:
                            if isinstance(item, Mapping):
                                logging.warning(
                                    "[TossWS] Subscription rejected target=%s code=%s message=%s",
                                    _mask_topic(str(item.get("target", ""))),
                                    item.get("code"),
                                    item.get("message"),
                                )
                        active_subscriptions, newly_rejected = filter_rejected_subscriptions(
                            active_subscriptions,
                            [item for item in rejected_list if isinstance(item, Mapping)],
                        )
                        rejected_targets.update(newly_rejected)
                    self._trigger_subscribed_callback(
                        access_token,
                        [str(item) for item in subscribed_list],
                    )
                    if was_reconnect and not resync_triggered:
                        resync_triggered = True
                        self._trigger_reconnected_callback()
                    continue

                if frame_type == "message":
                    try:
                        self._on_message(frame)
                    except Exception as exc:
                        logging.error("[TossWS] Message callback failed: %s", exc)
                    continue

                if frame_type == "error":
                    error_obj = frame.get("error")
                    error_code = ""
                    error_message = ""
                    if isinstance(error_obj, Mapping):
                        error_code = str(error_obj.get("code", "")).strip()
                        error_message = str(error_obj.get("message", "")).strip()

                    logging.warning(
                        "[TossWS] Error frame code=%s message=%s id=%s",
                        error_code or "unknown",
                        error_message,
                        frame.get("id"),
                    )
                    if error_code == "auth-revoked":
                        session_outcome["reason"] = "auth-revoked"
                        await ws.close()
                        break
                    if error_code == "server-shutdown":
                        session_outcome["reason"] = "server-shutdown"
                        await ws.close()
                        break
                    if error_code == "rate-limit-exceeded":
                        if rate_limit_retries < MAX_RATE_LIMIT_RETRIES and active_subscriptions:
                            rate_limit_retries += 1
                            await asyncio.sleep(RATE_LIMIT_RETRY_DELAY_SECONDS)
                            await self._send_declaration(ws, active_subscriptions)
                        else:
                            logging.error("[TossWS] Exceeded rate-limit retry budget")
                    continue

                logging.debug("[TossWS] Ignoring unknown frame type=%s", frame_type)
        finally:
            keepalive_task.cancel()
            try:
                await keepalive_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        if self._stop_requested.is_set() or async_stop.is_set():
            return "stopped"
        return session_outcome["reason"]
