"""Celery tasks that execute durable jobs by UUID only."""

from __future__ import annotations

from worker.celery_app import celery_app


@celery_app.task(name="jobs.execute", bind=True, max_retries=0)
def execute_job(self, job_uuid: str) -> bool:
    """Reload PostgreSQL/SQLite truth through AppRuntime and execute one job."""

    from core.platform.runtime import AppRuntime

    if not isinstance(job_uuid, str) or not job_uuid.strip():
        raise ValueError("job_uuid is required.")
    runtime = AppRuntime()
    try:
        return bool(runtime.report_job_executor().execute(job_uuid.strip()))
    finally:
        runtime.engine.dispose()
