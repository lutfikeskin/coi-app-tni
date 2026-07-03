"""Background scheduler for Bitrix premium auto-sync."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

from core.database import get_session
from core.platform.bitrix_config import resolve_bitrix_webhook_url

if TYPE_CHECKING:
    from core.platform.runtime import AppRuntime
    from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER_STARTED = False


def start_bitrix_scheduler(app_runtime: "AppRuntime", db_engine: "Engine") -> None:
    """Start a daemon thread that periodically runs Bitrix premium sync."""
    global _SCHEDULER_STARTED

    settings = app_runtime.settings
    webhook_url = resolve_bitrix_webhook_url(settings)
    if not settings.bitrix_auto_sync or not webhook_url:
        return

    with _SCHEDULER_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True

    interval_seconds = max(1, settings.bitrix_sync_interval_hours) * 3600

    def _loop() -> None:
        while True:
            try:
                _run_sync_cycle(app_runtime, db_engine)
            except Exception:
                logger.exception("Bitrix scheduled sync failed")
            time.sleep(interval_seconds)

    thread = threading.Thread(target=_loop, name="bitrix-premium-sync", daemon=True)
    thread.start()
    logger.info(
        "Bitrix auto-sync scheduler started (interval=%sh)",
        settings.bitrix_sync_interval_hours,
    )


def run_bitrix_sync_once(app_runtime: "AppRuntime", db_engine: "Engine"):
    """Run one Bitrix sync cycle (used by scheduler and manual Sync now)."""
    return _run_sync_cycle(app_runtime, db_engine)


def _run_sync_cycle(app_runtime: "AppRuntime", db_engine: "Engine"):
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
        return sync_service.run_sync(client)
    finally:
        session.close()
