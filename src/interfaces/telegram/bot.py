# -*- coding: utf-8 -*-
"""
Telegram lifecycle interface adapter.

This module manages Telegram bot initialization, handler registration,
and shutdown notifications.
"""
import asyncio
import logging
import threading
import uuid
from typing import Callable, Optional, cast

import requests
from telegram import Update
from telegram.ext import Application, ContextTypes, Updater

from application.runtime_service import RuntimeController
from interfaces.telegram.daily_report import register_daily_report_handler
from interfaces.telegram.gsheet import (
    GsheetCommandDependencies,
    get_gsheet_commands_desc,
    register_gsheet_handlers,
)
from interfaces.telegram.guards import register_chat_authorization_handler
from interfaces.telegram.memo import (
    MemoStore,
    get_memo_commands_desc,
    register_memo_handler,
)
from interfaces.telegram.portfolio import (
    PortfolioCommandDependencies,
    get_portfolio_commands_desc,
    register_portfolio_handlers,
)
from interfaces.telegram.rebalancing import register_rebalancing_handlers
from interfaces.telegram.strategy import (
    StrategyCommandDependencies,
    register_strategy_handlers,
)
from interfaces.telegram.system import (
    get_initial_control_guide,
    get_runtime_on_guide,
    register_system_handlers,
)
from interfaces.telegram.utils import set_chat_id, set_telegram_bot, wrap_send

# Module state
_app: Optional[Application] = None
_bot_token: Optional[str] = None
_chat_id: Optional[str] = None
_session_id: str = str(uuid.uuid4())[:8]  # Unique session ID (first 8 chars)
_init_lock = threading.Lock()
_is_initialized = False


def build_runtime_on_guide() -> str:
    """Assemble the active-runtime Telegram command guide from command modules."""
    portfolio_section = (
        f"{get_portfolio_commands_desc().strip()}\n"
        f"{get_gsheet_commands_desc().strip()}"
    )
    return get_runtime_on_guide(
        portfolio_desc=portfolio_section,
        memo_desc=get_memo_commands_desc().strip(),
    )


def initialize_telegram(
    *,
    portfolio_dependencies: PortfolioCommandDependencies,
    strategy_dependencies: StrategyCommandDependencies,
    strategy_run_service,
    memo_store: MemoStore,
    runtime_controller: RuntimeController,
    credentials_loader: Callable[[], tuple[Optional[str], Optional[str]]],
    add_alert: Callable[[str, str], None],
    gsheet_dependencies: Optional[GsheetCommandDependencies] = None,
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
                if context.error is None:
                    return
                from telegram.error import BadRequest

                if isinstance(context.error, BadRequest) and "Message is not modified" in str(
                    context.error
                ):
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
            register_system_handlers(
                _app,
                runtime_controller,
                runtime_on_guide=build_runtime_on_guide(),
            )
            register_portfolio_handlers(_app, portfolio_dependencies)
            if gsheet_dependencies is not None:
                register_gsheet_handlers(_app, gsheet_dependencies)
            register_strategy_handlers(_app, strategy_dependencies)
            register_rebalancing_handlers(_app, strategy_run_service)
            register_memo_handler(_app, memo_store)
            register_daily_report_handler(_app, history_dir=history_dir)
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
                await wrap_send(init_text, parse_mode="HTML")
            except Exception as exc:
                logging.error(f"[TG] Init send failed: {exc}")

            # Polling
            logging.info("[Telegram] Starting polling...")
            updater = cast(Updater, _app.updater)
            await updater.start_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=True,
            )

            # Wait forever
            await asyncio.Event().wait()

        try:
            loop.run_until_complete(main())
        except Exception as exc:
            add_alert(f"[TG] CRITICAL ERROR: {str(exc)[:40]}", "ERROR")
            logging.error(f"Telegram bot error: {exc}")
        finally:
            loop.close()

    with _init_lock:
        if _is_initialized:
            logging.warning(
                f"[Telegram] Bot initialization skipped (already initialized in Session {_session_id})"
            )
            return True

        logging.info(f"[Telegram] Initializing bot... (Session: {_session_id})")

        bot_token, chat_id = credentials_loader()
        if not bot_token or not chat_id:
            logging.error("Failed to load Telegram credentials. Bot not started.")
            return False

        _bot_token, _chat_id = bot_token, chat_id
        set_chat_id(chat_id)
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
            set_chat_id(None)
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
            "parse_mode": "HTML",
        }
        requests.post(url, data=params, timeout=5)
    except Exception as exc:
        logging.error(f"[Telegram] Failed to send shutdown message: {exc}")
