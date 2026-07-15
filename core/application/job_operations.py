"""Durable job, outbox, lease, and artifact metadata operations."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable
from uuid import UUID, uuid4

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from core.application.dto.operations import (
    ArtifactDescriptor,
    ArtifactPurpose,
    ArtifactStatus,
    JobClaim,
    JobSnapshot,
    JobStatus,
    OutboxEnvelope,
)
from core.audit import AuditActor, AuditService
from core.database import Artifact, Job, JobOutbox


class JobIdempotencyConflictError(ValueError):
    """An idempotency key was reused for different normalized input."""


class JobLeaseLostError(RuntimeError):
    """A worker attempted to mutate a job after losing its lease."""


class JobOperationsService:
    """Persistence mechanics for generic jobs without owning transaction commits."""

    def __init__(
        self,
        session,
        *,
        actor: AuditActor | None = None,
        now: Callable[[], datetime] = datetime.utcnow,
    ) -> None:
        self.session = session
        self.actor = actor
        self._now = now

    def create_with_outbox(
        self,
        *,
        job_type: str,
        request_json: dict[str, object],
        request_fingerprint: str,
        idempotency_key: str,
    ) -> tuple[Job, bool]:
        actor_user_id = self.actor.user_id if self.actor else None
        existing = (
            self.session.query(Job)
            .filter(
                Job.actor_user_id == actor_user_id,
                Job.idempotency_key == idempotency_key,
            )
            .one_or_none()
        )
        if existing is not None:
            if existing.request_fingerprint != request_fingerprint or existing.job_type != job_type:
                raise JobIdempotencyConflictError(
                    "The idempotency key was already used for different report options."
                )
            return existing, False

        now = self._now()
        job = Job(
            job_uuid=str(uuid4()),
            job_type=job_type,
            status=JobStatus.QUEUED.value,
            request_json=dict(request_json),
            request_fingerprint=request_fingerprint,
            idempotency_key=idempotency_key,
            actor_user_id=actor_user_id,
            available_at=now,
            created_at=now,
            updated_at=now,
            result_summary_json={},
        )
        self.session.add(job)
        try:
            self.session.flush()
        except IntegrityError:
            self.session.rollback()
            existing = (
                self.session.query(Job)
                .filter(
                    Job.actor_user_id == actor_user_id,
                    Job.idempotency_key == idempotency_key,
                )
                .one_or_none()
            )
            if existing is None:
                raise
            if existing.request_fingerprint != request_fingerprint or existing.job_type != job_type:
                raise JobIdempotencyConflictError(
                    "The idempotency key was already used for different report options."
                )
            return existing, False

        envelope = OutboxEnvelope(version=1, job_id=UUID(job.job_uuid))
        self.session.add(
            JobOutbox(
                message_uuid=str(uuid4()),
                job_id=job.id,
                topic="job.execute",
                payload_json=envelope.as_dict(),
                status="pending",
                available_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        AuditService(self.session).record(
            "database.report_job_requested",
            category="database",
            outcome="accepted",
            actor=self.actor,
            object_type="job",
            object_id=job.job_uuid,
            metadata={"job_type": job_type},
            commit=False,
        )
        return job, True

    def get(self, job_uuid: str) -> Job | None:
        return self.session.query(Job).filter(Job.job_uuid == job_uuid).one_or_none()

    def get_visible(self, job_uuid: str) -> Job | None:
        query = self.session.query(Job).filter(Job.job_uuid == job_uuid)
        if self.actor and self.actor.role not in {"admin", "system"}:
            query = query.filter(Job.actor_user_id == self.actor.user_id)
        return query.one_or_none()

    def claim(
        self,
        job_uuid: str,
        *,
        lease_owner: str,
        lease_seconds: int = 300,
    ) -> JobClaim | None:
        now = self._now()
        token = uuid4()
        expires_at = now + timedelta(seconds=lease_seconds)
        changed = (
            self.session.query(Job)
            .filter(
                Job.job_uuid == job_uuid,
                Job.available_at <= now,
                Job.attempt_count < Job.max_attempts,
                or_(
                    Job.status == JobStatus.QUEUED.value,
                    (
                        (Job.status == JobStatus.RUNNING.value)
                        & (Job.lease_expires_at.isnot(None))
                        & (Job.lease_expires_at <= now)
                    ),
                ),
            )
            .update(
                {
                    Job.status: JobStatus.RUNNING.value,
                    Job.lease_owner: lease_owner,
                    Job.lease_token: str(token),
                    Job.lease_expires_at: expires_at,
                    Job.heartbeat_at: now,
                    Job.started_at: now,
                    Job.updated_at: now,
                    Job.attempt_count: Job.attempt_count + 1,
                    Job.error_code: None,
                    Job.error_detail: None,
                },
                synchronize_session=False,
            )
        )
        if changed != 1:
            return None
        self.session.flush()
        job = self.get(job_uuid)
        if job is None:
            return None
        return JobClaim(
            job_id=UUID(job.job_uuid),
            lease_token=token,
            lease_owner=lease_owner,
            lease_expires_at=expires_at,
            attempt_count=int(job.attempt_count),
        )

    def claim_outbox(
        self,
        job_uuid: str,
        *,
        lease_owner: str,
        lease_seconds: int = 300,
        topic: str = "job.execute",
    ) -> JobOutbox | None:
        """Atomically claim a pending (or stale-dispatching) outbox row for one job."""

        now = self._now()
        token = uuid4()
        expires_at = now + timedelta(seconds=lease_seconds)
        message = (
            self.session.query(JobOutbox)
            .join(Job, Job.id == JobOutbox.job_id)
            .filter(Job.job_uuid == job_uuid, JobOutbox.topic == topic)
            .one_or_none()
        )
        if message is None:
            return None
        changed = (
            self.session.query(JobOutbox)
            .filter(
                JobOutbox.id == message.id,
                JobOutbox.available_at <= now,
                or_(
                    JobOutbox.status == "pending",
                    (
                        (JobOutbox.status == "dispatching")
                        & (JobOutbox.lease_expires_at.isnot(None))
                        & (JobOutbox.lease_expires_at <= now)
                    ),
                ),
            )
            .update(
                {
                    JobOutbox.status: "dispatching",
                    JobOutbox.lease_owner: lease_owner,
                    JobOutbox.lease_token: str(token),
                    JobOutbox.lease_expires_at: expires_at,
                    JobOutbox.attempt_count: JobOutbox.attempt_count + 1,
                    JobOutbox.last_error_code: None,
                    JobOutbox.updated_at: now,
                },
                synchronize_session=False,
            )
        )
        if changed != 1:
            return None
        self.session.flush()
        return (
            self.session.query(JobOutbox)
            .execution_options(populate_existing=True)
            .filter(JobOutbox.id == message.id)
            .one_or_none()
        )

    def mark_outbox_dispatched(
        self,
        *,
        message_id: int,
        lease_token: str,
        accepted: bool,
        error_code: str | None = None,
    ) -> None:
        """Lease-fence an outbox row into a terminal dispatched or failed state."""

        now = self._now()
        changed = (
            self.session.query(JobOutbox)
            .filter(
                JobOutbox.id == message_id,
                JobOutbox.status == "dispatching",
                JobOutbox.lease_token == lease_token,
            )
            .update(
                {
                    JobOutbox.status: "dispatched" if accepted else "failed",
                    JobOutbox.last_error_code: None if accepted else (error_code or "dispatch_failed")[:100],
                    JobOutbox.dispatched_at: now if accepted else None,
                    JobOutbox.updated_at: now,
                    JobOutbox.lease_owner: None,
                    JobOutbox.lease_token: None,
                    JobOutbox.lease_expires_at: None,
                },
                synchronize_session=False,
            )
        )
        if changed != 1:
            raise JobLeaseLostError("The outbox lease is no longer owned by this publisher.")

    def mark_failed(
        self,
        claim: JobClaim,
        *,
        error_code: str,
        safe_error_message: str,
    ) -> None:
        now = self._now()
        changed = (
            self.session.query(Job)
            .filter(
                Job.job_uuid == str(claim.job_id),
                Job.status == JobStatus.RUNNING.value,
                Job.lease_token == str(claim.lease_token),
            )
            .update(
                {
                    Job.status: JobStatus.FAILED.value,
                    Job.error_code: error_code[:100],
                    Job.error_detail: safe_error_message[:500],
                    Job.finished_at: now,
                    Job.updated_at: now,
                    Job.lease_owner: None,
                    Job.lease_token: None,
                    Job.lease_expires_at: None,
                },
                synchronize_session=False,
            )
        )
        if changed != 1:
            raise JobLeaseLostError("The job lease is no longer owned by this worker.")
        AuditService(self.session).record(
            "database.report_job_failed",
            category="database",
            outcome="failure",
            actor=self.actor,
            object_type="job",
            object_id=str(claim.job_id),
            metadata={"error_code": error_code, "attempt_count": claim.attempt_count},
            commit=False,
        )

    def complete_with_artifact(
        self,
        claim: JobClaim,
        *,
        artifact_uuid: str,
        storage_backend: str,
        storage_key: str,
        filename: str,
        content_type: str,
        byte_count: int,
        sha256: str,
        expires_at: datetime,
        result_summary: dict[str, object],
    ) -> Artifact:
        now = self._now()
        job = (
            self.session.query(Job)
            .filter(
                Job.job_uuid == str(claim.job_id),
                Job.status == JobStatus.RUNNING.value,
                Job.lease_token == str(claim.lease_token),
            )
            .one_or_none()
        )
        if job is None:
            raise JobLeaseLostError("The job lease is no longer owned by this worker.")
        changed = (
            self.session.query(Job)
            .filter(
                Job.id == job.id,
                Job.status == JobStatus.RUNNING.value,
                Job.lease_token == str(claim.lease_token),
            )
            .update(
                {
                    Job.status: JobStatus.SUCCEEDED.value,
                    Job.progress_current: int(result_summary.get("policy_count") or 0),
                    Job.progress_total: int(result_summary.get("policy_count") or 0),
                    Job.result_summary_json: dict(result_summary),
                    Job.finished_at: now,
                    Job.updated_at: now,
                    Job.lease_owner: None,
                    Job.lease_token: None,
                    Job.lease_expires_at: None,
                },
                synchronize_session=False,
            )
        )
        if changed != 1:
            raise JobLeaseLostError("The job lease is no longer owned by this worker.")
        self.session.refresh(job)
        artifact = Artifact(
            artifact_uuid=artifact_uuid,
            job_id=job.id,
            result_slot="result",
            kind="database_report",
            purpose=ArtifactPurpose.DOWNLOAD.value,
            status=ArtifactStatus.READY.value,
            storage_backend=storage_backend,
            storage_key=storage_key,
            filename=filename,
            content_type=content_type,
            byte_count=byte_count,
            sha256=sha256,
            created_at=now,
            ready_at=now,
            expires_at=expires_at,
        )
        self.session.add(artifact)
        AuditService(self.session).record(
            "database.report_job_succeeded",
            category="database",
            outcome="success",
            actor=self.actor,
            object_type="job",
            object_id=job.job_uuid,
            metadata={
                "artifact_uuid": artifact_uuid,
                "policy_count": result_summary.get("policy_count"),
                "byte_count": byte_count,
                "attempt_count": claim.attempt_count,
            },
            commit=False,
        )
        self.session.flush()
        return artifact

    def artifact_for_job(self, job: Job) -> Artifact | None:
        return (
            self.session.query(Artifact)
            .filter(Artifact.job_id == job.id, Artifact.result_slot == "result")
            .one_or_none()
        )

    @staticmethod
    def snapshot(job: Job) -> JobSnapshot:
        return JobSnapshot(
            job_id=UUID(job.job_uuid),
            job_type=job.job_type,
            status=JobStatus(job.status),
            created_at=job.created_at,
            updated_at=job.updated_at,
            progress_current=int(job.progress_current or 0),
            progress_total=job.progress_total,
            attempt_count=int(job.attempt_count or 0),
            cancellation_requested=bool(job.cancellation_requested),
            result_summary=dict(job.result_summary_json or {}),
            error_code=job.error_code,
            safe_error_message=job.error_detail,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )

    @staticmethod
    def artifact_descriptor(
        artifact: Artifact,
        *,
        job_uuid: str | None = None,
    ) -> ArtifactDescriptor:
        return ArtifactDescriptor(
            artifact_id=UUID(artifact.artifact_uuid),
            kind=artifact.kind,
            status=ArtifactStatus(artifact.status),
            purpose=ArtifactPurpose(artifact.purpose),
            content_type=artifact.content_type,
            filename=artifact.filename,
            byte_count=int(artifact.byte_count),
            sha256=artifact.sha256,
            created_at=artifact.created_at,
            expires_at=artifact.expires_at,
            policy_id=artifact.policy_id,
            job_id=UUID(job_uuid) if job_uuid else None,
        )
