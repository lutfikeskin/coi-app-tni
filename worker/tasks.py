"""Celery tasks that execute durable jobs by UUID only."""

from __future__ import annotations

import logging

from worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="ops.operational_smoke", max_retries=0)
def operational_smoke() -> bool:
    """Return a content-free success marker for dependency smoke checks."""

    return True


@celery_app.task(name="jobs.execute", bind=True, max_retries=0)
def execute_job(self, job_uuid: str) -> bool:
    """Reload PostgreSQL/SQLite truth through AppRuntime and execute one job."""

    from core.platform.runtime import AppRuntime

    if not isinstance(job_uuid, str) or not job_uuid.strip():
        raise ValueError("job_uuid is required.")
    runtime = AppRuntime()
    try:
        return bool(runtime.routed_job_executor().execute(job_uuid.strip()))
    finally:
        runtime.engine.dispose()


@celery_app.task(name="jobs.reconcile", bind=True, max_retries=0)
def reconcile_durable_jobs(self) -> dict[str, int]:
    """Publish pending outbox rows and reclaim stale job leases."""

    from core.platform.runtime import AppRuntime

    runtime = AppRuntime()
    try:
        counters = runtime.job_maintenance().reconcile()
        payload = {
            "outbox_published": counters.outbox_published,
            "outbox_publish_skipped": counters.outbox_publish_skipped,
            "outbox_reset_for_republish": counters.outbox_reset_for_republish,
            "jobs_requeued": counters.jobs_requeued,
            "jobs_failed_exhausted": counters.jobs_failed_exhausted,
        }
        logger.info("jobs.reconcile %s", payload)
        return payload
    finally:
        runtime.engine.dispose()


@celery_app.task(name="jobs.cleanup_artifacts", bind=True, max_retries=0)
def cleanup_expired_artifacts(self) -> dict[str, int]:
    """Expire overdue artifacts and delete store bytes idempotently."""

    from core.platform.runtime import AppRuntime

    runtime = AppRuntime()
    try:
        counters = runtime.job_maintenance().cleanup_expired_artifacts()
        payload = {
            "artifacts_expired": counters.artifacts_expired,
            "artifacts_deleted": counters.artifacts_deleted,
            "artifact_errors": counters.artifact_errors,
        }
        logger.info("jobs.cleanup_artifacts %s", payload)
        return payload
    finally:
        runtime.engine.dispose()
