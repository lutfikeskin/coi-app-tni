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
    """Expire overdue artifacts and delete store bytes idempotently.

    Also clears Gmail draft PDFs past ``COI_DRAFT_PDF_RETENTION_DAYS``, deletes
    draft operation rows past ``COI_DRAFT_OPERATION_RETENTION_DAYS``, and applies
    assistant retention (``AGENT_CONTENT_DAYS`` / ``AGENT_METADATA_DAYS``).
    """

    from core.platform.runtime import AppRuntime

    runtime = AppRuntime()
    try:
        counters = runtime.job_maintenance().cleanup_expired_artifacts()
        payload = {
            "artifacts_expired": counters.artifacts_expired,
            "artifacts_deleted": counters.artifacts_deleted,
            "artifact_errors": counters.artifact_errors,
            "coi_draft_pdfs_cleared": 0,
            "coi_draft_operations_deleted": 0,
            "coi_draft_purge_errors": 0,
            "extraction_cache_files_purged": 0,
            "extraction_cache_purge_errors": 0,
            "usage_reservations_expired": 0,
            "usage_reservation_errors": 0,
            "auth_attempts_deleted": 0,
            "auth_attempt_purge_errors": 0,
        }
        try:
            with runtime.unit_of_work() as uow:
                cleared, deleted = runtime.coi_draft_operations(uow.session).purge_expired()
            payload["coi_draft_pdfs_cleared"] = int(cleared or 0)
            payload["coi_draft_operations_deleted"] = int(deleted or 0)
        except Exception:
            # Artifact cleanup above already committed; report and retry next interval.
            logger.exception("jobs.cleanup_artifacts COI draft purge failed")
            payload["coi_draft_purge_errors"] = 1
        payload.update(_purge_assistant_data(runtime))
        payload.update(_purge_letter_previews(runtime))
        try:
            from modules.extraction.extraction_local_cache import ExtractionCache

            payload["extraction_cache_files_purged"] = int(ExtractionCache().purge_expired())
        except Exception:
            logger.exception("jobs.cleanup_artifacts extraction cache purge failed")
            payload["extraction_cache_purge_errors"] = 1
        try:
            with runtime.unit_of_work() as uow:
                expired = runtime.usage(uow.session).expire_stale_reservations()
            payload["usage_reservations_expired"] = int(expired or 0)
        except Exception:
            logger.exception("jobs.cleanup_artifacts usage reservation sweep failed")
            payload["usage_reservation_errors"] = 1
        try:
            with runtime.unit_of_work() as uow:
                deleted = runtime.web_auth_attempts(uow.session).purge_expired()
                uow.commit()
            payload["auth_attempts_deleted"] = int(deleted or 0)
        except Exception:
            logger.exception("jobs.cleanup_artifacts auth attempt purge failed")
            payload["auth_attempt_purge_errors"] = 1
        logger.info("jobs.cleanup_artifacts %s", payload)
        return payload
    finally:
        runtime.engine.dispose()


def _purge_letter_previews(runtime) -> dict[str, int]:
    """Remove cancellation and No Loss previews past their one-hour lifetime."""

    from core.application.letter_documents import LetterDocumentService

    try:
        with runtime.unit_of_work() as uow:
            deleted, errors = LetterDocumentService(
                uow.session, runtime.artifact_store()
            ).purge_expired()
            uow.commit()
    except Exception:
        logger.exception("jobs.cleanup_artifacts letter preview purge failed")
        return {"letter_previews_deleted": 0, "letter_preview_purge_errors": 1}
    return {"letter_previews_deleted": deleted, "letter_preview_purge_errors": errors}


def _purge_assistant_data(runtime) -> dict[str, int]:
    """Assistant retention runs even when the feature is off: stored chats still expire."""

    from core.application.agent.store import purge_agent_data

    try:
        with runtime.unit_of_work() as uow:
            counts = purge_agent_data(uow.session, runtime.agent_settings)
            uow.commit()
    except Exception:
        logger.exception("jobs.cleanup_artifacts assistant retention failed")
        return {"agent_purge_errors": 1}
    return {
        "agent_runs_interrupted": counts["runs_interrupted"],
        "agent_actions_expired": counts["actions_expired"],
        "agent_messages_erased": counts["messages_erased"],
        "agent_runs_erased": counts["runs_erased"],
        "agent_titles_erased": counts["titles_erased"],
        "agent_runs_deleted": counts["runs_deleted"],
        "agent_sessions_deleted": counts["sessions_deleted"],
        "agent_purge_errors": 0,
    }
