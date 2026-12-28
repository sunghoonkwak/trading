# -*- coding: utf-8 -*-
"""Filesystem persistence adapter for daily portfolio snapshots and reports."""

from __future__ import annotations

import glob
import json
import logging
import os
import re
from typing import Any, Optional

_SNAPSHOT_DATE_RE = re.compile(r"portfolio_(\d{8})\.json")


class FilePortfolioHistoryStore:
    """Store and load daily portfolio JSON snapshots and archived text reports."""

    def __init__(self, history_dir: str) -> None:
        self.history_dir = history_dir

    def ensure_dir(self) -> None:
        os.makedirs(self.history_dir, exist_ok=True)

    def list_snapshot_files(self) -> list[str]:
        pattern = os.path.join(self.history_dir, "portfolio_*.json")
        files = glob.glob(pattern)
        files.sort()
        return files

    def snapshot_path(self, date_str: str) -> str:
        return os.path.join(self.history_dir, f"portfolio_{date_str}.json")

    def snapshot_exists(self, path: str) -> bool:
        return os.path.exists(path)

    def load_snapshot(self, path: str) -> Optional[dict[str, Any]]:
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as file:
                return json.load(file)
        except Exception as exc:
            logging.error("[PortfolioHistory] Failed to load %s: %s", path, exc)
            return None

    def save_snapshot(self, path: str, data: dict[str, Any]) -> None:
        self.ensure_dir()
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)

    def save_report(self, date_str: str, content: str) -> str:
        self.ensure_dir()
        report_file = os.path.join(self.history_dir, f"report_{date_str}.txt")
        with open(report_file, "w", encoding="utf-8") as file:
            file.write(content)
        return report_file

    @staticmethod
    def extract_date(snapshot_path: str) -> Optional[str]:
        match = _SNAPSHOT_DATE_RE.search(snapshot_path)
        return match.group(1) if match else None
