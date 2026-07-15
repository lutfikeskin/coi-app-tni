"""Celery application for UUID-only durable job dispatch."""

from __future__ import annotations

import os

from celery import Celery


def _broker_url() -> str:
    return (os.environ.get("REDIS_URL") or "redis://127.0.0.1:6379/0").strip()


celery_app = Celery("coi_jobs", broker=_broker_url(), backend=_broker_url())
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
)
celery_app.autodiscover_tasks(["worker"])
