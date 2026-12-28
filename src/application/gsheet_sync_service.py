"""Application use case for previewing and applying Toss-to-GSheet updates."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from domain.portfolio.gsheet_sync import (
    GsheetSyncPlan,
    SheetRowRecord,
    build_cell_updates,
    build_toss_sync_plan,
)
from domain.portfolio.scope import TOSS_ACCOUNT_NAME


@dataclass(frozen=True)
class GsheetSyncPreviewResult:
    """Outcome of comparing live Toss balances against Google Sheets."""

    success: bool
    plan: GsheetSyncPlan | None = None
    error: str | None = None


@dataclass(frozen=True)
class GsheetSyncApplyResult:
    """Outcome of writing a previewed Toss sync plan to Google Sheets."""

    success: bool
    updated_rows: int = 0
    cache_refreshed: bool = False
    cache_error: str | None = None
    error: str | None = None


class GsheetSyncService:
    """Preview and apply explicit Toss account updates to Google Sheets."""

    def __init__(
        self,
        *,
        fetch_toss: Callable[[], tuple[dict[str, Any], str | None]],
        fetch_sheet_rows: Callable[[], tuple[list[SheetRowRecord], str | None]],
        apply_sheet_updates: Callable[[dict[str, list[dict[str, Any]]]], int],
        refresh_gsheet_cache: Callable[[], dict[str, Any]],
        account_name: str = TOSS_ACCOUNT_NAME,
    ) -> None:
        self._fetch_toss = fetch_toss
        self._fetch_sheet_rows = fetch_sheet_rows
        self._apply_sheet_updates = apply_sheet_updates
        self._refresh_gsheet_cache = refresh_gsheet_cache
        self._account_name = account_name

    def preview_toss_sync(self) -> GsheetSyncPreviewResult:
        """Fetch live Toss data and current sheet rows, returning a dry-run plan."""
        try:
            toss_data, toss_error = self._fetch_toss()
        except Exception as exc:
            logging.error("[GSheetSync] Toss fetch failed: %s", exc)
            return GsheetSyncPreviewResult(
                success=False,
                error=f"Toss API fetch failed: {exc}",
            )

        if toss_error:
            return GsheetSyncPreviewResult(
                success=False,
                error=f"Toss API fetch failed: {toss_error}",
            )

        try:
            sheet_rows, sheet_error = self._fetch_sheet_rows()
        except Exception as exc:
            logging.error("[GSheetSync] GSheet fetch failed: %s", exc)
            return GsheetSyncPreviewResult(
                success=False,
                error=f"Google Sheets fetch failed: {exc}",
            )

        if sheet_error:
            return GsheetSyncPreviewResult(
                success=False,
                error=f"Google Sheets fetch failed: {sheet_error}",
            )

        try:
            plan = build_toss_sync_plan(
                sheet_rows,
                toss_data,
                account_name=self._account_name,
            )
        except Exception as exc:
            logging.error("[GSheetSync] Sync plan calculation failed: %s", exc)
            return GsheetSyncPreviewResult(
                success=False,
                error=f"Sync plan calculation failed: {exc}",
            )

        return GsheetSyncPreviewResult(success=True, plan=plan)

    def apply_toss_sync(self, plan: GsheetSyncPlan) -> GsheetSyncApplyResult:
        """Apply a previously previewed plan and refresh the local GSheet cache."""
        if not plan.has_changes:
            return GsheetSyncApplyResult(
                success=True,
                updated_rows=0,
                cache_refreshed=False,
            )

        try:
            updates_by_sheet = build_cell_updates(plan)
            updated_rows = self._apply_sheet_updates(updates_by_sheet)
        except Exception as exc:
            logging.error("[GSheetSync] GSheet update failed: %s", exc)
            return GsheetSyncApplyResult(
                success=False,
                error=f"Google Sheets update failed: {exc}",
            )

        try:
            cache_result = self._refresh_gsheet_cache()
            cache_ok = bool(cache_result.get("success", False))
            cache_error = cache_result.get("error")
        except Exception as exc:
            logging.warning("[GSheetSync] Cache refresh after sync failed: %s", exc)
            cache_ok = False
            cache_error = str(exc)

        return GsheetSyncApplyResult(
            success=True,
            updated_rows=updated_rows,
            cache_refreshed=cache_ok,
            cache_error=cache_error,
        )
