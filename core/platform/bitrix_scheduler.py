"""Run Bitrix premium syncs: Sync now, the worker's schedule, and after a save."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING

from core.database import get_session
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from core.premium_metadata import utcnow

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from core.application.bitrix_sync import BitrixSyncResult
    from core.platform.runtime import AppRuntime

logger = logging.getLogger(__name__)

# Saves close together share one changed-only sync (see run_changed_sync).
AFTER_SAVE_DELAY_SECONDS = 60


def run_bitrix_sync_once(app_runtime: AppRuntime, db_engine: Engine) -> BitrixSyncResult | None:
    """Run one full Bitrix sync (Sync now, and the nightly schedule)."""
    return _run_sync_cycle(app_runtime, db_engine, changed=False)


def run_bitrix_changed_sync(
    app_runtime: AppRuntime,
    db_engine: Engine,
    *,
    requested_at: datetime | None = None,
) -> BitrixSyncResult | None:
    """Run one changed-only Bitrix sync (hourly, and after a reviewed save)."""
    return _run_sync_cycle(app_runtime, db_engine, changed=True, requested_at=requested_at)


def _run_sync_cycle(
    app_runtime: AppRuntime,
    db_engine: Engine,
    *,
    changed: bool,
    requested_at: datetime | None = None,
) -> BitrixSyncResult | None:
    webhook_url = resolve_bitrix_webhook_url(app_runtime.settings)
    if not webhook_url:
        return None
    client = app_runtime.bitrix_client()
    session = get_session(db_engine)
    try:
        sync_service = app_runtime.bitrix_sync(
            session,
            interval_hours=app_runtime.settings.bitrix_sync_interval_hours,
        )
        sync_service.reconcile_stale_runs()
        if changed:
            return sync_service.run_changed_sync(client, requested_at=requested_at)
        return sync_service.run_sync(client)
    finally:
        session.close()


def queue_changed_sync_after_save(app_runtime: AppRuntime) -> bool:
    """Ask the worker for a changed-only sync in about a minute. Best effort.

    Only when jobs go to Celery and Bitrix is connected; the hourly sync
    catches anything this misses.
    """
    from core.application.job_dispatch import CeleryJobDispatcher

    if not resolve_bitrix_webhook_url(app_runtime.settings):
        return False
    if not isinstance(app_runtime.job_dispatcher(), CeleryJobDispatcher):
        return False
    try:
        from worker.tasks import sync_bitrix_changed

        sync_bitrix_changed.apply_async(
            kwargs={"requested_at": utcnow().isoformat(timespec="seconds")},
            countdown=AFTER_SAVE_DELAY_SECONDS,
            retry=False,
        )
    except Exception as exc:
        logger.warning("Bitrix sync after save not queued: %s", type(exc).__name__)
        return False
    return True
