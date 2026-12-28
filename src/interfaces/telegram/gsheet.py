# -*- coding: utf-8 -*-
"""Telegram /gsheet interactive menu and Toss-to-GSheet sync handler."""

import asyncio
import logging
from dataclasses import dataclass
from html import escape
from typing import Any, Callable, cast

from telegram import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    TypeHandler,
)

from interfaces.telegram.portfolio_formatter import (
    format_gsheet_cache_refresh_result,
    format_gsheet_sync_apply_result,
    format_gsheet_sync_preview,
)

from .guards import (
    clear_runtime_confirmation_pending,
    get_pending_confirmation_warning,
    mark_runtime_confirmation_pending,
)
from .utils import expire_conversation_message, wrap_edit, wrap_reply

GSHEET_MENU = 0
GSHEET_CONFIRM = 1


@dataclass(frozen=True)
class GsheetCommandDependencies:
    """Collaborators required by the /gsheet Telegram conversation."""

    refresh_gsheet_cache: Callable[[], dict[str, Any]]
    gsheet_sync_service: Any = None


async def _run_in_executor(func, *args):
    """Run a blocking application or infrastructure call."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, func, *args)


def build_gsheet_menu_keyboard() -> InlineKeyboardMarkup:
    """Build the top-level /gsheet action menu."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "📥 Refresh Bot Cache (Sheet → Bot)",
                    callback_data="gsheet_refresh",
                )
            ],
            [
                InlineKeyboardButton(
                    "📤 Sync Toss to Sheet (Toss → Sheet)",
                    callback_data="gsheet_toss_preview",
                )
            ],
            [InlineKeyboardButton("❌ Close", callback_data="gsheet_cancel")],
        ]
    )


def build_gsheet_sync_confirm_keyboard() -> InlineKeyboardMarkup:
    """Build confirmation buttons for applying previewed Toss sheet updates."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ Apply to Sheet",
                    callback_data="gsheet_toss_apply",
                ),
                InlineKeyboardButton("❌ Cancel", callback_data="gsheet_cancel"),
            ]
        ]
    )


async def _cmd_gsheet(
    dependencies: GsheetCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Command handler for /gsheet - open Google Sheets action menu."""
    logging.info("[TG] /gsheet from user")
    user_data = cast(dict[Any, Any], context.user_data)
    user_data.pop("gsheet_sync_plan", None)
    clear_runtime_confirmation_pending(context)

    menu_text = (
        "📄 <b>Google Sheets Menu</b>\n\n"
        "Select an action."
    )
    sent_msg = await wrap_reply(
        update,
        menu_text,
        parse_mode="HTML",
        reply_markup=build_gsheet_menu_keyboard(),
    )
    if sent_msg:
        user_data["last_gsheet_msg_id"] = sent_msg.message_id
    return GSHEET_MENU


async def _handle_gsheet_callback(
    dependencies: GsheetCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Handle inline button actions for the /gsheet menu and sync confirmation."""
    query = cast(CallbackQuery, update.callback_query)
    user_data = cast(dict[Any, Any], context.user_data)
    await query.answer()
    action = cast(str, query.data)
    logging.info("[TG] GSheet callback: %s", action)

    if action == "gsheet_cancel":
        user_data.pop("gsheet_sync_plan", None)
        user_data.pop("last_gsheet_msg_id", None)
        clear_runtime_confirmation_pending(context)
        await wrap_edit(update, "❌ <b>Cancelled.</b>", parse_mode="HTML")
        return ConversationHandler.END

    if action == "gsheet_refresh":
        user_data.pop("gsheet_sync_plan", None)
        clear_runtime_confirmation_pending(context)
        await wrap_edit(
            update,
            "⏳ <b>Refreshing GSheet cache...</b>",
            parse_mode="HTML",
        )
        try:
            result = await _run_in_executor(dependencies.refresh_gsheet_cache)
            await wrap_edit(
                update,
                format_gsheet_cache_refresh_result(result),
                parse_mode="HTML",
            )
        except Exception as exc:
            logging.error("[TG] gsheet_refresh failed: %s", exc)
            await wrap_edit(
                update,
                f"⚠️ <b>GSheet refresh failed:</b> <code>{escape(str(exc))}</code>",
                parse_mode="HTML",
            )
        user_data.pop("last_gsheet_msg_id", None)
        return ConversationHandler.END

    if action == "gsheet_toss_preview":
        sync_service = dependencies.gsheet_sync_service
        if sync_service is None:
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                "⚠️ <b>Toss sheet sync service is not configured.</b>",
                parse_mode="HTML",
            )
            return ConversationHandler.END

        await wrap_edit(
            update,
            "⏳ <b>Comparing Toss balances with Google Sheets...</b>",
            parse_mode="HTML",
        )
        try:
            preview = await _run_in_executor(sync_service.preview_toss_sync)
        except Exception as exc:
            logging.error("[TG] gsheet_toss_preview failed: %s", exc)
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                f"⚠️ <b>Sheet comparison failed:</b> <code>{escape(str(exc))}</code>",
                parse_mode="HTML",
            )
            return ConversationHandler.END

        if not preview.success or preview.plan is None:
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                f"⚠️ <b>Sheet comparison failed:</b> <code>{escape(str(preview.error or 'unknown error'))}</code>",
                parse_mode="HTML",
            )
            return ConversationHandler.END

        plan = preview.plan
        preview_text = format_gsheet_sync_preview(plan)
        if not plan.has_changes:
            user_data.pop("gsheet_sync_plan", None)
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(update, preview_text, parse_mode="HTML")
            return ConversationHandler.END

        user_data["gsheet_sync_plan"] = plan
        mark_runtime_confirmation_pending(context, "gsheet_sync")
        sent_msg = await wrap_edit(
            update,
            preview_text + get_pending_confirmation_warning(),
            parse_mode="HTML",
            reply_markup=build_gsheet_sync_confirm_keyboard(),
        )
        if sent_msg:
            user_data["last_gsheet_msg_id"] = sent_msg.message_id
        return GSHEET_CONFIRM

    if action == "gsheet_toss_apply":
        plan = user_data.pop("gsheet_sync_plan", None)
        clear_runtime_confirmation_pending(context)
        sync_service = dependencies.gsheet_sync_service
        if plan is None or sync_service is None:
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                "⚠️ <b>Request expired.</b> Run /gsheet again.",
                parse_mode="HTML",
            )
            return ConversationHandler.END

        await wrap_edit(
            update,
            "⏳ <b>Updating Google Sheets...</b>",
            parse_mode="HTML",
        )
        try:
            apply_res = await _run_in_executor(sync_service.apply_toss_sync, plan)
        except Exception as exc:
            logging.error("[TG] gsheet_toss_apply failed: %s", exc)
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                f"⚠️ <b>Sheet update failed:</b> <code>{escape(str(exc))}</code>",
                parse_mode="HTML",
            )
            return ConversationHandler.END

        if not apply_res.success:
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                f"⚠️ <b>Sheet update failed:</b> <code>{escape(str(apply_res.error or 'unknown error'))}</code>",
                parse_mode="HTML",
            )
            return ConversationHandler.END

        user_data.pop("last_gsheet_msg_id", None)
        await wrap_edit(
            update,
            format_gsheet_sync_apply_result(plan, apply_res),
            parse_mode="HTML",
        )
        return ConversationHandler.END

    return GSHEET_MENU


async def _gsheet_cancel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /cancel during an active /gsheet menu session."""
    user_data = cast(dict[Any, Any], context.user_data)
    user_data.pop("gsheet_sync_plan", None)
    user_data.pop("last_gsheet_msg_id", None)
    clear_runtime_confirmation_pending(context)
    await wrap_reply(update, "❌ <b>GSheet action cancelled.</b>", parse_mode="HTML")
    return ConversationHandler.END


async def _gsheet_timeout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Expire idle /gsheet menu or confirmation sessions."""
    logging.info("[TG] GSheet session timed out")
    user_data = cast(dict[Any, Any], context.user_data)
    user_data.pop("gsheet_sync_plan", None)
    last_msg_id = user_data.pop("last_gsheet_msg_id", None)
    clear_runtime_confirmation_pending(context)
    await expire_conversation_message(last_msg_id, "⏳ <b>Session Expired.</b>")
    return ConversationHandler.END


class GsheetCommandHandler:
    """Telegram /gsheet conversation handler with explicit dependencies."""

    def __init__(self, dependencies: GsheetCommandDependencies):
        self._dependencies = dependencies

    async def cmd_gsheet(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _cmd_gsheet(self._dependencies, update, context)

    async def handle_gsheet_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _handle_gsheet_callback(self._dependencies, update, context)

    async def gsheet_cancel_handler(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _gsheet_cancel_handler(update, context)

    async def gsheet_timeout_handler(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _gsheet_timeout_handler(update, context)


def register_gsheet_handlers(
    app: Application,
    dependencies: GsheetCommandDependencies,
) -> None:
    """Register the /gsheet ConversationHandler."""
    handler = GsheetCommandHandler(dependencies)
    gsheet_conv_handler = ConversationHandler(
        entry_points=[CommandHandler("gsheet", handler.cmd_gsheet)],
        states={
            GSHEET_MENU: [
                CallbackQueryHandler(
                    handler.handle_gsheet_callback, pattern=r"^gsheet_"
                )
            ],
            GSHEET_CONFIRM: [
                CallbackQueryHandler(
                    handler.handle_gsheet_callback, pattern=r"^gsheet_"
                )
            ],
            ConversationHandler.TIMEOUT: [
                TypeHandler(Update, handler.gsheet_timeout_handler)
            ],
        },
        fallbacks=[CommandHandler("cancel", handler.gsheet_cancel_handler)],
        conversation_timeout=60,
        per_message=False,
    )
    app.add_handler(gsheet_conv_handler)


def get_gsheet_commands_desc() -> str:
    """Return GSheet command description for Telegram help guides."""
    return "/gsheet - GSheet menu (cache refresh / Toss sync)"
