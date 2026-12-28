# -*- coding: utf-8 -*-
"""In-process viewer event bus for web dashboard broadcasts and optional IPC sinks."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Optional


class EventBus:
    """Routes structured viewer events to web broadcasts and optional IPC sinks."""

    def __init__(self) -> None:
        self._web_broadcast_callback: Optional[Callable[..., Any]] = None
        self._ipc_sink: Optional[Callable[[str, str], bool]] = None

    def set_web_broadcast_callback(
        self, callback: Optional[Callable[..., Any]]
    ) -> None:
        """Register the FastAPI WebSocket broadcast callback."""
        self._web_broadcast_callback = callback
        if callback is not None:
            logging.info("[EventBus] Web broadcast callback registered")

    def set_ipc_sink(self, sink: Optional[Callable[[str, str], bool]]) -> None:
        """Register an optional external IPC sink (e.g. Unix domain socket pipe)."""
        self._ipc_sink = sink

    def broadcast_event(
        self,
        msg_type: str,
        message: str,
        time_str: Optional[str] = None,
    ) -> None:
        """Forward an event to the registered web broadcast callback (best-effort)."""
        callback = self._web_broadcast_callback
        if callback is None:
            return
        try:
            callback(msg_type, message, time_str)
        except Exception as exc:
            logging.debug("[EventBus] Web broadcast failed: %s", exc)

    def publish_event(
        self,
        msg_type: str,
        message: str,
        time_str: Optional[str] = None,
    ) -> bool:
        """Broadcast to web clients and forward to any registered IPC sink."""
        self.broadcast_event(msg_type, message, time_str)
        if self._ipc_sink is None:
            return False
        return bool(self._ipc_sink(msg_type, message))

    def print_viewer(
        self,
        msg_type: str,
        level: str,
        log: str,
        time_str: Optional[str] = None,
    ) -> None:
        """Log to file and publish visible (INFO/ERROR) events to viewers."""
        if level == "ERROR":
            logging.error(log)
        else:
            logging.debug(log)

        if level in ("INFO", "ERROR"):
            self.publish_event(msg_type, log, time_str)


_DEFAULT_BUS = EventBus()


def set_web_broadcast_callback(callback: Optional[Callable[..., Any]]) -> None:
    """Register the FastAPI WebSocket broadcast callback on the default bus."""
    _DEFAULT_BUS.set_web_broadcast_callback(callback)


def set_ipc_sink(sink: Optional[Callable[[str, str], bool]]) -> None:
    """Register an optional IPC sink on the default bus."""
    _DEFAULT_BUS.set_ipc_sink(sink)


def broadcast_event(
    msg_type: str,
    message: str,
    time_str: Optional[str] = None,
) -> None:
    """Best-effort web broadcast through the default event bus."""
    _DEFAULT_BUS.broadcast_event(msg_type, message, time_str)


def publish_event(
    msg_type: str,
    message: str,
    time_str: Optional[str] = None,
) -> bool:
    """Broadcast to web clients and enqueue onto any registered IPC sink."""
    return _DEFAULT_BUS.publish_event(msg_type, message, time_str)


def print_viewer(
    msg_type: str,
    level: str,
    log: str,
    time_str: Optional[str] = None,
) -> None:
    """Log to file and emit visible viewer events through the default bus."""
    _DEFAULT_BUS.print_viewer(msg_type, level, log, time_str)
