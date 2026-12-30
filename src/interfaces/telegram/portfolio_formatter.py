"""Telegram presentation helpers for portfolio application results."""

from collections.abc import Callable
from html import escape
from typing import Any

from application.ports import MarketPriceReader
from application.ports.order_normalization import toss_order_label_from_row
from domain.order_formatting import (
    first_present_value,
    format_order_quantity,
)
from domain.portfolio.processing import PortfolioProcessor
from domain.portfolio.scope import PORTFOLIO_SCOPE_KIS, PORTFOLIO_SCOPE_TOSS
from domain.portfolio.symbols import is_kr_asset


def format_portfolio_summary(
    data: dict,
    get_fear_and_greed: Callable[[], float],
) -> str:
    """Format portfolio summary result data for a Telegram message."""
    if data.get("error"):
        return f"⚠️ <b>Error:</b> {data['error']}"
    fg_index = int(get_fear_and_greed())
    stats = data.get("stats", {})
    total_usd = data.get("total_value_usd", 0)
    rate = data.get("exchange_rate") or 0
    total_krw = total_usd * rate if rate > 0 else 0
    broker_usd_cash = PortfolioProcessor.extract_broker_usd_cash(data)
    kis_usd = broker_usd_cash.get(PORTFOLIO_SCOPE_KIS)
    toss_usd = broker_usd_cash.get(PORTFOLIO_SCOPE_TOSS)

    lines = [
        f"💰 <b>Portfolio Summary</b> (Rate: {rate:,.1f} | F&G: {fg_index})",
        "",
        f"<b>Total</b>: <b>${total_usd/1000:,.1f}K</b> (₩{total_krw/1000000:,.1f}M)",
        f"<b>Cash</b>: <b>{stats.get('total_cash_usd', 0) / total_usd * 100 if total_usd > 0 else 0:.1f}%</b>",
        "",
        f"🇺🇸 <b>US Assets</b>: ${(stats.get('us_stock_usd', 0) + stats.get('us_cash_usd', 0)) / 1000:,.1f}K ({stats.get('us_pct', 0):.1f}%)",
        f"  Stock: ${stats.get('us_stock_usd', 0)/1000:,.1f}K | Cash: {stats.get('us_cash_ratio', 0):.1f}%",
    ]
    if kis_usd is not None or toss_usd is not None:
        kis_str = f"${kis_usd:,.2f}" if kis_usd is not None else "N/A"
        toss_str = f"${toss_usd:,.2f}" if toss_usd is not None else "N/A"
        lines.append(f"  USD Cash: KIS {kis_str} | Toss {toss_str}")
    lines.extend(
        [
            f"🇰🇷 <b>KR Assets</b>: ₩{(stats.get('kr_stock_krw', 0) + stats.get('kr_cash_krw', 0))/1000000:,.1f}M ({stats.get('kr_pct', 0):.1f}%)",
            f"  Stock: ₩{stats.get('kr_stock_krw', 0)/1000000:,.1f}M | Cash: {stats.get('kr_cash_ratio', 0):.1f}%",
            "",
            "📊 <i>Select a ticker below or type directly:</i>",
        ]
    )
    return "\n".join(lines)


def format_weight_diffs(
    diffs: list,
    total_usd: float,
    cash_info: dict,
    get_fear_and_greed: Callable[[], float],
) -> str:
    """
    Format weight differences for Telegram message.
    Args:
        diffs: List of diffs.
        total_usd: Total portfolio value in USD.
        cash_info: Dict with current/target cash weights.
    Returns:
        Formatted string with weight differences
    """
    fg_index = int(get_fear_and_greed())

    if not diffs:
        return f"⚖️ <b>Portfolio Rebalancing</b> (F&G: {fg_index})\n\nEverything is balanced!"

    sell_lines = []
    buy_lines = []

    def format_usd_k(value: float) -> str:
        return f"${value/1000:,.1f}K"

    for d in diffs:
        # Show top diffs if absolute diff >= 0.5% OR relative diff >= 30%
        is_significant_abs = d["abs_diff"] >= 0.005
        is_significant_rel = d["tgt_w"] > 0 and d["abs_diff"] / d["tgt_w"] >= 0.3

        if not (is_significant_abs or is_significant_rel):
            continue

        ticker = d["ticker"]
        # For Korean stocks, show name instead of ticker code
        display_name = (
            d.get("name", ticker)
            if is_kr_asset(
                ticker=ticker,
                currency=d.get("currency"),
                market=d.get("market"),
            )
            else ticker
        )
        if d.get("is_group"):
            group_name = d.get("name", ticker)
            current_value = format_usd_k(d.get("current_value_usd", d["cur_w"] * total_usd))
            target_value = format_usd_k(d.get("target_value_usd", d["tgt_w"] * total_usd))
            msg = (
                f"- <b>{group_name}</b> [{ticker}]: "
                f"{d['diff']*100:+.1f}% ({d['cur_w']*100:.1f}% -> {d['tgt_w']*100:.1f}%) "
                f"| {current_value} → {target_value} "
                f"| <b>Qty: {d['qty_diff']:+d} {ticker}</b>"
            )
        else:
            msg = (
                f"- <b>{display_name}</b>: {d['diff']*100:+.1f}% "
                f"({d['cur_w']*100:.1f}% -> {d['tgt_w']*100:.1f}%) "
                f"| <b>Qty: {d['qty_diff']:+d}</b>"
            )

        if d["diff"] < 0:
            sell_lines.append(msg)
        else:
            buy_lines.append(msg)

    lines = [
        f"⚖️ <b>Portfolio Rebalancing</b> (F&G: {fg_index} | Total: ${total_usd/1000:,.1f}K)"
    ]

    if cash_info:
        cur_cash = cash_info.get("current", 0) * 100
        tgt_cash = cash_info.get("target", 0) * 100
        lines.append(f"💵 <b>Cash</b>: {cur_cash:.1f}% → {tgt_cash:.1f}%")

    lines.append("")

    if sell_lines:
        lines.append("🔴 <b>SELL</b>")
        lines.extend(sell_lines)
        lines.append("")

    if buy_lines:
        lines.append("🟢 <b>BUY</b>")
        lines.extend(buy_lines)
        lines.append("")

    if not sell_lines and not buy_lines:
        lines.append("No significant differences found (>0.5% abs or >30% rel).")
    else:
        lines.append("<i>Significant changes (>0.5% abs or >30% rel) only</i>")

    return "\n".join(lines)


def format_ticker_detail(
    ticker: str,
    data: dict,
    portfolio_data: dict,
    market_reader: MarketPriceReader,
) -> str:
    """
    Format detailed ticker information for Telegram message.

    Args:
        ticker: Stock ticker symbol
        data: Merged data for this ticker from merged_data
        portfolio_data: Full portfolio data from get_portfolio_data()

    Returns:
        Formatted string with ticker details
    """
    qty = data.get("qty", 0)
    total_investment = data.get("total_investment", 0)
    currency = data.get("currency", "USD")
    name = data.get("name", ticker)

    avg_price = total_investment / qty if qty > 0 else 0

    # Priority: merged_data (broker API) -> market data API
    cur_price = data.get("cur_price", 0)

    if cur_price <= 0 and currency == "USD":
        cur_price = market_reader.get_current_price(ticker)
        if cur_price <= 0:
            cur_price = market_reader.fetch_price(ticker)

    if cur_price <= 0:
        cur_price = avg_price

    current_value = qty * cur_price
    pnl = current_value - total_investment
    pnl_pct = (pnl / total_investment * 100) if total_investment > 0 else 0

    current_weights = portfolio_data.get("current_weights", {})
    targets = portfolio_data.get("targets", {})
    cur_weight = current_weights.get(ticker, 0) * 100
    tgt_weight = targets.get(ticker, 0) * 100
    weight_diff = tgt_weight - cur_weight

    sym = "$" if currency == "USD" else "₩"

    if currency == "USD":
        avg_str = f"{sym}{avg_price:,.2f}"
        cur_str = f"{sym}{cur_price:,.2f}"
        pnl_str = f"{sym}{pnl:+,.2f}"
    else:
        avg_str = f"{sym}{avg_price:,.0f}"
        cur_str = f"{sym}{cur_price:,.0f}"
        pnl_str = f"{sym}{pnl:+,.0f}"

    pnl_emoji = "📈" if pnl >= 0 else "📉"

    lines = [
        f"📊 <b>{ticker}</b> ({name})",
        "",
        f"<b>Qty:</b> {qty:,.2f}" if qty != int(qty) else f"<b>Qty:</b> {int(qty):,}",
        f"<b>Avg Price:</b> {avg_str}",
        f"<b>Cur Price:</b> {cur_str}",
        "",
        f"{pnl_emoji} <b>P&L:</b> {pnl_str} ({pnl_pct:+.1f}%)",
        "",
        f"<b>Cur Weight:</b> {cur_weight:.2f}%",
        f"<b>Tgt Weight:</b> {tgt_weight:.2f}%",
        f"<b>Weight Diff:</b> {weight_diff:+.2f}%",
        "",
        "<i>Select another ticker or /cancel to exit</i>",
    ]

    return "\n".join(lines)


def format_ticker_not_in_portfolio(
    ticker: str,
    portfolio_data: dict,
    market_reader: MarketPriceReader,
) -> str:
    """
    Format info for a ticker not currently in portfolio.
    Shows current price and target weight.

    Args:
        ticker: Stock ticker symbol
        portfolio_data: Full portfolio data from get_portfolio_data()

    Returns:
        Formatted string with ticker info
    """
    targets = portfolio_data.get("targets", {})
    tgt_weight = targets.get(ticker, 0) * 100

    cur_price = market_reader.get_current_price(ticker)

    if cur_price <= 0:
        cur_price = market_reader.fetch_price(ticker)

    lines = [
        f"📊 <b>{ticker}</b>",
        "",
        "<i>Not in current portfolio</i>",
        "",
    ]

    if cur_price > 0:
        lines.append(f"<b>Cur Price:</b> ${cur_price:,.2f}")
    else:
        lines.append("<b>Cur Price:</b> <i>N/A</i>")

    lines.extend(
        [
            "",
            f"<b>Tgt Weight:</b> {tgt_weight:.2f}%",
            "",
            "<i>Select another ticker or /cancel to exit</i>",
        ]
    )

    return "\n".join(lines)


def format_placed_orders(
    df, num_us: int, num_kr: int, num_toss: int | None = None
) -> str:
    """Format open orders for Telegram message."""
    if df.empty:
        return "📋 <b>Open Orders</b>\n\nNo open orders."

    def as_float(value, default=0.0):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return default
        return default if number != number else number

    first_value = first_present_value
    format_quantity = format_order_quantity
    toss_order_label = toss_order_label_from_row

    def row_to_order(row):
        market = row.get("_market", "US")
        row_lower = {k.lower(): v for k, v in row.items()}

        pdno = first_value(
            row_lower.get("pdno"),
            row_lower.get("stck_shrn_iscd"),
            row_lower.get("symbol"),
            "Unknown",
        )

        broker = "Toss" if market == "TOSS" else "KIS"

        if market == "KR":
            is_buy = row_lower.get("sll_buy_dvsn_cd") == "02"
            side = "Buy" if is_buy else "Sell"
            order_type = "매수" if is_buy else "매도"
            price = f"₩{int(float(row_lower.get('ord_unpr', '0'))):,}"
            qty = str(row_lower.get("psbl_qty", 0))
        elif market == "TOSS":
            side_value = str(row_lower.get("side", "")).upper()
            side = "Buy" if side_value == "BUY" else "Sell"
            order_type = toss_order_label(row_lower)
            if order_type == "MARKET":
                order_type = ""
            p_val = row_lower.get("price")
            p_float = as_float(p_val)
            if p_float > 0:
                currency = (
                    "₩"
                    if is_kr_asset(
                        ticker=pdno,
                        currency=row_lower.get("currency"),
                        market=row_lower.get("market"),
                    )
                    else "$"
                )
                price = (
                    f"{currency}{p_float:,.0f}"
                    if currency == "₩"
                    else f"{currency}{p_float:,.2f}"
                )
            else:
                price = "Market"
            q_val = first_value(
                row_lower.get("remainingquantity"),
                row_lower.get("remaining_quantity"),
                row_lower.get("quantity"),
                row_lower.get("orderquantity"),
                0,
            )
            qty = format_quantity(q_val)
        else:
            is_buy = row_lower.get("sll_buy_dvsn_cd") == "02"
            side_text = str(
                row_lower.get("sll_buy_dvsn_cd_name", row_lower.get("sll_buy_dvsn_name", ""))
            ).strip()
            order_type = "LOC" if "LOC" in side_text.upper() else ""
            side = "Buy" if is_buy else "Sell"
            p_val = row_lower.get(
                "ft_ord_unpr3",
                row_lower.get(
                    "ft_ord_unpr4",
                    row_lower.get("ovrs_ord_unpr", row_lower.get("ord_unpr", "0")),
                ),
            )
            price = f"${float(p_val):,.2f}" if float(p_val) > 0 else "Market"
            q_val = row_lower.get(
                "nccs_qty", row_lower.get("ft_ord_qty4", row_lower.get("ord_qty", 0))
            )
            qty = str(int(float(q_val)))

        return {
            "broker": broker,
            "ticker": pdno,
            "side": side,
            "order_type": order_type,
            "price": price,
            "qty": qty,
        }

    def append_grouped_orders(lines, grouped):
        for idx, (ticker, group) in enumerate(grouped.items()):
            if idx > 0:
                lines.append("")

            lines.append(f"<b>{ticker}</b>")

            for side, emoji in (("Sell", "🔴"), ("Buy", "🟢")):
                side_orders = group[side]
                if not side_orders:
                    continue

                lines.append(f"{emoji} <b>{side}</b>")
                label_width = max(len(order["order_type"]) for order in side_orders)
                for order in side_orders:
                    if order["order_type"]:
                        label = order["order_type"].ljust(label_width)
                        lines.append(f"  {label}  {order['qty']} @ {order['price']}")
                    else:
                        lines.append(f"  {order['qty']} @ {order['price']}")

    def grouped_by_ticker(orders_for_broker):
        grouped: dict[str, Any] = {}
        for order in orders_for_broker:
            grouped.setdefault(
                order["ticker"],
                {"Buy": [], "Sell": []},
            )[order["side"]].append(order)
        return grouped

    orders = [row_to_order(row) for _, row in df.iterrows()]

    counts = f"US: {num_us} / KR: {num_kr}"
    if num_toss is not None:
        counts = f"{counts} / Toss: {num_toss}"
    lines = [
        f"📋 <b>Open Orders</b> ({counts})",
        "",
    ]

    if num_toss is None:
        append_grouped_orders(lines, grouped_by_ticker(orders))
    else:
        first_section = True
        for broker in ("KIS", "Toss"):
            broker_orders = [order for order in orders if order["broker"] == broker]
            if not broker_orders:
                continue
            if not first_section:
                lines.append("")
            lines.append(f"<b>{broker}</b>")
            lines.append("")
            append_grouped_orders(lines, grouped_by_ticker(broker_orders))
            first_section = False

    return "\n".join(lines)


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


def format_gsheet_cache_refresh_result(result: dict[str, Any]) -> str:
    """Render the result of refreshing the bot's cached Google Sheets snapshot."""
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
