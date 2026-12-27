# -*- coding: utf-8 -*-
"""
Telegram Portfolio Module

This module handles portfolio specific Telegram commands with ConversationHandler
for interactive ticker selection.
"""
import logging
import warnings
from dataclasses import dataclass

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

from .utils import wrap_edit, wrap_edit_message, wrap_reply

# Conversation states
SELECT_TICKER = 0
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
        if last_msg_id:
            from .bot import _chat_id
            if _chat_id:
                await wrap_edit_message(
                    chat_id=_chat_id,
                    message_id=last_msg_id,
                    text="⏳ <b>Session Expired.</b>",
                    parse_mode='HTML'
                )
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


async def _cmd_gsheet(
    dependencies: PortfolioCommandDependencies,
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Command handler for /gsheet - refresh cached GSheet source data."""
    logging.info("[TG] /gsheet from user")
    try:
        result = await _run_in_executor(dependencies.refresh_gsheet_cache)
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
            lines.append(f"Updated: <code>{result['last_updated']}</code>")
        if result.get("error"):
            lines.extend(["", f"Warning: <code>{result['error']}</code>"])
        await wrap_reply(update, "\n".join(lines), parse_mode='HTML')
    except Exception as e:
        logging.error(f"[TG] cmd_gsheet failed: {e}")
        await wrap_reply(
            update,
            f"⚠️ <b>GSheet refresh failed:</b> <code>{e}</code>",
            parse_mode='HTML',
        )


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

    app.add_handler(conv_handler)
    app.add_handler(CommandHandler("gsheet", handler.cmd_gsheet))
    app.add_handler(CommandHandler("portfolio_weight", handler.cmd_portfolio_weight))
    app.add_handler(CommandHandler("placed_orders", handler.cmd_placed_orders))


def get_portfolio_commands_desc() -> str:
    """Return Portfolio command descriptions for init message."""
    return (
        "/portfolio - Portfolio check (interactive)\n"
        "/gsheet - Refresh cached GSheet data\n"
        "/portfolio_weight - Rebalancing suggestions\n"
        "/placed_orders - Show open orders"
    )
