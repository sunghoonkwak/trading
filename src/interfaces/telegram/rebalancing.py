# -*- coding: utf-8 -*-
"""
Telegram Rebalancing Module

Handles the /rebalance command to view and execute the rebalancing strategy.
"""
import logging
from typing import Any, Optional, cast

from telegram import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    TypeHandler,
)

from application.strategy_run_service import StrategyRunService
from interfaces.telegram.report_formatter import (
    format_rebalancing_report,
    is_strategy_report_blocked,
)

from .system import (
    clear_runtime_confirmation_pending,
    get_pending_confirmation_warning,
    mark_runtime_confirmation_pending,
)
from .utils import expire_conversation_message, wrap_edit, wrap_reply

REB_CONFIRM = 0

def build_confirm_keyboard(has_orders: bool) -> Optional[InlineKeyboardMarkup]:
    if has_orders:
        keyboard = [[
            InlineKeyboardButton("✅ Execute Rebalance", callback_data="reb_yes"),
            InlineKeyboardButton("❌ Cancel", callback_data="reb_no")
        ]]
        return InlineKeyboardMarkup(keyboard)
    return None

async def _cmd_rebalance(
    strategy_run_service: StrategyRunService,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Handler for /rebalance command."""
    logging.info("[TG] /rebalance from user")
    user_data = cast(dict[Any, Any], context.user_data)

    try:
        reb_rep = strategy_run_service.run_rebalancing(execute=False)
    except Exception as e:
        logging.error(f"Rebalancing Calc Error: {e}", exc_info=True)
        await wrap_reply(update, f"⚠️ Error calculating rebalancing: {e}")
        return ConversationHandler.END

    user_data['strategy_reb'] = reb_rep

    report_text = format_rebalancing_report(reb_rep)

    # has_orders is true only if there are pending orders AND not blocked
    has_orders = bool(reb_rep.get('pending_orders')) and not is_strategy_report_blocked(reb_rep)

    keyboard = build_confirm_keyboard(has_orders)
    if has_orders:
        report_text += get_pending_confirmation_warning()
        mark_runtime_confirmation_pending(context, "rebalance")

    sent_msg = await wrap_reply(update, report_text, parse_mode='HTML', reply_markup=keyboard)
    if sent_msg:
        user_data['reb_msg_id'] = sent_msg.message_id

    return REB_CONFIRM if has_orders else ConversationHandler.END

async def _handle_reb_callback(
    strategy_run_service: StrategyRunService,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = cast(CallbackQuery, update.callback_query)
    user_data = cast(dict[Any, Any], context.user_data)
    await query.answer()
    data = cast(str, query.data)

    if data == "reb_no":
        await wrap_edit(update, "❌ <b>Cancelled.</b>", parse_mode='HTML')
        user_data.pop('strategy_reb', None)
        clear_runtime_confirmation_pending(context)
        return ConversationHandler.END

    if data == "reb_yes":
        await wrap_edit(update, "⏳ <b>Executing rebalance...</b>", parse_mode='HTML')

        try:
            reb_res = strategy_run_service.run_rebalancing(execute=True)
            final_report = format_rebalancing_report(reb_res)
            await wrap_edit(update, final_report, parse_mode='HTML')

        except Exception as e:
            logging.error(f"Rebalancing Exec Error: {e}", exc_info=True)
            await wrap_edit(update, f"❌ Execution Failed: {e}", parse_mode='HTML')

        user_data.pop('strategy_reb', None)
        clear_runtime_confirmation_pending(context)
        return ConversationHandler.END

async def _reb_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = cast(dict[Any, Any], context.user_data)
    await expire_conversation_message(user_data.get('reb_msg_id'))
    user_data.pop('strategy_reb', None)
    clear_runtime_confirmation_pending(context)
    return ConversationHandler.END


class RebalancingCommandHandler:
    """Telegram rebalancing handlers with one explicit application service."""

    def __init__(self, strategy_run_service: StrategyRunService):
        self._strategy_run_service = strategy_run_service

    def run_rebalancing_strategy(self, execute: bool = False):
        return self._strategy_run_service.run_rebalancing(execute=execute)

    async def cmd_rebalance(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _cmd_rebalance(self._strategy_run_service, update, context)

    async def handle_reb_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _handle_reb_callback(self._strategy_run_service, update, context)

    async def reb_timeout(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _reb_timeout(update, context)


def register_rebalancing_handlers(app: Application, strategy_run_service: StrategyRunService):
    handler = RebalancingCommandHandler(strategy_run_service)

    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("rebalance", handler.cmd_rebalance)],
        states={
            REB_CONFIRM: [CallbackQueryHandler(handler.handle_reb_callback, pattern=r'^reb_')],
            ConversationHandler.TIMEOUT: [TypeHandler(Update, handler.reb_timeout)]
        },
        fallbacks=[],
        conversation_timeout=60
    )
    app.add_handler(conv_handler)
