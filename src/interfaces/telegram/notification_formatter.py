# -*- coding: utf-8 -*-
"""Telegram HTML formatter for channel-neutral infrastructure notifications."""

from __future__ import annotations

import html

from application.ports.contracts import OperatorNotification


def format_operator_notification(message: OperatorNotification | str) -> str:
    """Render an ``OperatorNotification`` into Telegram-safe HTML."""
    if isinstance(message, str):
        return message
    prefix = f"{message.emoji} " if message.emoji else ""
    safe_title = html.escape(str(message.title))
    suffix = (
        f" {html.escape(str(message.header_suffix))}"
        if message.header_suffix
        else ""
    )
    header = f"{prefix}<b>{safe_title}</b>{suffix}"
    if not message.body_lines:
        return header
    body = "\n".join(html.escape(str(line)) for line in message.body_lines)
    return f"{header}\n{body}"
