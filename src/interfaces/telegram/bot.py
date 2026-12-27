# -*- coding: utf-8 -*-
"""
Telegram lifecycle interface adapter.

This module provides Telegram bot functionality for remote access to
trading commands and notifications.
"""
import asyncio
import glob
import logging
import os
import re
import threading
import uuid
from datetime import datetime
from functools import partial
from html import escape
from typing import Callable, Optional, cast

# Telegram imports
import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, Updater

from application.runtime_service import RuntimeController
from interfaces.telegram.portfolio import (
    PortfolioCommandDependencies,
    register_portfolio_handlers,
)
from interfaces.telegram.rebalancing import register_rebalancing_handlers
from interfaces.telegram.strategy import (
    StrategyCommandDependencies,
    register_strategy_handlers,
)

from .memo import MemoStore, register_memo_handler
from .system import (
    get_initial_control_guide,
    register_chat_authorization_handler,
    register_system_handlers,
)
from .utils import set_telegram_bot, wrap_reply, wrap_send

# Module state
_app: Optional[Application] = None
_bot_token: Optional[str] = None
_chat_id: Optional[str] = None
_session_id: str = str(uuid.uuid4())[:8]  # Unique session ID (first 8 chars)
_init_lock = threading.Lock()
_is_initialized = False

_DAILY_REPORT_DATE_RE = re.compile(r"^(?:\d{8}|\d{4}-\d{2}-\d{2})$")
_REPORT_FILENAME_RE = re.compile(r"^report_(\d{8})\.txt$")


def parse_daily_report_date(raw_date: str) -> str:
    """Validate and normalize a /daily_report date argument to YYYYMMDD."""
    cleaned = str(raw_date or "").strip()
    if not _DAILY_REPORT_DATE_RE.fullmatch(cleaned):
        raise ValueError("Use YYYYMMDD or YYYY-MM-DD.")
    compact = cleaned.replace("-", "")
    try:
        datetime.strptime(compact, "%Y%m%d")
    except ValueError as exc:
        raise ValueError("Invalid calendar date.") from exc
    return compact


def _resolve_report_path(history_dir: str, target_date: str) -> str:
    """Resolve report_<YYYYMMDD>.txt strictly inside history_dir."""
    base_dir = os.path.realpath(history_dir)
    candidate = os.path.realpath(os.path.join(base_dir, f"report_{target_date}.txt"))
    if os.path.commonpath([base_dir, candidate]) != base_dir or not candidate.startswith(
        base_dir + os.sep
    ):
        raise ValueError("Report path escapes history directory.")
    return candidate


async def cmd_daily_report(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    history_dir: Optional[str] = None,
):
    """Command handler for /daily_report [YYYYMMDD]"""
    logging.info("[TG] /daily_report from user")
    if not history_dir:
        await wrap_reply(
            update,
            "⚠️ Report history directory is not configured.",
            parse_mode="HTML",
        )
        return

    args = getattr(context, "args", None) or []
    target_date = ""

    if args:
        raw_arg = str(args[0])
        try:
            target_date = parse_daily_report_date(raw_arg)
        except ValueError as exc:
            await wrap_reply(
                update,
                f"⚠️ Invalid date: <code>{escape(raw_arg)}</code>\n{escape(str(exc))}",
                parse_mode="HTML",
            )
            return
    else:
        try:
            base_dir = os.path.realpath(history_dir)
            candidates = []
            for path in glob.glob(os.path.join(base_dir, "report_*.txt")):
                match = _REPORT_FILENAME_RE.fullmatch(os.path.basename(path))
                if not match or not os.path.isfile(path):
                    continue
                try:
                    valid_date = parse_daily_report_date(match.group(1))
                    safe_path = _resolve_report_path(history_dir, valid_date)
                except ValueError:
                    continue
                candidates.append((safe_path, valid_date))
            if candidates:
                _, target_date = max(
                    candidates,
                    key=lambda item: (os.path.getctime(item[0]), item[1]),
                )
        except Exception as e:
            logging.error(f"[TG] Failed to find latest report: {e}")

    if not target_date:
        await wrap_reply(update, "⚠️ No reports found or invalid date.", parse_mode='HTML')
        return

    try:
        report_path = _resolve_report_path(history_dir, target_date)

        if not os.path.isfile(report_path):
            await wrap_reply(update, f"⚠️ Report not found for {target_date}", parse_mode='HTML')
            return

        with open(report_path, 'r', encoding='utf-8') as f:
            content = f.read()

        header = f"📄 <b>Daily Report Archive ({target_date})</b>\n\n"
        await wrap_reply(update, header + content, parse_mode='HTML')

    except Exception as e:
        logging.error("[TG] Error reading daily report for %s: %s", target_date, e)
        await wrap_reply(update, "⚠️ Error reading report.", parse_mode='HTML')


def initialize_telegram(
    *,
    portfolio_dependencies: PortfolioCommandDependencies,
    strategy_dependencies: StrategyCommandDependencies,
    strategy_run_service,
    memo_store: MemoStore,
    runtime_controller: RuntimeController,
    credentials_loader: Callable[[], tuple[Optional[str], Optional[str]]],
    add_alert: Callable[[str, str], None],
    history_dir: Optional[str] = None,
):
    """
    Initialize Telegram bot and start polling in a background thread.
    Uses asyncio event loop explicitly to avoid set_wakeup_fd issues.
    """
    global _bot_token, _chat_id, _is_initialized

    def run_bot(bot_token: str, chat_id: str) -> None:
        """Run bot with explicit loop."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def main():
            global _app

            # Async Error Handler
            async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
                if context.error is None: return
                from telegram.error import BadRequest
                if isinstance(context.error, BadRequest) and "Message is not modified" in str(context.error):
                    return
                add_alert(f"[TG] ERR: {str(context.error)[:100]}", "ERROR")
                logging.error(f"Telegram Exception: {context.error}", exc_info=context.error)

            # Build Application
            _app = (
                Application.builder()
                .token(bot_token)
                .read_timeout(15)
                .write_timeout(15)
                .connect_timeout(15)
                .pool_timeout(15)
                .build()
            )

            # Register Handlers
            set_telegram_bot(_app.bot, chat_id, add_alert)
            register_chat_authorization_handler(_app, chat_id)
            register_system_handlers(_app, runtime_controller)
            register_portfolio_handlers(_app, portfolio_dependencies)
            register_strategy_handlers(_app, strategy_dependencies)
            register_rebalancing_handlers(_app, strategy_run_service)
            register_memo_handler(_app, memo_store)
            _app.add_handler(
                CommandHandler(
                    "daily_report",
                    partial(cmd_daily_report, history_dir=history_dir),
                )
            )
            _app.add_error_handler(error_handler)

            # Init & Start
            await _app.initialize()
            await _app.start()

            # Send Init Message
            try:
                init_text = (
                    f"🤖 <b>Trading Bot Initialized</b> (Session: <code>{_session_id}</code>)\n\n"
                    "Trading runtime is <b>OFF</b>.\n\n"
                    f"{get_initial_control_guide()}"
                )
                await wrap_send(init_text, parse_mode='HTML')
            except Exception as e:
                logging.error(f"[TG] Init send failed: {e}")

            # Polling
            logging.info("[Telegram] Starting polling...")
            updater = cast(Updater, _app.updater)
            await updater.start_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=True
            )

            # Wait forever
            await asyncio.Event().wait()

        try:
            loop.run_until_complete(main())
        except Exception as e:
            add_alert(f"[TG] CRITICAL ERROR: {str(e)[:40]}", "ERROR")
            logging.error(f"Telegram bot error: {e}")
        finally:
            loop.close()

    with _init_lock:
        if _is_initialized:
            logging.warning(f"[Telegram] Bot initialization skipped (already initialized in Session {_session_id})")
            return True

        logging.info(f"[Telegram] Initializing bot... (Session: {_session_id})")

        bot_token, chat_id = credentials_loader()
        if not bot_token or not chat_id:
            logging.error("Failed to load Telegram credentials. Bot not started.")
            return False

        _bot_token, _chat_id = bot_token, chat_id
        try:
            # Start bot in background thread
            bot_thread = threading.Thread(
                target=run_bot,
                args=(bot_token, chat_id),
                daemon=True,
            )
            bot_thread.start()
        except Exception:
            _bot_token = None
            _chat_id = None
            raise
        _is_initialized = True

    return True


def shutdown_telegram(message: str = "🛑 <b>Trading Bot Stopped</b>"):
    """
    Send a final message to Telegram before the program exits.
    """
    global _bot_token, _chat_id
    if not _bot_token or not _chat_id:
        return

    try:
        url = f"https://api.telegram.org/bot{_bot_token}/sendMessage"
        params = {
            "chat_id": _chat_id,
            "text": message,
            "parse_mode": "HTML"
        }
        requests.post(url, data=params, timeout=5)
    except Exception as e:
        logging.error(f"[Telegram] Failed to send shutdown message: {e}")
