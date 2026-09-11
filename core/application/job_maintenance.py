"""Periodic job/outbox reconciliation and artifact expiry cleanup."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable

from core.application.artifact_storage import ArtifactNotFoundError, ArtifactStore
from core.application.dto.operations import MaintenanceCounters
from core.application.job_dispatch import JobDispatcher
from core.application.job_operations import JobOperationsService
from core.database import Artifact, Job
from core.platform.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


class JobMaintenanceService:
    """Framework-neutral reconcile/cleanup sweeps for durable operations."""

    def __init__(
        self,
        engine,
        artifact_store: ArtifactStore,
        *,
        job_dispatcher: JobDispatcher | None = None,
        now: Callable[[], datetime] = datetime.utcnow,
        republish_after_seconds: int = 300,
    ) -> None:
        self.engine = engine
        self.artifact_store = artifact_store
        self._job_dispatcher = job_dispatcher
        self._now = now
        self.republish_after_seconds = max(1, int(republish_after_seconds))

    def reconcile(
        self,
        *,
        outbox_limit: int = 50,
        republish_limit: int = 50,
    ) -> MaintenanceCounters:
        """Reset stuck outbox rows, reclaim stale leases, and publish pending work."""

        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session, now=self._now)
            reset = operations.reset_dispatched_outbox_for_stale_queued_jobs(
                older_than_seconds=self.republish_after_seconds,
                limit=republish_limit,
            )
            requeued = operations.requeue_stale_running_jobs()
            failed = operations.fail_exhausted_stale_leases()
            cancelled = operations.finalize_stale_cancelling_jobs()
            claimable = operations.list_claimable_outbox_job_uuids(limit=outbox_limit)
            uow.commit()
        counters = MaintenanceCounters(
            outbox_reset_for_republish=reset,
            jobs_requeued=requeued,
            jobs_failed_exhausted=failed + cancelled,
        )
        published = 0
        skipped = 0
        dispatcher = self._require_dispatcher()
        for job_uuid in claimable:
            try:
                if dispatcher.dispatch(job_uuid):
                    published += 1
                else:
                    skipped += 1
            except Exception:
                logger.exception("Failed to publish outbox for job_uuid=%s", job_uuid)
                skipped += 1
        return counters.merged(
            MaintenanceCounters(
                outbox_published=published,
                outbox_publish_skipped=skipped,
            )
        )

    def cleanup_expired_artifacts(self, *, limit: int = 100) -> MaintenanceCounters:
        """Expire overdue artifact metadata and delete durable bytes idempotently."""

        expired = 0
        deleted = 0
        errors = 0
        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session, now=self._now)
            candidates = operations.list_expired_artifacts(limit=limit)
            snapshots = [
                (
                    int(artifact.id),
                    str(artifact.storage_key),
                    str(artifact.status),
                )
                for artifact in candidates
            ]
            uow.commit()

        for artifact_id, storage_key, status in snapshots:
            if status != "expired":
                with UnitOfWork(self.engine) as uow:
                    operations = JobOperationsService(uow.session, now=self._now)
                    if operations.mark_artifact_expired(artifact_id):
                        expired += 1
                    uow.commit()

            try:
                self.artifact_store.delete(storage_key)
            except ArtifactNotFoundError:
                # Orphan metadata or prior successful delete — still mark deleted.
                pass
            except Exception:
                logger.exception(
                    "Artifact store delete failed for artifact_id=%s key=%s",
                    artifact_id,
                    storage_key,
                )
                errors += 1
                with UnitOfWork(self.engine) as uow:
                    operations = JobOperationsService(uow.session, now=self._now)
                    operations.record_artifact_delete_error(
                        artifact_id,
                        error_code="store_delete_failed",
                    )
                    uow.commit()
                continue

            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, now=self._now)
                if operations.mark_artifact_deleted(artifact_id):
                    deleted += 1
                    preview_job = uow.session.query(Job).join(Artifact, Artifact.job_id == Job.id).filter(
                        Artifact.id == artifact_id, Job.job_type == "coi.preview_pdf",
                    ).one_or_none()
                    if preview_job is not None:
                        uow.session.query(Artifact).filter_by(id=artifact_id).delete()
                        uow.session.delete(preview_job)
                uow.commit()

        return MaintenanceCounters(
            artifacts_expired=expired,
            artifacts_deleted=deleted,
            artifact_errors=errors,
        )

    def _require_dispatcher(self) -> JobDispatcher:
        if self._job_dispatcher is None:
            raise RuntimeError("JobMaintenanceService requires a JobDispatcher for reconcile.")
        return self._job_dispatcher
