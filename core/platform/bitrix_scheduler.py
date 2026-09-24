"""Run one Bitrix premium sync cycle for the manual Sync now action."""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.database import get_session
from core.platform.bitrix_config import resolve_bitrix_webhook_url

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from core.platform.runtime import AppRuntime


def run_bitrix_sync_once(app_runtime: AppRuntime, db_engine: Engine):
    """Run one Bitrix sync cycle."""
    return _run_sync_cycle(app_runtime, db_engine)


def _run_sync_cycle(app_runtime: AppRuntime, db_engine: Engine):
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
