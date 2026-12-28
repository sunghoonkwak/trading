# -*- coding: utf-8 -*-
"""
Portfolio Report Scheduler Adapter
Handles daily portfolio summary scheduling and report formatting (typically 7 AM).
"""
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Optional

from application.ports import PortfolioHistoryStore, PortfolioReader
from domain.portfolio.performance import (
    COMPARISON_PERIODS,
    PerformanceComparison,
    calculate_diff,
    compute_performance_comparison,
)


@dataclass(frozen=True)
class SchedulerReportDependencies:
    history_store: PortfolioHistoryStore
    default_exchange_rate: float
    get_fear_and_greed: Callable[[], float]


def format_performance_comparison(comparison: PerformanceComparison) -> str:
    """Format multi-period equity deltas and top movers into Telegram HTML."""
    if not comparison.periods and not comparison.top_movers:
        return ""

    lines = ["", "📊 <b>Performance Insight</b>"]

    for period in comparison.periods:
        emoji_krw = "🔺" if period.pct_krw > 0 else "🔻" if period.pct_krw < 0 else "➖"
        emoji_usd = "🔺" if period.pct_usd > 0 else "🔻" if period.pct_usd < 0 else "➖"

        str_krw_diff = f"{period.diff_krw / 1000:+,.0f} k"
        str_krw_pct = f"{period.pct_krw:+.2f}%"
        str_usd_diff = f"{period.diff_usd:+,.0f}"
        str_usd_pct = f"{period.pct_usd:+.2f}%"

        line_krw = f"🇰🇷 {emoji_krw} {str_krw_diff:>10}, {str_krw_pct:>7}"
        line_usd = f"🇺🇸 {emoji_usd} {str_usd_diff:>10}, {str_usd_pct:>7}"
        lines.append(f"<b>📅 {period.label}</b>\n<code>{line_krw}\n{line_usd}</code>")

    if comparison.top_movers:
        lines.append("")
        lines.append("🚀 <b>Top Movers</b>")
        for mover in comparison.top_movers:
            icon = "🔥" if mover.change_pct > 0 else "💧"
            lines.append(f"{icon} <b>{mover.name}</b>: {mover.change_pct:+.1f}%")

    return "\n".join(lines)


def get_comparison_stats(
    current_data: dict[str, Any],
    history_files: list[str],
    current_file_path: str,
    default_exchange_rate: float,
    *,
    load_snapshot: Callable[[str], Optional[dict[str, Any]]],
) -> str:
    """Build formatted performance comparison text against stored snapshots."""
    past_files = [path for path in history_files if path != current_file_path]
    if not past_files:
        return ""

    period_snapshots: list[tuple[str, dict[str, Any]]] = []
    for label, idx in COMPARISON_PERIODS:
        if abs(idx) <= len(past_files):
            past_data = load_snapshot(past_files[idx])
            if past_data is not None:
                period_snapshots.append((label, past_data))

    yesterday_data = load_snapshot(past_files[-1])
    comparison = compute_performance_comparison(
        current_data,
        period_snapshots,
        yesterday_data,
        default_exchange_rate=default_exchange_rate,
    )
    return format_performance_comparison(comparison)


class SchedulerPortfolioRunner:
    """Factory-owned daily portfolio report job."""

    def __init__(
        self,
        notify: Callable[[str], None],
        dependencies: SchedulerReportDependencies,
        format_portfolio_summary: Callable[[dict, Callable[[], float]], str],
    ) -> None:
        self._notify = notify
        self._dependencies = dependencies
        self._format_portfolio_summary = format_portfolio_summary
        dependencies.history_store.ensure_dir()

    def run_daily_portfolio_report(self, portfolio_reader: PortfolioReader) -> None:
        run_daily_portfolio_report(
            portfolio_reader,
            self._notify,
            self._dependencies,
            self._format_portfolio_summary,
        )


def run_daily_portfolio_report(
    portfolio_reader: PortfolioReader,
    notify: Callable[[str], None],
    dependencies: SchedulerReportDependencies,
    format_portfolio_summary: Callable[[dict, Callable[[], float]], str],
):
    """
    Execute daily portfolio reporting routine (typically scheduled for morning).
    - Tue-Sat: Collect Data (Save JSON) + Send Notification.
    - Mon: Load Friday's data (no fetch) + Resend report for week-start review.
    - Sun: Skip.
    """
    now = datetime.now()
    weekday = now.weekday()  # Mon=0, Sun=6

    if weekday == 6:
        logging.info("[Scheduler] Sunday - Skipping daily job.")
        return

    logging.info(f"[Scheduler] Starting daily job. Weekday: {weekday}")
    store = dependencies.history_store

    portfolio_data = None
    current_file_path = None

    if weekday == 0:
        history_files = store.list_snapshot_files()
        if history_files:
            latest_file = history_files[-1]
            portfolio_data = store.load_snapshot(latest_file)
            if portfolio_data is None:
                notify("⚠️ Monday report failed: Could not load Friday's data")
                return
            current_file_path = latest_file
            logging.info(f"[Scheduler] Monday - Loaded Friday's data from {latest_file}")
        else:
            logging.warning("[Scheduler] Monday - No history files found")
            notify("⚠️ Monday report: No historical data available")
            return
    else:
        yesterday = now - timedelta(days=1)
        date_str = yesterday.strftime("%Y%m%d")
        current_file_path = store.snapshot_path(date_str)

        if store.snapshot_exists(current_file_path):
            portfolio_data = store.load_snapshot(current_file_path)
            if portfolio_data is not None:
                logging.info(
                    f"[Scheduler] Loaded existing portfolio data from {current_file_path}"
                )

        if portfolio_data is None:
            try:
                portfolio_data = portfolio_reader.get_portfolio_data()
            except Exception as exc:
                if "Timeout" in str(exc):
                    error_msg = f"⚠️ [네트워크 타임아웃] KIS API 무응답 (Portfolio Data): {exc}"
                else:
                    error_msg = f"[Scheduler] Failed to get portfolio: {exc}"
                logging.error(error_msg)
                notify(error_msg)
                return

            try:
                store.save_snapshot(current_file_path, portfolio_data)
                logging.info(f"[Scheduler] Saved portfolio data to {current_file_path}")
            except Exception as exc:
                logging.error(f"[Scheduler] Failed to save file: {exc}")

    if portfolio_data and current_file_path:
        try:
            summary_text = format_portfolio_summary(
                portfolio_data, dependencies.get_fear_and_greed
            )

            history_files = store.list_snapshot_files()
            comparison_text = get_comparison_stats(
                portfolio_data,
                history_files,
                current_file_path,
                dependencies.default_exchange_rate,
                load_snapshot=store.load_snapshot,
            )

            final_message = f"{summary_text}\n{comparison_text}"
            date_str = (
                store.extract_date(current_file_path)
                or datetime.now().strftime("%Y%m%d")
            )
            store.save_report(date_str, final_message)

            notify(final_message)
            logging.info("[Scheduler] Notification sent and report backed up.")

        except Exception as exc:
            logging.error(f"[Scheduler] Notification failed: {exc}")
            notify(f"⚠️ Scheduler Error: {exc}")


__all__ = [
    "SchedulerPortfolioRunner",
    "SchedulerReportDependencies",
    "calculate_diff",
    "format_performance_comparison",
    "get_comparison_stats",
    "run_daily_portfolio_report",
]
