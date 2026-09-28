"""Celery application for UUID-only durable job dispatch and maintenance."""

from __future__ import annotations

import os
import ssl
from urllib.parse import urlsplit

from celery import Celery
from celery.signals import after_setup_logger, after_setup_task_logger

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


def _beat_schedule() -> dict[str, dict[str, object]]:
    reconcile_seconds = _positive_int("WEB_JOB_RECONCILE_INTERVAL_SECONDS", 120)
    cleanup_seconds = _positive_int("WEB_JOB_CLEANUP_INTERVAL_SECONDS", 300)
    return {
        "reconcile-durable-jobs": {
            "task": "jobs.reconcile",
            "schedule": float(reconcile_seconds),
        },
        "cleanup-expired-artifacts": {
            "task": "jobs.cleanup_artifacts",
            "schedule": float(cleanup_seconds),
        },
    }


celery_app = Celery("coi_jobs", broker=_broker_url(), backend=_broker_url())
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    worker_concurrency=_positive_int("CELERY_WORKER_CONCURRENCY", 2),
    # Recycle occasionally for leak isolation; avoid 1 (cold-import every task).
    worker_max_tasks_per_child=_positive_int("CELERY_MAX_TASKS_PER_CHILD", 100),
    broker_connection_retry_on_startup=True,
    # Let loguru write to the real stdout/stderr. With redirection on, Celery
    # re-logged every loguru line at WARNING.
    worker_redirect_stdouts=False,
    beat_schedule=_beat_schedule(),
    **_redis_ssl_options(_broker_url()),
)
celery_app.autodiscover_tasks(["worker"])


@after_setup_logger.connect
@after_setup_task_logger.connect
def _route_log_streams(logger, *args, **kwargs):
    route_stream_handlers(logger)
