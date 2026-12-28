# -*- coding: utf-8 -*-
"""Shared Telegram authorization and interactive confirmation guards."""

import logging
import time
from typing import Optional

from telegram import Update
from telegram.ext import Application, ApplicationHandlerStop, ContextTypes, TypeHandler

PENDING_CONFIRMATION_KEY = "runtime_confirmation_pending"
PENDING_CONFIRMATION_EXPIRES_AT_KEY = "runtime_confirmation_expires_at"
DEFAULT_CONFIRMATION_TIMEOUT_SECONDS = 60.0


def mark_runtime_confirmation_pending(
    context: ContextTypes.DEFAULT_TYPE,
    label: str,
    *,
    timeout_seconds: float = DEFAULT_CONFIRMATION_TIMEOUT_SECONDS,
    now: Optional[float] = None,
):
    """Record an active confirmation dialog so /system_off waits for resolution."""
    user_data = getattr(context, "user_data", None)
    if user_data is not None:
        current = time.monotonic() if now is None else now
        user_data[PENDING_CONFIRMATION_KEY] = label
        user_data[PENDING_CONFIRMATION_EXPIRES_AT_KEY] = current + float(
            timeout_seconds
        )


def clear_runtime_confirmation_pending(context: ContextTypes.DEFAULT_TYPE):
    """Clear any active confirmation dialog marker from user_data."""
    user_data = getattr(context, "user_data", None)
    if user_data is not None:
        user_data.pop(PENDING_CONFIRMATION_KEY, None)
        user_data.pop(PENDING_CONFIRMATION_EXPIRES_AT_KEY, None)


def is_runtime_confirmation_pending(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    now: Optional[float] = None,
) -> bool:
    """Return True when an unexpired confirmation dialog is active."""
    user_data = getattr(context, "user_data", None)
    if not user_data or not user_data.get(PENDING_CONFIRMATION_KEY):
        return False

    expires_at = user_data.get(PENDING_CONFIRMATION_EXPIRES_AT_KEY)
    if expires_at is not None:
        current = time.monotonic() if now is None else now
        if current >= expires_at:
            clear_runtime_confirmation_pending(context)
            return False
    return True


def get_pending_confirmation_warning() -> str:
    """Return the warning footer appended to interactive confirmation prompts."""
    return (
        "\n\n⚠️ 확인 버튼이 활성화된 동안에는 /system_off 를 먼저 실행할 수 없습니다. "
        "실행 또는 취소를 먼저 선택하세요."
    )


async def block_unauthorized_chat(
    allowed_chat_id: Optional[str],
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Fail-closed guard rejecting updates outside the configured Telegram chat."""
    expected = str(allowed_chat_id).strip() if allowed_chat_id is not None else ""
    chat = getattr(update, "effective_chat", None)
    actual_id = getattr(chat, "id", None)
    if not expected or actual_id is None or str(actual_id).strip() != expected:
        logging.warning("[TG] Rejected update from unauthorized chat")
        raise ApplicationHandlerStop


def register_chat_authorization_handler(
    app: Application, allowed_chat_id: Optional[str]
):
    """Register a fail-closed chat_id guard ahead of all Telegram handlers."""

    async def _guard(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await block_unauthorized_chat(allowed_chat_id, update, context)

    app.add_handler(TypeHandler(Update, _guard), group=-2)
