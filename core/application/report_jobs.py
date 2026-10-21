"""Durable database report-job orchestration and local execution."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import uuid4

from core.application.artifact_storage import ArtifactStore
from core.application.database_reports import DatabaseReportService
from core.application.dto.operations import (
    CreatedJob,
    JobStatus,
    RecentReportJob,
    ReportJobDetail,
)
from core.application.dto.reports import (
    AdditionalInterestsReportRequest,
    CertificateIssuancesReportRequest,
    CustomerDirectoryReportRequest,
    ExpiringPoliciesReportRequest,
    FullPolicyDatabaseReportRequest,
    SearchResultsReportRequest,
)
from core.application.errors import (
    OperationNotRetryableError,
    ResourceNotFoundError,
)
from core.application.job_operations import JobOperationsService

try:
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - celery is optional for web-only installs

    class SoftTimeLimitExceeded(Exception):  # type: ignore[no-redef]
        """Placeholder when Celery is not installed; never raised."""


from core.audit import AuditActor, AuditService
from core.database import AppUser, Job
from core.platform.unit_of_work import UnitOfWork

EXPIRING_POLICIES_JOB_TYPE = "database.expiring_policies"
CUSTOMER_DIRECTORY_JOB_TYPE = "database.customer_directory"
FULL_POLICY_DATABASE_JOB_TYPE = "database.full_policy_database"
SEARCH_RESULTS_JOB_TYPE = "database.search_results_all"
ADDITIONAL_INTERESTS_JOB_TYPE = "database.additional_interests"
CERTIFICATE_ISSUANCES_JOB_TYPE = "database.certificate_issuances"
SUPPORTED_REPORT_JOB_TYPES = frozenset(
    {
        EXPIRING_POLICIES_JOB_TYPE,
        CUSTOMER_DIRECTORY_JOB_TYPE,
        FULL_POLICY_DATABASE_JOB_TYPE,
        SEARCH_RESULTS_JOB_TYPE,
        ADDITIONAL_INTERESTS_JOB_TYPE,
        CERTIFICATE_ISSUANCES_JOB_TYPE,
    }
)

JOB_TYPE_LABELS = {
    EXPIRING_POLICIES_JOB_TYPE: "Expiring policies report",
    CUSTOMER_DIRECTORY_JOB_TYPE: "Customer directory report",
    FULL_POLICY_DATABASE_JOB_TYPE: "Full policy database report",
    SEARCH_RESULTS_JOB_TYPE: "Search results report",
    ADDITIONAL_INTERESTS_JOB_TYPE: "Additional interests report",
    CERTIFICATE_ISSUANCES_JOB_TYPE: "Certificates issued report",
}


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
        carrier: str = "",
    ) -> CreatedJob:
        request = ExpiringPoliciesReportRequest(
            days=days, report_format=report_format, carrier=carrier
        )
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        payload: dict[str, object] = {
            "days": request.days,
            "report_format": request.report_format,
        }
        if request.carrier:
            payload["carrier"] = request.carrier
        job, created = self.operations.create_with_outbox(
            job_type=EXPIRING_POLICIES_JOB_TYPE,
            request_json=payload,
            request_fingerprint=report_request_fingerprint(payload),
            idempotency_key=key,
        )
        return CreatedJob(snapshot=self.operations.snapshot(job), created=created)

    def create_customer_directory_job(
        self,
        *,
        report_format: str,
        idempotency_key: str,
    ) -> CreatedJob:
        request = CustomerDirectoryReportRequest(report_format=report_format)
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        payload: dict[str, object] = {"report_format": request.report_format}
        job, created = self.operations.create_with_outbox(
            job_type=CUSTOMER_DIRECTORY_JOB_TYPE,
            request_json=payload,
            request_fingerprint=report_request_fingerprint(payload),
            idempotency_key=key,
        )
        return CreatedJob(snapshot=self.operations.snapshot(job), created=created)

    def create_full_policy_database_job(
        self,
        *,
        report_format: str,
        idempotency_key: str,
    ) -> CreatedJob:
        request = FullPolicyDatabaseReportRequest(report_format=report_format)
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        payload: dict[str, object] = {"report_format": request.report_format}
        job, created = self.operations.create_with_outbox(
            job_type=FULL_POLICY_DATABASE_JOB_TYPE,
            request_json=payload,
            request_fingerprint=report_request_fingerprint(payload),
            idempotency_key=key,
        )
        return CreatedJob(snapshot=self.operations.snapshot(job), created=created)

    def create_search_results_job(
        self,
        *,
        search_term: str,
        report_format: str,
        idempotency_key: str,
    ) -> CreatedJob:
        request = SearchResultsReportRequest(search_term=search_term, report_format=report_format)
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        payload: dict[str, object] = {
            "search_term": request.search_term,
            "report_format": request.report_format,
        }
        job, created = self.operations.create_with_outbox(
            job_type=SEARCH_RESULTS_JOB_TYPE,
            request_json=payload,
            request_fingerprint=report_request_fingerprint(payload),
            idempotency_key=key,
        )
        return CreatedJob(snapshot=self.operations.snapshot(job), created=created)

    def create_additional_interests_job(
        self,
        *,
        name: str,
        interest_type: str,
        report_format: str,
        idempotency_key: str,
    ) -> CreatedJob:
        request = AdditionalInterestsReportRequest(
            name=name, interest_type=interest_type, report_format=report_format
        )
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        payload: dict[str, object] = {
            "name": request.name,
            "interest_type": request.interest_type,
            "report_format": request.report_format,
        }
        job, created = self.operations.create_with_outbox(
            job_type=ADDITIONAL_INTERESTS_JOB_TYPE,
            request_json=payload,
            request_fingerprint=report_request_fingerprint(payload),
            idempotency_key=key,
        )
        return CreatedJob(snapshot=self.operations.snapshot(job), created=created)

    def create_certificate_issuances_job(
        self,
        *,
        date_from: str,
        date_to: str,
        report_format: str,
        idempotency_key: str,
    ) -> CreatedJob:
        request = CertificateIssuancesReportRequest(
            date_from=date_from, date_to=date_to, report_format=report_format
        )
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        payload: dict[str, object] = {
            "date_from": request.date_from,
            "date_to": request.date_to,
            "report_format": request.report_format,
        }
        job, created = self.operations.create_with_outbox(
            job_type=CERTIFICATE_ISSUANCES_JOB_TYPE,
            request_json=payload,
            request_fingerprint=report_request_fingerprint(payload),
            idempotency_key=key,
        )
        return CreatedJob(snapshot=self.operations.snapshot(job), created=created)

    def _visible_report_job(self, job_uuid: str) -> Job | None:
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type not in SUPPORTED_REPORT_JOB_TYPES:
            return None
        return job

    def detail(self, job_uuid: str) -> ReportJobDetail | None:
        job = self._visible_report_job(job_uuid)
        if job is None:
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

    def recent_jobs(self, *, limit: int = 5) -> tuple[RecentReportJob, ...]:
        """Return the current actor's newest report jobs for the Reports page."""
        recent = []
        for job in self.operations.list_for_actor(
            job_types=SUPPORTED_REPORT_JOB_TYPES,
            limit=limit,
        ):
            artifact = self.operations.artifact_for_job(job)
            recent.append(
                RecentReportJob(
                    detail=ReportJobDetail(
                        snapshot=self.operations.snapshot(job),
                        artifact=(
                            self.operations.artifact_descriptor(artifact, job_uuid=job.job_uuid)
                            if artifact is not None
                            else None
                        ),
                    ),
                    report_format=str((job.request_json or {}).get("report_format", "")),
                )
            )
        return tuple(recent)

    def job_request(self, job_uuid: str) -> tuple[str, dict[str, object]] | None:
        """Return the job type and stored request payload of a visible report job."""
        job = self._visible_report_job(job_uuid)
        if job is None:
            return None
        return str(job.job_type), dict(job.request_json or {})

    def artifact_record(self, job_uuid: str):
        job = self._visible_report_job(job_uuid)
        if job is None:
            return None
        return self.operations.artifact_for_job(job)

    def request_cancel(self, job_uuid: str):
        job = self._visible_report_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Report job was not found.")
        return self.operations.request_cancel(job_uuid)

    def retry_failed_job(self, job_uuid: str) -> CreatedJob:
        """Create a new job from a failed or cancelled job; refuse ambiguous results."""

        job = self._visible_report_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Report job was not found.")
        status = JobStatus(job.status)
        if status == JobStatus.AMBIGUOUS:
            raise OperationNotRetryableError(
                "This report result requires reconciliation before retry."
            )
        if status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            raise OperationNotRetryableError("Only failed or cancelled report jobs can be retried.")
        artifact = self.operations.artifact_for_job(job)
        if artifact is not None and artifact.status == "ready":
            raise OperationNotRetryableError("This report job already has a ready artifact.")
        payload = dict(job.request_json or {})
        report_format = str(payload.get("report_format", ""))
        retry_key = f"retry:{job.job_uuid}:{uuid4()}"[:128]
        if job.job_type == CUSTOMER_DIRECTORY_JOB_TYPE:
            created = self.create_customer_directory_job(
                report_format=report_format,
                idempotency_key=retry_key,
            )
        elif job.job_type == FULL_POLICY_DATABASE_JOB_TYPE:
            created = self.create_full_policy_database_job(
                report_format=report_format,
                idempotency_key=retry_key,
            )
        elif job.job_type == SEARCH_RESULTS_JOB_TYPE:
            created = self.create_search_results_job(
                search_term=str(payload.get("search_term", "")),
                report_format=report_format,
                idempotency_key=retry_key,
            )
        elif job.job_type == EXPIRING_POLICIES_JOB_TYPE:
            created = self.create_expiring_policies_job(
                days=int(payload.get("days", 0)),
                report_format=report_format,
                idempotency_key=retry_key,
                carrier=str(payload.get("carrier", "")),
            )
        elif job.job_type == ADDITIONAL_INTERESTS_JOB_TYPE:
            created = self.create_additional_interests_job(
                name=str(payload.get("name", "")),
                interest_type=str(payload.get("interest_type", "")),
                report_format=report_format,
                idempotency_key=retry_key,
            )
        elif job.job_type == CERTIFICATE_ISSUANCES_JOB_TYPE:
            created = self.create_certificate_issuances_job(
                date_from=str(payload.get("date_from", "")),
                date_to=str(payload.get("date_to", "")),
                report_format=report_format,
                idempotency_key=retry_key,
            )
        else:
            raise OperationNotRetryableError("This report job type cannot be retried.")
        AuditService(self.session).record(
            "database.report_job_retry_requested",
            category="database",
            outcome="accepted",
            actor=self.actor,
            object_type="job",
            object_id=str(created.snapshot.job_id),
            metadata={
                "source_job_uuid": job.job_uuid,
                "source_status": status.value,
                "job_type": job.job_type,
            },
            commit=False,
        )
        return created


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
            job_type = str(job.job_type) if job is not None else ""
            actor = self._actor_for_job(uow.session, job)
            if operations.is_cancellation_requested(job_uuid):
                operations.complete_cancelled(claim)
                uow.commit()
                return True
            uow.commit()

        storage_key = f"jobs/{job_uuid}/result/{uuid4()}"
        stored = None
        try:
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, now=self._now)
                if operations.is_cancellation_requested(job_uuid):
                    operations.complete_cancelled(claim)
                    uow.commit()
                    return True
                uow.commit()

            report_file = self._render_report(job_type, request_payload, actor)
            stored = self.artifact_store.put(
                storage_key,
                report_file.content,
                content_type=report_file.media_type,
            )
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                if operations.is_cancellation_requested(job_uuid):
                    with contextlib.suppress(Exception):
                        self.artifact_store.delete(storage_key)
                    operations.complete_cancelled(claim)
                    uow.commit()
                    return True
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
                        "customer_count": (
                            report_file.policy_count
                            if job_type == CUSTOMER_DIRECTORY_JOB_TYPE
                            else 0
                        ),
                        "format": report_file.report_format,
                        "scope": report_file.scope,
                        "job_type": job_type,
                    },
                )
                uow.commit()
            return True
        except SoftTimeLimitExceeded:
            if stored is not None:
                with contextlib.suppress(Exception):
                    self.artifact_store.delete(storage_key)
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                operations.mark_failed(
                    claim,
                    error_code="report_timeout",
                    safe_error_message="The report took too long to generate.",
                )
                uow.commit()
            return False
        except Exception:
            if stored is not None:
                with contextlib.suppress(Exception):
                    self.artifact_store.delete(storage_key)
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                if operations.is_cancellation_requested(job_uuid):
                    try:
                        operations.complete_cancelled(claim)
                        uow.commit()
                        return True
                    except Exception:
                        uow.rollback()
                operations.mark_failed(
                    claim,
                    error_code="report_generation_failed",
                    safe_error_message="The report could not be generated.",
                )
                uow.commit()
            return False

    def _render_report(self, job_type: str, request_payload: dict[str, object], actor):
        if job_type == CUSTOMER_DIRECTORY_JOB_TYPE:
            request = CustomerDirectoryReportRequest(
                report_format=str(request_payload.get("report_format", "")),
            )
            with UnitOfWork(self.engine) as uow:
                prepared = DatabaseReportService(
                    uow.session, actor=actor
                ).prepare_customer_directory_report()
            return DatabaseReportService.render_customer_directory_file(prepared, request)
        if job_type == FULL_POLICY_DATABASE_JOB_TYPE:
            request = FullPolicyDatabaseReportRequest(
                report_format=str(request_payload.get("report_format", "")),
            )
            with UnitOfWork(self.engine) as uow:
                prepared = DatabaseReportService(
                    uow.session, actor=actor
                ).prepare_full_policy_database_report()
            return DatabaseReportService.render_full_policy_database_file(prepared, request)
        if job_type == SEARCH_RESULTS_JOB_TYPE:
            request = SearchResultsReportRequest(
                search_term=str(request_payload.get("search_term", "")),
                report_format=str(request_payload.get("report_format", "")),
            )
            with UnitOfWork(self.engine) as uow:
                prepared = DatabaseReportService(
                    uow.session, actor=actor
                ).prepare_search_results_report(request.search_term)
            return DatabaseReportService.render_search_results_file(prepared, request)
        if job_type == EXPIRING_POLICIES_JOB_TYPE:
            request = ExpiringPoliciesReportRequest(
                days=int(request_payload.get("days", 0)),
                report_format=str(request_payload.get("report_format", "")),
                carrier=str(request_payload.get("carrier", "")),
            )
            with UnitOfWork(self.engine) as uow:
                prepared = DatabaseReportService(
                    uow.session, actor=actor
                ).prepare_expiring_policies_report(days=request.days, carrier=request.carrier)
            return DatabaseReportService.render_expiring_policies_file(prepared, request)
        if job_type == ADDITIONAL_INTERESTS_JOB_TYPE:
            request = AdditionalInterestsReportRequest(
                name=str(request_payload.get("name", "")),
                interest_type=str(request_payload.get("interest_type", "")),
                report_format=str(request_payload.get("report_format", "")),
            )
            with UnitOfWork(self.engine) as uow:
                return DatabaseReportService(
                    uow.session, actor=actor
                ).build_additional_interests_file(request)
        if job_type == CERTIFICATE_ISSUANCES_JOB_TYPE:
            request = CertificateIssuancesReportRequest(
                date_from=str(request_payload.get("date_from", "")),
                date_to=str(request_payload.get("date_to", "")),
                report_format=str(request_payload.get("report_format", "")),
            )
            with UnitOfWork(self.engine) as uow:
                return DatabaseReportService(
                    uow.session, actor=actor
                ).build_certificate_issuances_file(request)
        raise ValueError(f"Unsupported report job type: {job_type}")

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

    def __init__(
        self,
        engine,
        executor: ReportJobExecutor,
        *,
        lease_owner: str = "inline-outbox-drainer",
    ) -> None:
        self.engine = engine
        self.executor = executor
        self.lease_owner = lease_owner

    def drain_job(self, job_uuid: str) -> bool:
        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session)
            message = operations.claim_outbox(job_uuid, lease_owner=self.lease_owner)
            if message is None:
                return False
            payload = dict(message.payload_json or {})
            lease_token = str(message.lease_token)
            message_id = int(message.id)
            if payload != {"version": 1, "job_id": job_uuid}:
                operations.mark_outbox_dispatched(
                    message_id=message_id,
                    lease_token=lease_token,
                    accepted=False,
                    error_code="invalid_envelope",
                )
                uow.commit()
                return False
            uow.commit()

        accepted = self.executor.execute(job_uuid)
        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session)
            operations.mark_outbox_dispatched(
                message_id=message_id,
                lease_token=lease_token,
                accepted=accepted,
                error_code=None if accepted else "inline_execution_failed",
            )
            uow.commit()
        return accepted
