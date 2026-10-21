"""Celery application for UUID-only durable job dispatch and maintenance."""

from __future__ import annotations

import os
import ssl
from urllib.parse import urlsplit

from celery import Celery
from celery.schedules import crontab
from celery.signals import after_setup_logger, after_setup_task_logger

from core.application.job_operations import DEFAULT_JOB_LEASE_SECONDS
from core.business_time import EASTERN
from core.platform.log_streams import route_stream_handlers
from core.platform.production import validate_production_environment


def _broker_url() -> str:
    validate_production_environment()
    return (os.environ.get("REDIS_URL") or "redis://127.0.0.1:6379/0").strip()


def _redis_ssl_options(url: str) -> dict[str, dict[str, int]]:
    """Celery/Kombu need explicit TLS settings for rediss:// URLs.

    Certificate verification is required; a URL query parameter
    (``?ssl_cert_reqs=...``) still overrides these defaults for the backend.
    Plain redis:// URLs (private network only in production) get no TLS
    settings, because Kombu would otherwise force TLS onto them.
    """
    if urlsplit(url).scheme != "rediss":
        return {}
    tls = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
    return {"broker_use_ssl": dict(tls), "redis_backend_use_ssl": dict(tls)}


def _positive_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _task_time_limits() -> tuple[int, int]:
    """Return (soft, hard) task limits nested inside the durable job lease.

    Provider timeout < soft limit < hard limit < job lease, so a runaway task is
    interrupted (soft), then killed (hard), before maintenance can hand its job
    to a second worker.
    """
    soft = _positive_int("CELERY_TASK_SOFT_TIME_LIMIT", 600)
    hard = _positive_int("CELERY_TASK_TIME_LIMIT", 660)
    if hard <= soft:
        hard = soft + 60
    if hard >= DEFAULT_JOB_LEASE_SECONDS:
        raise RuntimeError(
            "CELERY_TASK_TIME_LIMIT must stay below the durable job lease "
            f"({DEFAULT_JOB_LEASE_SECONDS}s) so expired leases are never live work."
        )
    return soft, hard


def _hour(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if 0 <= value <= 23 else default


def _beat_schedule() -> dict[str, dict[str, object]]:
    reconcile_seconds = _positive_int("WEB_JOB_RECONCILE_INTERVAL_SECONDS", 120)
    cleanup_seconds = _positive_int("WEB_JOB_CLEANUP_INTERVAL_SECONDS", 300)
    bitrix_changed_minutes = _positive_int("BITRIX_CHANGED_SYNC_MINUTES", 60)
    bitrix_full_hour = _hour("BITRIX_FULL_SYNC_HOUR", 3)
    inbox_minutes = min(_positive_int("INBOX_TRIAGE_POLL_MINUTES", 5), 60)
    return {
        "reconcile-durable-jobs": {
            "task": "jobs.reconcile",
            "schedule": float(reconcile_seconds),
        },
        "cleanup-expired-artifacts": {
            "task": "jobs.cleanup_artifacts",
            "schedule": float(cleanup_seconds),
        },
        # Both do nothing without BITRIX_WEBHOOK_URL on the worker.
        "bitrix-sync-changed": {
            "task": "bitrix.sync_changed",
            "schedule": float(bitrix_changed_minutes * 60),
        },
        "bitrix-sync-full": {
            "task": "bitrix.sync_full",
            # Eastern time: the app's timezone below.
            "schedule": crontab(minute=15, hour=bitrix_full_hour),
        },
        # Does nothing unless INBOX_TRIAGE_ENABLED=true and the mailbox is connected.
        "inbox-triage-poll": {
            "task": "inbox.triage_poll",
            "schedule": float(inbox_minutes * 60),
        },
    }


_SOFT_TIME_LIMIT, _TIME_LIMIT = _task_time_limits()

celery_app = Celery("coi_jobs", broker=_broker_url(), backend=_broker_url())
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_track_started=True,
    task_acks_late=True,
    task_soft_time_limit=_SOFT_TIME_LIMIT,
    task_time_limit=_TIME_LIMIT,
    worker_prefetch_multiplier=1,
    worker_concurrency=_positive_int("CELERY_WORKER_CONCURRENCY", 2),
    # Recycle occasionally for leak isolation; avoid 1 (cold-import every task).
    worker_max_tasks_per_child=_positive_int("CELERY_MAX_TASKS_PER_CHILD", 100),
    broker_connection_retry_on_startup=True,
    # Let loguru write to the real stdout/stderr. With redirection on, Celery
    # re-logged every loguru line at WARNING.
    worker_redirect_stdouts=False,
    beat_schedule=_beat_schedule(),
    # Clock times in the schedule (crontab) are US Eastern; messages stay UTC.
    timezone=EASTERN.key,
    enable_utc=True,
    **_redis_ssl_options(_broker_url()),
)
celery_app.autodiscover_tasks(["worker"])


@after_setup_logger.connect
@after_setup_task_logger.connect
def _route_log_streams(logger, *args, **kwargs):
    route_stream_handlers(logger)
