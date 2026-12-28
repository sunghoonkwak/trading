# -*- coding: utf-8 -*-
"""Telegram /daily_report command adapter."""

import glob
import logging
import os
import re
from datetime import datetime
from functools import partial
from html import escape
from typing import Optional

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from .utils import wrap_reply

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
    """Command handler for /daily_report [YYYYMMDD]."""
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
        except Exception as exc:
            logging.error("[TG] Failed to find latest report: %s", exc)

    if not target_date:
        await wrap_reply(update, "⚠️ No reports found or invalid date.", parse_mode="HTML")
        return

    try:
        report_path = _resolve_report_path(history_dir, target_date)

        if not os.path.isfile(report_path):
            await wrap_reply(update, f"⚠️ Report not found for {target_date}", parse_mode="HTML")
            return

        with open(report_path, "r", encoding="utf-8") as file:
            content = file.read()

        header = f"📄 <b>Daily Report Archive ({target_date})</b>\n\n"
        await wrap_reply(update, header + content, parse_mode="HTML")

    except Exception as exc:
        logging.error("[TG] Error reading daily report for %s: %s", target_date, exc)
        await wrap_reply(update, "⚠️ Error reading report.", parse_mode="HTML")


def register_daily_report_handler(
    app: Application,
    *,
    history_dir: Optional[str] = None,
) -> None:
    """Register the /daily_report command handler."""
    app.add_handler(
        CommandHandler(
            "daily_report",
            partial(cmd_daily_report, history_dir=history_dir),
        )
    )
