# -*- coding: utf-8 -*-
"""
Telegram Strategy Module (Refactored)

Handles the /strategy command to view and execute all active strategies.
"""
import logging
from dataclasses import dataclass
from datetime import datetime
from html import escape
from typing import Any, Callable, Optional, cast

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
from domain.strategy.constants import TZ_ET
from interfaces.telegram.report_formatter import (
    format_strategy_report,
    is_strategy_report_blocked,
)

from .system import (
    clear_runtime_confirmation_pending,
    get_pending_confirmation_warning,
    mark_runtime_confirmation_pending,
)
from .utils import expire_conversation_message, wrap_edit, wrap_reply

STRATEGY_CONFIRM = 0
CLEAR_HISTORY_CONFIRM = 0
CLEAR_HISTORY_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class StrategyCommandDependencies:
    strategy_run_service: StrategyRunService
    clear_history: Callable[[str], dict]
    normalize_history_date: Callable[[str], str]
    prepare_cash_funding: Callable[[dict], tuple[Any, dict]]
    execute_cash_funding: Callable[[dict | None], tuple[Any, dict]]
    save_cash_funding_result: Callable[[str, dict], None]

def build_confirm_keyboard(
    has_orders: bool,
    cash_funding_required: bool = False,
) -> Optional[InlineKeyboardMarkup]:
    if not has_orders:
        return None

    keyboard = []
    if cash_funding_required:
        keyboard.append([
            InlineKeyboardButton(
                "💵 Sell cash_ticker & Execute",
                callback_data="strategy_with_cash_sale",
            )
        ])
    keyboard.append([
        InlineKeyboardButton(
            "✅ Execute Without Cash Sale",
            callback_data="strategy_without_cash_sale",
        )
    ])
    keyboard.append([
        InlineKeyboardButton("❌ Cancel", callback_data="strategy_no")
    ])
    return InlineKeyboardMarkup(keyboard)

async def _cmd_strategy(
    dependencies: StrategyCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Handler for /strategy command."""
    logging.info("[TG] /strategy from user")
    user_data = cast(dict[Any, Any], context.user_data)

    try:
        raoeo_rep, va_rep = dependencies.strategy_run_service.run_suite(execute=False)
    except Exception as e:
        logging.error(f"Strategy Calc Error: {e}", exc_info=True)
        await wrap_reply(update, f"⚠️ Error calculating strategies: {e}")
        return ConversationHandler.END

    raoeo_has_orders = bool(raoeo_rep.get('pending_orders')) and not is_strategy_report_blocked(raoeo_rep)
    va_has_orders = bool(va_rep.get('pending_orders')) and not is_strategy_report_blocked(va_rep)

    has_orders = raoeo_has_orders or va_has_orders
    cash_funding_required = False
    if raoeo_has_orders:
        try:
            funding_order, funding_info = dependencies.prepare_cash_funding(raoeo_rep)
            raoeo_rep["cash_funding"] = {
                **funding_info,
                "order": funding_order,
            }
            cash_funding_required = bool(funding_info.get("required"))
        except Exception as e:
            logging.error(f"Cash Funding Calculation Error: {e}", exc_info=True)
            await wrap_reply(update, f"⚠️ Error calculating cash funding: {e}")
            return ConversationHandler.END

    user_data['strategy_raoeo'] = raoeo_rep
    user_data['strategy_va'] = va_rep

    report_text = format_strategy_report(raoeo_rep, va_rep)
    keyboard = build_confirm_keyboard(has_orders, cash_funding_required)
    if has_orders:
        report_text += get_pending_confirmation_warning()
        mark_runtime_confirmation_pending(context, "strategy")

    sent_msg = await wrap_reply(update, report_text, parse_mode='HTML', reply_markup=keyboard)
    if sent_msg:
        user_data['strategy_msg_id'] = sent_msg.message_id

    return STRATEGY_CONFIRM if has_orders else ConversationHandler.END


async def _cmd_clear_strategy_history(
    dependencies: StrategyCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    raw_date = context.args[0] if context.args else ""
    try:
        target_date = dependencies.normalize_history_date(raw_date)
    except ValueError as e:
        escaped_date = escape(raw_date)
        await wrap_reply(
            update,
            f"⚠️ Invalid date: <code>{escaped_date}</code>\n"
            f"{escape(str(e))}",
            parse_mode='HTML',
        )
        return ConversationHandler.END
    logging.info("[TG] /clear_strategy_history date=%s", target_date)

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🧹 Clear Strategy History",
                callback_data=f"clear_strategy_history_yes:{target_date}",
            )
        ],
        [
            InlineKeyboardButton(
                "❌ Cancel",
                callback_data="clear_strategy_history_no",
            )
        ],
    ])
    sent_msg = await wrap_reply(
        update,
        f"⚠️ Clear all strategy history for <b>{target_date}</b>?\n"
        "This deletes RAOEO, VA, and rebalancing history for that date so they can run again."
        f"{get_pending_confirmation_warning()}",
        parse_mode='HTML',
        reply_markup=keyboard,
    )
    mark_runtime_confirmation_pending(
        context,
        "clear_strategy_history",
        timeout_seconds=CLEAR_HISTORY_TIMEOUT_SECONDS,
    )
    user_data = getattr(context, "user_data", None)
    if user_data is not None and sent_msg:
        user_data["clear_history_msg_id"] = sent_msg.message_id
    return CLEAR_HISTORY_CONFIRM


async def _handle_clear_strategy_history_callback(
    dependencies: StrategyCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = cast(CallbackQuery, update.callback_query)
    await query.answer()
    data = cast(str, query.data)
    user_data = getattr(context, "user_data", None)

    if data == "clear_strategy_history_no":
        await wrap_edit(update, "❌ <b>Cancelled.</b>", parse_mode='HTML')
        if user_data is not None:
            user_data.pop("clear_history_msg_id", None)
        clear_runtime_confirmation_pending(context)
        return ConversationHandler.END

    if not data.startswith("clear_strategy_history_yes:"):
        return CLEAR_HISTORY_CONFIRM

    target_date = data.split(":", 1)[1]
    try:
        result = dependencies.clear_history(target_date)
        if result["removed"]:
            message = f"✅ Cleared all strategy history for {result['date']}."
        else:
            message = f"ℹ️ No strategy history found for {result['date']}."
        await wrap_edit(update, message, parse_mode='HTML')
    except Exception as e:
        logging.error("[TG] clear strategy history failed: %s", e, exc_info=True)
        await wrap_edit(
            update,
            f"❌ <b>Failed to clear strategy history.</b>\n{e}",
            parse_mode='HTML',
        )
    finally:
        if user_data is not None:
            user_data.pop("clear_history_msg_id", None)
        clear_runtime_confirmation_pending(context)
    return ConversationHandler.END


async def _clear_strategy_history_timeout(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    user_data = getattr(context, "user_data", None)
    msg_id = user_data.pop("clear_history_msg_id", None) if user_data is not None else None
    await expire_conversation_message(msg_id)
    clear_runtime_confirmation_pending(context)
    return ConversationHandler.END

async def _handle_strategy_callback(
    dependencies: StrategyCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    query = cast(CallbackQuery, update.callback_query)
    user_data = cast(dict[Any, Any], context.user_data)
    await query.answer()
    data = cast(str, query.data)

    if data == "strategy_no":
        await wrap_edit(update, "❌ <b>Cancelled.</b>", parse_mode='HTML')
        user_data.pop('strategy_raoeo', None)
        user_data.pop('strategy_va', None)
        clear_runtime_confirmation_pending(context)
        return ConversationHandler.END

    if data in ("strategy_with_cash_sale", "strategy_without_cash_sale"):
        await wrap_edit(update, "⏳ <b>Executing orders...</b>", parse_mode='HTML')

        try:
            funding_result = None
            if data == "strategy_with_cash_sale":
                stored_raoeo_report = user_data.get('strategy_raoeo')
                funding_result, funding_info = dependencies.execute_cash_funding(
                    stored_raoeo_report
                )
                funding_failed = (
                    funding_info.get("required")
                    and (funding_result is None or not funding_result["success"])
                )
                if funding_result is not None:
                    report_date = user_data.get(
                        'strategy_raoeo', {}
                    ).get('date', datetime.now(TZ_ET).strftime("%Y-%m-%d"))
                    dependencies.save_cash_funding_result(report_date, funding_result)
                if funding_failed:
                    reason = funding_info.get("error")
                    if funding_result is not None:
                        reason = funding_result.get("message")
                    await wrap_edit(
                        update,
                        f"❌ <b>Cash funding failed.</b>\n{reason or 'Funding sale unavailable.'}",
                        parse_mode='HTML',
                    )
                    user_data.pop('strategy_raoeo', None)
                    user_data.pop('strategy_va', None)
                    clear_runtime_confirmation_pending(context)
                    return ConversationHandler.END

            raoeo_res, va_res = dependencies.strategy_run_service.run_suite(execute=True)
            if funding_result is not None:
                raoeo_res["cash_funding_results"] = [funding_result]
                broker_reports = raoeo_res.get("broker_reports")
                funding_broker = (
                    funding_result.get("broker")
                    if isinstance(funding_result, dict)
                    else None
                )
                if isinstance(broker_reports, dict) and funding_broker in broker_reports:
                    broker_reports[funding_broker]["cash_funding_results"] = [
                        funding_result
                    ]

            final_report = format_strategy_report(raoeo_res, va_res)
            await wrap_edit(update, final_report, parse_mode='HTML')

        except Exception as e:
            logging.error(f"Strategy Exec Error: {e}", exc_info=True)
            await wrap_edit(update, f"❌ Execution Failed: {e}", parse_mode='HTML')

        user_data.pop('strategy_raoeo', None)
        user_data.pop('strategy_va', None)
        clear_runtime_confirmation_pending(context)
        return ConversationHandler.END

async def _strategy_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = cast(dict[Any, Any], context.user_data)
    await expire_conversation_message(user_data.get('strategy_msg_id'))
    user_data.pop('strategy_raoeo', None)
    user_data.pop('strategy_va', None)
    clear_runtime_confirmation_pending(context)
    return ConversationHandler.END


class StrategyCommandHandler:
    """Telegram strategy handlers with explicit application use cases."""

    def __init__(self, dependencies: StrategyCommandDependencies):
        self._dependencies = dependencies

    def run_strategy_suite(self, execute: bool = False):
        return self._dependencies.strategy_run_service.run_suite(execute=execute)

    async def cmd_strategy(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _cmd_strategy(self._dependencies, update, context)

    async def cmd_clear_strategy_history(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _cmd_clear_strategy_history(self._dependencies, update, context)

    async def handle_clear_strategy_history_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _handle_clear_strategy_history_callback(
            self._dependencies, update, context
        )

    async def handle_strategy_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _handle_strategy_callback(self._dependencies, update, context)

    async def strategy_timeout(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _strategy_timeout(update, context)

    async def clear_strategy_history_timeout(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _clear_strategy_history_timeout(update, context)


def register_strategy_handlers(
    app: Application, dependencies: StrategyCommandDependencies
):
    handler = StrategyCommandHandler(dependencies)
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("strategy", handler.cmd_strategy)],
        states={
            STRATEGY_CONFIRM: [CallbackQueryHandler(handler.handle_strategy_callback, pattern=r'^strategy_')],
            ConversationHandler.TIMEOUT: [TypeHandler(Update, handler.strategy_timeout)]
        },
        fallbacks=[],
        conversation_timeout=60
    )
    clear_history_conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("clear_strategy_history", handler.cmd_clear_strategy_history)
        ],
        states={
            CLEAR_HISTORY_CONFIRM: [
                CallbackQueryHandler(
                    handler.handle_clear_strategy_history_callback,
                    pattern=r'^clear_strategy_history_',
                )
            ],
            ConversationHandler.TIMEOUT: [
                TypeHandler(Update, handler.clear_strategy_history_timeout)
            ],
        },
        fallbacks=[],
        conversation_timeout=CLEAR_HISTORY_TIMEOUT_SECONDS,
        per_message=False,
    )
    app.add_handler(conv_handler)
    app.add_handler(clear_history_conv_handler)
