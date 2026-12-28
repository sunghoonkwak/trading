# -*- coding: utf-8 -*-
"""
Telegram Portfolio Module

This module handles portfolio specific Telegram commands with ConversationHandler
for interactive ticker selection.
"""
import logging
import warnings
from dataclasses import dataclass
from html import escape

from telegram.warnings import PTBUserWarning

warnings.filterwarnings("ignore", category=PTBUserWarning)
import asyncio
from typing import Any, Callable, cast

from telegram import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from application.ports import MarketPriceReader, OpenOrderReader, PortfolioReader
from interfaces.telegram.portfolio_formatter import (
    format_placed_orders,
    format_portfolio_summary,
    format_ticker_detail,
    format_ticker_not_in_portfolio,
    format_weight_diffs,
)

from .system import (
    clear_runtime_confirmation_pending,
    get_pending_confirmation_warning,
    mark_runtime_confirmation_pending,
)
from .utils import expire_conversation_message, wrap_edit, wrap_reply

# Conversation states
SELECT_TICKER = 0
GSHEET_MENU = 0
GSHEET_CONFIRM = 1
@dataclass(frozen=True)
class PortfolioCommandDependencies:
    """Portfolio collaborators owned by one Telegram handler registration."""

    reader: PortfolioReader
    market_reader: MarketPriceReader
    order_reader: OpenOrderReader
    get_weight_diffs: Any
    refresh_gsheet_cache: Any
    load_stock_configuration: Callable[[], dict]
    get_fear_and_greed: Callable[[], float]
    gsheet_sync_service: Any = None


async def _run_in_executor(func, *args):
    """Run a blocking application or infrastructure call."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, func, *args)


def build_ticker_keyboard(
    portfolio_data: dict,
    load_stock_configuration: Callable[[], dict],
) -> InlineKeyboardMarkup:
    """
    Build InlineKeyboard with tickers from stock_configuration.json
    where telegram_button is True.

    Args:
        portfolio_data: Full portfolio data from get_portfolio_data()

    Returns:
        InlineKeyboardMarkup with ticker buttons
    """
    button_tickers = []

    try:
        config = load_stock_configuration()

        # Get tickers with telegram_button: true from both KR and US
        for region in ['KR', 'US']:
            for stock in config.get(region, []):
                if stock.get('telegram_button', False):
                    button_tickers.append(stock['ticker'])
    except Exception as e:
        logging.warning(f"Failed to load stock_configuration.json: {e}")
        # Fallback: use top tickers from portfolio
        merged_data = portfolio_data.get("merged_data", {})
        targets = portfolio_data.get("targets", {})
        ticker_weights = []
        for ticker, data in merged_data.items():
            if data.get("type") == "CASH" or "cash" in ticker.lower():
                continue
            tgt = targets.get(ticker, 0)
            ticker_weights.append((ticker, tgt))
        ticker_weights.sort(key=lambda x: x[1], reverse=True)
        button_tickers = [t_w[0] for t_w in ticker_weights[:8]]

    # Build keyboard (2 columns)
    keyboard = []
    for i in range(0, len(button_tickers), 2):
        row = [InlineKeyboardButton(button_tickers[i], callback_data=f"port_{button_tickers[i]}")]
        if i + 1 < len(button_tickers):
            row.append(InlineKeyboardButton(button_tickers[i+1], callback_data=f"port_{button_tickers[i+1]}"))
        keyboard.append(row)

    return InlineKeyboardMarkup(keyboard)


async def _cmd_portfolio(
    dependencies: PortfolioCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Command handler for /portfolio - Entry point for ConversationHandler."""

    logging.info("[TG] /portfolio from user")
    user_data = cast(dict[Any, Any], context.user_data)
    try:
        # Get portfolio data and cache in user_data
        data = await _run_in_executor(dependencies.reader.get_portfolio_data)
        user_data['portfolio_data'] = data

        # Format summary message
        msg = format_portfolio_summary(data, dependencies.get_fear_and_greed)

        # Build keyboard
        keyboard = build_ticker_keyboard(
            data, dependencies.load_stock_configuration
        )

        sent_msg = await wrap_reply(update, msg, parse_mode='HTML', reply_markup=keyboard)
        if sent_msg:
            user_data['last_port_msg_id'] = sent_msg.message_id

        return SELECT_TICKER
    except Exception as e:
        logging.error(f"[TG] cmd_portfolio failed: {e}")
        user_data.pop('portfolio_data', None)
        return ConversationHandler.END


async def _handle_ticker_callback(
    dependencies: PortfolioCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Handle InlineKeyboard button clicks for ticker selection."""
    user_data = cast(dict[Any, Any], context.user_data)
    try:
        query = cast(CallbackQuery, update.callback_query)
        await query.answer()

        callback_data = cast(str, query.data)
        logging.info(f"[TG] Callback: {callback_data}")

        # Handle cancel
        if callback_data == "port_cancel":
            await wrap_edit(update, "👋 Portfolio session closed.", parse_mode='HTML')
            user_data.pop('portfolio_data', None)
            return ConversationHandler.END

        # Extract ticker from callback_data (format: port_TICKER)
        if not callback_data.startswith("port_"):
            return SELECT_TICKER

        ticker = callback_data[5:]  # Remove "port_" prefix

        # Get cached portfolio data
        portfolio_data = user_data.get('portfolio_data', {})
        merged_data = portfolio_data.get("merged_data", {})

        # Find ticker (case-insensitive)
        ticker_upper = ticker.upper()
        found_ticker = None
        for t in merged_data.keys():
            if t.upper() == ticker_upper:
                found_ticker = t
                break

        if not found_ticker:
            detail_msg = format_ticker_not_in_portfolio(
                ticker, portfolio_data, dependencies.market_reader
            )
            keyboard = build_ticker_keyboard(
                portfolio_data, dependencies.load_stock_configuration
            )
            await wrap_edit(update, detail_msg, parse_mode='HTML', reply_markup=keyboard)
            return SELECT_TICKER

        # Format and send ticker detail
        ticker_data = merged_data[found_ticker]
        detail_msg = format_ticker_detail(
            found_ticker, ticker_data, portfolio_data, dependencies.market_reader
        )

        # Edit message to show detail
        keyboard = build_ticker_keyboard(
            portfolio_data, dependencies.load_stock_configuration
        )
        sent_msg = await wrap_edit(update, detail_msg, parse_mode='HTML', reply_markup=keyboard)
        if sent_msg:
            user_data['last_port_msg_id'] = sent_msg.message_id

        return SELECT_TICKER
    except Exception as e:
        logging.error(f"[TG] handle_ticker_callback failed: {e}")
        return SELECT_TICKER


async def _handle_ticker_text(
    dependencies: PortfolioCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Handle text input for ticker selection."""
    user_data = cast(dict[Any, Any], context.user_data)
    try:
        message = cast(Message, update.message)
        ticker_input = cast(str, message.text).strip().upper()

        # Get cached portfolio data
        portfolio_data = user_data.get('portfolio_data', {})
        merged_data = portfolio_data.get("merged_data", {})

        # Find ticker (case-insensitive)
        found_ticker = None
        for t in merged_data.keys():
            if t.upper() == ticker_input:
                found_ticker = t
                break

        if not found_ticker:
            # Ticker not in portfolio - show target weight info
            detail_msg = format_ticker_not_in_portfolio(
                ticker_input, portfolio_data, dependencies.market_reader
            )
            keyboard = build_ticker_keyboard(
                portfolio_data, dependencies.load_stock_configuration
            )
            sent_msg = await wrap_reply(update, detail_msg, parse_mode='HTML', reply_markup=keyboard)
            if sent_msg:
                user_data['last_port_msg_id'] = sent_msg.message_id
            return SELECT_TICKER

        # Format and send ticker detail
        ticker_data = merged_data[found_ticker]
        detail_msg = format_ticker_detail(
            found_ticker, ticker_data, portfolio_data, dependencies.market_reader
        )

        keyboard = build_ticker_keyboard(
            portfolio_data, dependencies.load_stock_configuration
        )
        sent_msg = await wrap_reply(update, detail_msg, parse_mode='HTML', reply_markup=keyboard)
        if sent_msg:
            user_data['last_port_msg_id'] = sent_msg.message_id

        return SELECT_TICKER
    except Exception as e:
        logging.error(f"[TG] handle_ticker_text failed: {e}")
        return SELECT_TICKER


async def _cancel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /cancel command to exit conversation."""
    logging.info("[TG] /cancel from user")
    user_data = cast(dict[Any, Any], context.user_data)
    user_data.pop('portfolio_data', None)
    try:
        await wrap_reply(update, "👋 Portfolio session closed.", parse_mode='HTML')
    except Exception as e:
        logging.error(f"[TG] cancel_handler reply failed: {e}")
    return ConversationHandler.END


async def _timeout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle conversation timeout."""
    logging.info("[TG] Portfolio session timed out")
    user_data = cast(dict[Any, Any], context.user_data)

    try:
        user_data.pop('portfolio_data', None)
        last_msg_id = user_data.pop('last_port_msg_id', None)
        await expire_conversation_message(last_msg_id, "⏳ <b>Session Expired.</b>")
    except Exception as e:
        logging.error(f"[TG] Timeout process error: {e}")

    return ConversationHandler.END


async def _cmd_placed_orders(
    dependencies: PortfolioCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Command handler for /placed_orders - Show open orders."""
    logging.info("[TG] /placed_orders from user")
    try:
        df, num_us, num_kr, num_toss = await _run_in_executor(
            dependencies.order_reader.fetch_open_orders
        )
        msg = format_placed_orders(df, num_us, num_kr, num_toss)
        await wrap_reply(update, msg, parse_mode='HTML')
    except Exception as e:
        logging.error(f"[TG] cmd_placed_orders failed: {e}")


async def _cmd_portfolio_weight(
    dependencies: PortfolioCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Command handler for /portfolio_weight."""
    logging.info("[TG] /portfolio_weight from user")
    try:
        diffs, total_usd, cash_info = await _run_in_executor(
            dependencies.get_weight_diffs, "all"
        )
        msg = format_weight_diffs(
            diffs, total_usd, cash_info, dependencies.get_fear_and_greed
        )
        await wrap_reply(update, msg, parse_mode='HTML')
    except Exception as e:
        logging.error(f"[TG] cmd_portfolio_weight failed: {e}")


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


def _format_sync_qty(value: float) -> str:
    if abs(value - round(value)) < 1e-6:
        return f"{int(round(value)):,}"
    return f"{value:,.6f}".rstrip("0").rstrip(".")


def _format_sync_amount(value: float, sheet_name: str) -> str:
    if sheet_name.upper() == "KRW":
        return f"₩{value:,.0f}"
    if abs(value - round(value, 2)) > 1e-4:
        formatted = f"{value:,.4f}".rstrip("0").rstrip(".")
        return f"${formatted}"
    return f"${value:,.2f}"


def _format_sync_changes_lines(plan: Any) -> list[str]:
    lines: list[str] = []
    grouped: dict[str, list[Any]] = {}
    for change in plan.changes:
        grouped.setdefault(change.sheet_name, []).append(change)

    for sheet_name, items in grouped.items():
        lines.extend(["", f"<b>[{escape(sheet_name)} Sheet]</b>"])
        for change in items:
            ticker = escape(str(change.ticker))
            if change.is_cash:
                old_str = _format_sync_amount(change.old_qty, sheet_name)
                new_str = _format_sync_amount(change.new_qty, sheet_name)
                lines.append(
                    f"💵 <b>{ticker}</b> (Row {change.row_number}): "
                    f"<code>{old_str}</code> → <code>{new_str}</code>"
                )
                continue

            parts = []
            if change.update_qty:
                parts.append(
                    f"Qty <code>{_format_sync_qty(change.old_qty)}</code> → "
                    f"<code>{_format_sync_qty(change.new_qty)}</code>"
                )
            if change.update_avg_price:
                parts.append(
                    f"Avg <code>{_format_sync_amount(change.old_avg_price, sheet_name)}</code> → "
                    f"<code>{_format_sync_amount(change.new_avg_price, sheet_name)}</code>"
                )
            prefix = "🔻" if change.is_sold_out else "•"
            suffix = ", Sold Out" if change.is_sold_out else ""
            lines.append(
                f"{prefix} <b>{ticker}</b> (Row {change.row_number}{suffix}): "
                + ", ".join(parts)
            )
    return lines


def _format_unregistered_holdings_lines(plan: Any) -> list[str]:
    unregistered = getattr(plan, "unregistered_holdings", ()) or ()
    if not unregistered:
        return []
    lines = ["", "⚠️ <b>Unregistered Holdings (Add Manually)</b>"]
    for item in unregistered:
        ticker = escape(str(item.ticker))
        sheet = escape(str(item.sheet_name))
        qty_str = _format_sync_qty(item.qty)
        avg_str = _format_sync_amount(item.avg_price, item.sheet_name)
        lines.append(
            f"• [{sheet}] <b>{ticker}</b>: Qty <code>{qty_str}</code>, Avg <code>{avg_str}</code>"
        )
    return lines


def format_gsheet_sync_preview(plan: Any) -> str:
    """Render a dry-run diff preview for Toss-to-GSheet synchronization."""
    if not plan.has_changes:
        lines = ["✅ <b>Toss sheet is already up to date.</b>"]
        lines.extend(_format_unregistered_holdings_lines(plan))
        return "\n".join(lines)

    lines = [
        "📤 <b>Toss → Google Sheets Update Preview</b>",
        f"Pending updates: <b>{len(plan.changes)}</b> (Qty / Avg Price cells only)",
    ]
    lines.extend(_format_sync_changes_lines(plan))
    lines.extend(_format_unregistered_holdings_lines(plan))
    return "\n".join(lines)


def format_gsheet_sync_apply_result(plan: Any, apply_res: Any) -> str:
    """Render the applied Toss-to-GSheet update summary with changed rows."""
    cache_status = (
        "Done" if apply_res.cache_refreshed else "Failed (sheet updated)"
    )
    lines = [
        "✅ <b>Google Sheets Updated</b>",
        "",
        f"Updated rows: <b>{apply_res.updated_rows}</b>",
        f"Bot cache refresh: <b>{cache_status}</b>",
    ]
    if apply_res.cache_error:
        lines.append(
            f"Cache warning: <code>{escape(str(apply_res.cache_error))}</code>"
        )
    lines.extend(_format_sync_changes_lines(plan))
    lines.extend(_format_unregistered_holdings_lines(plan))
    return "\n".join(lines)


def _format_gsheet_cache_refresh_result(result: dict[str, Any]) -> str:
    status = (
        "✅ <b>GSheet cache updated</b>"
        if result["success"]
        else "⚠️ <b>GSheet cache updated with warnings</b>"
    )
    lines = [
        status,
        "",
        f"Holdings: {result['holdings_count']}",
        f"Cash rows: {result['cash_count']}",
        f"Accounts: {result['accounts_count']}",
    ]
    if result.get("last_updated"):
        lines.append(f"Updated: <code>{escape(str(result['last_updated']))}</code>")
    if result.get("error"):
        lines.extend(["", f"Warning: <code>{escape(str(result['error']))}</code>"])
    return "\n".join(lines)


async def _cmd_gsheet(
    dependencies: PortfolioCommandDependencies,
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
    dependencies: PortfolioCommandDependencies,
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
                _format_gsheet_cache_refresh_result(result),
                parse_mode="HTML",
            )
        except Exception as e:
            logging.error("[TG] gsheet_refresh failed: %s", e)
            await wrap_edit(
                update,
                f"⚠️ <b>GSheet refresh failed:</b> <code>{escape(str(e))}</code>",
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
        except Exception as e:
            logging.error("[TG] gsheet_toss_preview failed: %s", e)
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                f"⚠️ <b>Sheet comparison failed:</b> <code>{escape(str(e))}</code>",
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
        except Exception as e:
            logging.error("[TG] gsheet_toss_apply failed: %s", e)
            user_data.pop("last_gsheet_msg_id", None)
            await wrap_edit(
                update,
                f"⚠️ <b>Sheet update failed:</b> <code>{escape(str(e))}</code>",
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


class PortfolioCommandHandler:
    """Telegram portfolio handlers with one explicit dependency composition."""

    def __init__(self, dependencies: PortfolioCommandDependencies):
        self._dependencies = dependencies

    async def cmd_portfolio(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _cmd_portfolio(self._dependencies, update, context)

    async def handle_ticker_callback(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _handle_ticker_callback(self._dependencies, update, context)

    async def handle_ticker_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _handle_ticker_text(self._dependencies, update, context)

    async def cancel_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _cancel_handler(update, context)

    async def timeout_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _timeout_handler(update, context)

    async def cmd_placed_orders(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return await _cmd_placed_orders(self._dependencies, update, context)

    async def cmd_portfolio_weight(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ):
        return await _cmd_portfolio_weight(self._dependencies, update, context)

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

    def format_ticker_detail(self, ticker: str, data: dict, portfolio_data: dict) -> str:
        return format_ticker_detail(
            ticker, data, portfolio_data, self._dependencies.market_reader
        )

    def format_ticker_not_in_portfolio(self, ticker: str, portfolio_data: dict) -> str:
        return format_ticker_not_in_portfolio(
            ticker, portfolio_data, self._dependencies.market_reader
        )


def register_portfolio_handlers(
    app: Application,
    dependencies: PortfolioCommandDependencies,
):
    """Register Portfolio command handlers."""
    handler = PortfolioCommandHandler(dependencies)

    # ConversationHandler for /portfolio
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("portfolio", handler.cmd_portfolio)],
        states={
            SELECT_TICKER: [
                CallbackQueryHandler(handler.handle_ticker_callback, pattern=r'^port_'),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handler.handle_ticker_text)
            ],
            ConversationHandler.TIMEOUT: [TypeHandler(Update, handler.timeout_handler)]
        },
        fallbacks=[
            CommandHandler("cancel", handler.cancel_handler)
        ],
        conversation_timeout=60,
        per_message=False,
    )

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
        fallbacks=[
            CommandHandler("cancel", handler.gsheet_cancel_handler)
        ],
        conversation_timeout=60,
        per_message=False,
    )

    app.add_handler(conv_handler)
    app.add_handler(gsheet_conv_handler)
    app.add_handler(CommandHandler("portfolio_weight", handler.cmd_portfolio_weight))
    app.add_handler(CommandHandler("placed_orders", handler.cmd_placed_orders))


def get_portfolio_commands_desc() -> str:
    """Return Portfolio command descriptions for init message."""
    return (
        "/portfolio - Portfolio check (interactive)\n"
        "/gsheet - GSheet menu (cache refresh / Toss sync)\n"
        "/portfolio_weight - Rebalancing suggestions\n"
        "/placed_orders - Show open orders"
    )
