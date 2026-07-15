"""Display models for the admin Bitrix premiums sync workspace."""

from __future__ import annotations

from dataclasses import dataclass

from core.application.bitrix_sync import BitrixSyncResult, SyncRunSummary
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from core.platform.config import RuntimeSettings

SYNC_ACTION = "/admin/bitrix-premiums/sync"


@dataclass(frozen=True)
class BitrixSyncStatusView:
    auto_sync_enabled: bool
    interval_hours: int
    webhook_configured: bool
    sync_running: bool
    status: str
    started_at: str
    finished_at: str
    fetched: str
    updated: str
    skipped_protected: str
    protected_mismatch: str
    failed: str
    sync_action: str
    notice: str | None = None
    notice_tone: str = "neutral"


def present_bitrix_sync_status(
    settings: RuntimeSettings,
    summary: SyncRunSummary,
    *,
    sync_running: bool = False,
    notice: str | None = None,
    notice_tone: str = "neutral",
) -> BitrixSyncStatusView:
    display = summary.as_display()
    return BitrixSyncStatusView(
        auto_sync_enabled=bool(settings.bitrix_auto_sync),
        interval_hours=int(settings.bitrix_sync_interval_hours),
        webhook_configured=bool(resolve_bitrix_webhook_url(settings)),
        sync_running=sync_running,
        status=display["status"],
        started_at=display["started_at"],
        finished_at=display["finished_at"],
        fetched=display["fetched"],
        updated=display["updated"],
        skipped_protected=display["skipped_protected"],
        protected_mismatch=display["protected_mismatch"],
        failed=display["failed"],
        sync_action=SYNC_ACTION,
        notice=notice,
        notice_tone=notice_tone,
    )


def format_sync_result_notice(result: BitrixSyncResult) -> str:
    return (
        f"Sync {result.status}: fetched={result.fetched:,}, updated={result.updated:,}, "
        f"skipped_protected={result.skipped_protected:,}, "
        f"protected_mismatch={result.protected_mismatch:,}, "
        f"metadata_updated={result.metadata_updated:,}, failed={result.failed:,}."
    )
