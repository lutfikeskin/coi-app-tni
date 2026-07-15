"""Durable Expiring Policies report-job orchestration and local execution."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Callable
from uuid import UUID, uuid4

from core.application.artifact_storage import ArtifactStore
from core.application.database_reports import DatabaseReportService
from core.application.dto.operations import CreatedJob, ReportJobDetail
from core.application.dto.reports import ExpiringPoliciesReportRequest
from core.application.job_operations import JobOperationsService
from core.audit import AuditActor
from core.database import AppUser, Job, JobOutbox
from core.platform.unit_of_work import UnitOfWork


EXPIRING_POLICIES_JOB_TYPE = "database.expiring_policies"


def report_request_fingerprint(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ReportJobService:
    """Create and read report jobs inside a caller-owned unit of work."""

    def __init__(self, session, *, actor: AuditActor | None = None) -> None:
        self.session = session
        self.actor = actor
        self.operations = JobOperationsService(session, actor=actor)

    def create_expiring_policies_job(
        self,
        *,
        days: int,
        report_format: str,
        idempotency_key: str,
    ) -> CreatedJob:
        request = ExpiringPoliciesReportRequest(days=days, report_format=report_format)
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        payload: dict[str, object] = {
            "days": request.days,
            "report_format": request.report_format,
        }
        job, created = self.operations.create_with_outbox(
            job_type=EXPIRING_POLICIES_JOB_TYPE,
            request_json=payload,
            request_fingerprint=report_request_fingerprint(payload),
            idempotency_key=key,
        )
        return CreatedJob(snapshot=self.operations.snapshot(job), created=created)

    def detail(self, job_uuid: str) -> ReportJobDetail | None:
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type != EXPIRING_POLICIES_JOB_TYPE:
            return None
        artifact = self.operations.artifact_for_job(job)
        return ReportJobDetail(
            snapshot=self.operations.snapshot(job),
            artifact=(
                self.operations.artifact_descriptor(artifact, job_uuid=job.job_uuid)
                if artifact is not None
                else None
            ),
        )

    def artifact_record(self, job_uuid: str):
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type != EXPIRING_POLICIES_JOB_TYPE:
            return None
        return self.operations.artifact_for_job(job)


class ReportJobExecutor:
    """Execute persisted report work using short, explicit unit-of-work boundaries."""

    def __init__(
        self,
        engine,
        artifact_store: ArtifactStore,
        *,
        worker_id: str = "inline-report-worker",
        now: Callable[[], datetime] = datetime.utcnow,
        artifact_ttl: timedelta = timedelta(hours=1),
    ) -> None:
        self.engine = engine
        self.artifact_store = artifact_store
        self.worker_id = worker_id
        self._now = now
        self.artifact_ttl = artifact_ttl

    def execute(self, job_uuid: str) -> bool:
        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session, now=self._now)
            claim = operations.claim(job_uuid, lease_owner=self.worker_id)
            if claim is None:
                return False
            job = operations.get(job_uuid)
            request_payload = dict(job.request_json or {}) if job is not None else {}
            actor = self._actor_for_job(uow.session, job)
            uow.commit()

        storage_key = f"jobs/{job_uuid}/result/{uuid4()}"
        stored = None
        try:
            request = ExpiringPoliciesReportRequest(
                days=int(request_payload.get("days", 0)),
                report_format=str(request_payload.get("report_format", "")),
            )
            with UnitOfWork(self.engine) as uow:
                prepared = DatabaseReportService(uow.session, actor=actor).prepare_expiring_policies_report(
                    days=request.days
                )
            report_file = DatabaseReportService.render_expiring_policies_file(prepared, request)
            stored = self.artifact_store.put(
                storage_key,
                report_file.content,
                content_type=report_file.media_type,
            )
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                operations.complete_with_artifact(
                    claim,
                    artifact_uuid=str(uuid4()),
                    storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
                    storage_key=storage_key,
                    filename=report_file.filename,
                    content_type=report_file.media_type,
                    byte_count=stored.size_bytes,
                    sha256=stored.checksum_sha256,
                    expires_at=self._now() + self.artifact_ttl,
                    result_summary={
                        "policy_count": report_file.policy_count,
                        "format": report_file.report_format,
                        "scope": report_file.scope,
                    },
                )
                uow.commit()
            return True
        except Exception:
            if stored is not None:
                try:
                    self.artifact_store.delete(storage_key)
                except Exception:
                    pass
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                operations.mark_failed(
                    claim,
                    error_code="report_generation_failed",
                    safe_error_message="The report could not be generated.",
                )
                uow.commit()
            return False

    @staticmethod
    def _actor_for_job(session, job: Job | None) -> AuditActor | None:
        if job is None or job.actor_user_id is None:
            return None
        user = session.get(AppUser, job.actor_user_id)
        if user is None:
            return None
        return AuditActor(user_id=user.id, email=user.email, role=user.role)


class InlineOutboxDrainer:
    """Development/test dispatcher that consumes committed UUID-only outbox rows."""

    def __init__(self, engine, executor: ReportJobExecutor) -> None:
        self.engine = engine
        self.executor = executor

    def drain_job(self, job_uuid: str) -> bool:
        with UnitOfWork(self.engine) as uow:
            job = uow.session.query(Job).filter(Job.job_uuid == job_uuid).one_or_none()
            if job is None:
                return False
            message = (
                uow.session.query(JobOutbox)
                .filter(JobOutbox.job_id == job.id, JobOutbox.topic == "job.execute")
                .one_or_none()
            )
            if message is None or message.status == "dispatched":
                return False
            payload = dict(message.payload_json or {})
            if payload != {"version": 1, "job_id": job_uuid}:
                message.status = "failed"
                message.last_error_code = "invalid_envelope"
                message.updated_at = datetime.utcnow()
                uow.commit()
                return False
            message.status = "dispatching"
            message.attempt_count += 1
            message.updated_at = datetime.utcnow()
            uow.commit()

        accepted = self.executor.execute(job_uuid)
        with UnitOfWork(self.engine) as uow:
            message = (
                uow.session.query(JobOutbox)
                .join(Job, Job.id == JobOutbox.job_id)
                .filter(Job.job_uuid == job_uuid, JobOutbox.topic == "job.execute")
                .one()
            )
            message.status = "dispatched" if accepted else "failed"
            message.last_error_code = None if accepted else "inline_execution_failed"
            message.dispatched_at = datetime.utcnow() if accepted else None
            message.updated_at = datetime.utcnow()
            uow.commit()
        return accepted
