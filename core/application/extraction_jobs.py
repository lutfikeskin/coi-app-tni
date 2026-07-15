"""Durable extraction.process_pdf job orchestration and execution."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta
from typing import Callable
from uuid import uuid4

from core.application.artifact_storage import ArtifactStore
from core.application.dto.extraction_review import ExtractionReviewRead
from core.application.dto.operations import (
    ArtifactPurpose,
    ArtifactStatus,
    CreatedJob,
    ExtractionJobDetail,
)
from core.application.errors import (
    ResourceNotFoundError,
    UnsupportedMediaError,
)
from core.application.extraction_review import build_extraction_review_read
from core.application.job_operations import JobIdempotencyConflictError, JobOperationsService
from core.application.malware_scan import (
    MalwareScanner,
    MalwareScannerUnavailableError,
    build_malware_scanner,
)
from core.application.pdf_upload import (
    DEFAULT_MAX_PDF_PAGES,
    QuarantinedPdfUpload,
    store_quarantine_pdf,
    validate_pdf_structure,
)
from core.application.policy_review import PolicyReviewService
from core.audit import AuditActor
from core.database import AppUser, Artifact, ExtractionRun, Job
from core.extraction_service import ExtractionService
from core.platform.unit_of_work import UnitOfWork


EXTRACTION_PROCESS_PDF_JOB_TYPE = "extraction.process_pdf"
SUPPORTED_EXTRACTION_JOB_TYPES = frozenset({EXTRACTION_PROCESS_PDF_JOB_TYPE})
JOB_TYPE_LABELS = {
    EXTRACTION_PROCESS_PDF_JOB_TYPE: "PDF extraction",
}
DEFAULT_RESULT_ARTIFACT_TTL = timedelta(hours=1)


def extraction_request_fingerprint(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ExtractionJobService:
    """Create and read extraction jobs inside a caller-owned unit of work."""

    def __init__(
        self,
        session,
        artifact_store: ArtifactStore,
        *,
        actor: AuditActor | None = None,
    ) -> None:
        self.session = session
        self.artifact_store = artifact_store
        self.actor = actor
        self.operations = JobOperationsService(session, actor=actor)

    def create_process_pdf_job(
        self,
        *,
        content: bytes,
        filename: str | None,
        content_type: str | None,
        sha256: str,
        idempotency_key: str,
        requested_policy_type: str | None = None,
        force_refresh: bool = False,
        max_bytes: int | None = None,
    ) -> CreatedJob:
        key = idempotency_key.strip()
        if not key or len(key) > 128:
            raise ValueError("A valid idempotency key is required.")
        policy_type = (requested_policy_type or "").strip() or None
        fingerprint_payload: dict[str, object] = {
            "document_sha256": sha256.lower(),
            "requested_policy_type": policy_type or "",
            "force_refresh": bool(force_refresh),
        }
        fingerprint = extraction_request_fingerprint(fingerprint_payload)

        existing = (
            self.session.query(Job)
            .filter(
                Job.actor_user_id == (self.actor.user_id if self.actor else None),
                Job.idempotency_key == key,
            )
            .one_or_none()
        )
        if existing is not None:
            if (
                existing.request_fingerprint != fingerprint
                or existing.job_type != EXTRACTION_PROCESS_PDF_JOB_TYPE
            ):
                raise JobIdempotencyConflictError(
                    "The idempotency key was already used for different job options."
                )
            return CreatedJob(snapshot=self.operations.snapshot(existing), created=False)

        upload = store_quarantine_pdf(
            self.artifact_store,
            content=content,
            sha256=sha256,
            filename=filename,
            content_type=content_type,
            max_bytes=max_bytes if max_bytes is not None else 25 * 1024 * 1024,
        )
        try:
            return self._create_job_with_source_artifact(
                upload=upload,
                fingerprint=fingerprint,
                idempotency_key=key,
                requested_policy_type=policy_type,
                force_refresh=bool(force_refresh),
            )
        except Exception:
            try:
                self.artifact_store.delete(upload.storage_key)
            except Exception:
                pass
            raise

    def _create_job_with_source_artifact(
        self,
        *,
        upload: QuarantinedPdfUpload,
        fingerprint: str,
        idempotency_key: str,
        requested_policy_type: str | None,
        force_refresh: bool,
    ) -> CreatedJob:
        payload: dict[str, object] = {
            "artifact_uuid": "",  # filled after insert
            "document_sha256": upload.sha256,
            "requested_policy_type": requested_policy_type or "",
            "force_refresh": force_refresh,
            "display_filename": upload.display_filename,
        }
        # Create job first so Artifact.job_id is satisfied, then attach source artifact.
        # Fingerprint excludes storage identity so retries with the same PDF match.
        job, created = self.operations.create_with_outbox(
            job_type=EXTRACTION_PROCESS_PDF_JOB_TYPE,
            request_json=payload,
            request_fingerprint=fingerprint,
            idempotency_key=idempotency_key,
            audit_action="extraction.job_requested",
            audit_category="extraction",
        )
        if not created:
            try:
                self.artifact_store.delete(upload.storage_key)
            except Exception:
                pass
            return CreatedJob(snapshot=self.operations.snapshot(job), created=False)

        artifact_uuid = str(uuid4())
        now = datetime.utcnow()
        artifact = Artifact(
            artifact_uuid=artifact_uuid,
            job_id=job.id,
            result_slot="source",
            kind="pdf_upload",
            purpose=ArtifactPurpose.PROCESSING.value,
            status=ArtifactStatus.QUARANTINED.value,
            storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
            storage_key=upload.storage_key,
            content_type=upload.content_type,
            filename=upload.display_filename,
            byte_count=upload.byte_count,
            sha256=upload.sha256,
            created_at=now,
            expires_at=now + timedelta(hours=24),
        )
        self.session.add(artifact)
        self.session.flush()
        request_json = dict(job.request_json or {})
        request_json["artifact_uuid"] = artifact_uuid
        job.request_json = request_json
        self.session.flush()
        return CreatedJob(snapshot=self.operations.snapshot(job), created=True)

    def _visible_extraction_job(self, job_uuid: str) -> Job | None:
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type not in SUPPORTED_EXTRACTION_JOB_TYPES:
            return None
        return job

    def detail(self, job_uuid: str) -> ExtractionJobDetail | None:
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        result = self.operations.result_artifact_for_job(job)
        summary = dict(job.result_summary_json or {})
        run_id = summary.get("extraction_run_id")
        return ExtractionJobDetail(
            snapshot=self.operations.snapshot(job),
            source_artifact=(
                self.operations.artifact_descriptor(source, job_uuid=job.job_uuid)
                if source is not None
                else None
            ),
            result_artifact=(
                self.operations.artifact_descriptor(result, job_uuid=job.job_uuid)
                if result is not None
                else None
            ),
            extraction_run_id=int(run_id) if run_id is not None else None,
            display_filename=str(
                (job.request_json or {}).get("display_filename")
                or (source.filename if source is not None else "")
            ),
            has_review_payload=result is not None
            and result.status == ArtifactStatus.READY.value,
        )

    def get_review_for_job(self, job_uuid: str) -> ExtractionReviewRead | None:
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        summary = dict(job.result_summary_json or {})
        run_id_raw = summary.get("extraction_run_id")
        extraction_run_id = int(run_id_raw) if run_id_raw is not None else None
        result = self.operations.result_artifact_for_job(job)
        if result is None or result.status != ArtifactStatus.READY.value:
            return build_extraction_review_read(
                job_uuid=str(job.job_uuid),
                display_filename=display_filename,
                extraction_run_id=extraction_run_id,
                data=None,
                preview=None,
                available=False,
                unavailable_reason=(
                    "This job has no durable review snapshot. Re-upload the PDF to "
                    "generate a reviewable extraction result."
                ),
            )
        try:
            raw = self.artifact_store.get(str(result.storage_key))
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            return build_extraction_review_read(
                job_uuid=str(job.job_uuid),
                display_filename=display_filename,
                extraction_run_id=extraction_run_id,
                data=None,
                preview=None,
                available=False,
                unavailable_reason=(
                    "The review snapshot could not be loaded. Re-upload the PDF to retry."
                ),
            )
        if not isinstance(payload, dict):
            return build_extraction_review_read(
                job_uuid=str(job.job_uuid),
                display_filename=display_filename,
                extraction_run_id=extraction_run_id,
                data=None,
                preview=None,
                available=False,
                unavailable_reason="The review snapshot is invalid. Re-upload the PDF.",
            )
        preview = PolicyReviewService(self.session, actor=self.actor).preview(payload)
        return build_extraction_review_read(
            job_uuid=str(job.job_uuid),
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            data=payload,
            preview=preview,
            available=True,
        )


class ExtractionJobExecutor:
    """Claim and execute extraction.process_pdf jobs; never call Gemini from HTTP."""

    def __init__(
        self,
        engine,
        artifact_store: ArtifactStore,
        *,
        malware_scanner: MalwareScanner | None = None,
        api_key: str | None = None,
        worker_id: str = "inline-extraction-worker",
        now: Callable[[], datetime] = datetime.utcnow,
        max_pages: int = DEFAULT_MAX_PDF_PAGES,
        process_pdf: Callable | None = None,
        artifact_ttl: timedelta = DEFAULT_RESULT_ARTIFACT_TTL,
    ) -> None:
        self.engine = engine
        self.artifact_store = artifact_store
        self.malware_scanner = malware_scanner or build_malware_scanner(
            environment=os.environ.get("APP_ENV") or "development"
        )
        self.api_key = (
            api_key if api_key is not None else os.environ.get("GEMINI_API_KEY") or ""
        ).strip()
        self.worker_id = worker_id
        self._now = now
        self.max_pages = max_pages
        self._process_pdf = process_pdf
        self.artifact_ttl = artifact_ttl

    def execute(self, job_uuid: str) -> bool:
        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session, now=self._now)
            claim = operations.claim(job_uuid, lease_owner=self.worker_id)
            if claim is None:
                return False
            job = operations.get(job_uuid)
            if job is None or job.job_type != EXTRACTION_PROCESS_PDF_JOB_TYPE:
                operations.mark_failed(
                    claim,
                    error_code="unsupported_job_type",
                    safe_error_message="The extraction job type is not supported.",
                )
                uow.commit()
                return False
            actor = self._actor_for_job(uow.session, job)
            request_payload = dict(job.request_json or {})
            source = operations.source_artifact_for_job(job)
            if source is None:
                operations.mark_failed(
                    claim,
                    error_code="missing_source_artifact",
                    safe_error_message="The uploaded PDF could not be found.",
                )
                uow.commit()
                return False
            storage_key = str(source.storage_key)
            artifact_id = int(source.id)
            source_sha = str(source.sha256)
            if operations.is_cancellation_requested(job_uuid):
                operations.complete_cancelled(claim)
                uow.commit()
                return True
            uow.commit()

        result_storage_key: str | None = None
        try:
            content = self.artifact_store.get(storage_key)
            self._promote_or_reject(
                artifact_id, storage_key, content, source_sha=source_sha
            )
            validate_pdf_structure(content, max_pages=self.max_pages)
            if not self.api_key and self._process_pdf is None:
                raise RuntimeError("Extraction API key is not configured.")

            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                if operations.is_cancellation_requested(job_uuid):
                    operations.complete_cancelled(claim)
                    uow.commit()
                    return True
                correlation_id = f"extract-job-{job_uuid}"
                result = self._run_extraction(
                    uow.session,
                    content,
                    force_refresh=bool(request_payload.get("force_refresh")),
                    user_policy_type=(
                        str(request_payload.get("requested_policy_type") or "").strip() or None
                    ),
                    correlation_id=correlation_id,
                )
                data, usage, error = self._unpack_result(result)
                run = (
                    uow.session.query(ExtractionRun)
                    .filter(ExtractionRun.correlation_id == correlation_id)
                    .one_or_none()
                )
                if error:
                    operations.mark_failed(
                        claim,
                        error_code="extraction_failed",
                        safe_error_message="The document could not be extracted.",
                    )
                    if run is not None:
                        job_row = operations.get(job_uuid)
                        if job_row is not None:
                            job_row.result_summary_json = {
                                "extraction_run_id": int(run.id),
                                "outcome": "failed",
                            }
                    uow.commit()
                    return False

                payload = data if isinstance(data, dict) else {}
                result_bytes = json.dumps(payload, ensure_ascii=True, default=str).encode(
                    "utf-8"
                )
                result_storage_key = f"extractions/{job_uuid}/result.json"
                stored = self.artifact_store.put(
                    result_storage_key,
                    result_bytes,
                    content_type="application/json",
                )
                job_row = operations.get(job_uuid)
                if job_row is None:
                    raise ResourceNotFoundError("Extraction job was not found.")
                result_artifact_uuid = str(uuid4())
                operations.attach_ready_artifact(
                    job_row,
                    artifact_uuid=result_artifact_uuid,
                    storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
                    storage_key=result_storage_key,
                    filename="extraction_result.json",
                    content_type="application/json",
                    byte_count=stored.size_bytes,
                    sha256=stored.checksum_sha256,
                    expires_at=self._now() + self.artifact_ttl,
                    kind="extraction_result",
                    purpose=ArtifactPurpose.PROCESSING,
                    result_slot="result",
                )
                summary = {
                    "extraction_run_id": int(run.id) if run is not None else None,
                    "outcome": "succeeded",
                    "document_type": payload.get("document_type"),
                    "source": (
                        (usage or {}).get("source") if isinstance(usage, dict) else None
                    ),
                    "result_artifact_uuid": result_artifact_uuid,
                }
                operations.mark_succeeded(claim, result_summary=summary)
                uow.commit()
            return True
        except MalwareScannerUnavailableError:
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                self._reject_artifact(uow.session, artifact_id)
                operations.mark_failed(
                    claim,
                    error_code="malware_scan_unavailable",
                    safe_error_message="Malware scanning is unavailable; the upload was rejected.",
                )
                uow.commit()
            return False
        except UnsupportedMediaError as exc:
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                self._reject_artifact(uow.session, artifact_id)
                operations.mark_failed(
                    claim,
                    error_code="invalid_pdf",
                    safe_error_message=str(exc)[:500],
                )
                uow.commit()
            return False
        except Exception:
            if result_storage_key is not None:
                try:
                    self.artifact_store.delete(result_storage_key)
                except Exception:
                    pass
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
                    error_code="extraction_failed",
                    safe_error_message="The document could not be extracted.",
                )
                uow.commit()
            return False

    def _run_extraction(
        self,
        session,
        content: bytes,
        *,
        force_refresh: bool,
        user_policy_type: str | None,
        correlation_id: str,
    ):
        if self._process_pdf is not None:
            return self._process_pdf(
                content,
                self.api_key,
                force_refresh=force_refresh,
                user_policy_type=user_policy_type,
                correlation_id=correlation_id,
                session=session,
            )
        return ExtractionService(session).process_pdf(
            content,
            self.api_key,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            correlation_id=correlation_id,
        )

    @staticmethod
    def _unpack_result(result) -> tuple[object | None, object | None, str | None]:
        if hasattr(result, "data") and hasattr(result, "usage") and hasattr(result, "error"):
            return result.data, result.usage, result.error
        if isinstance(result, tuple) and len(result) == 3:
            return result[0], result[1], result[2]
        return None, None, "Unexpected extraction result."

    def _promote_or_reject(
        self,
        artifact_id: int,
        storage_key: str,
        content: bytes,
        *,
        source_sha: str,
    ) -> None:
        scan = self.malware_scanner.scan(
            storage_key=storage_key,
            content=content,
            sha256=source_sha,
        )
        with UnitOfWork(self.engine) as uow:
            artifact = uow.session.get(Artifact, artifact_id)
            if artifact is None:
                raise ResourceNotFoundError("The uploaded PDF could not be found.")
            if not scan.clean:
                artifact.status = ArtifactStatus.REJECTED.value
                uow.commit()
                raise UnsupportedMediaError("The uploaded file failed security scanning.")
            artifact.status = ArtifactStatus.READY.value
            artifact.ready_at = self._now()
            uow.commit()

    def _reject_artifact(self, session, artifact_id: int) -> None:
        artifact = session.get(Artifact, artifact_id)
        if artifact is not None:
            artifact.status = ArtifactStatus.REJECTED.value

    @staticmethod
    def _actor_for_job(session, job: Job | None) -> AuditActor | None:
        if job is None or job.actor_user_id is None:
            return None
        user = session.get(AppUser, job.actor_user_id)
        if user is None:
            return None
        return AuditActor(user_id=user.id, email=user.email, role=user.role)


class RoutedJobExecutor:
    """Dispatch UUID-only execution to report or extraction executors by job type."""

    def __init__(
        self,
        report_executor,
        extraction_executor: ExtractionJobExecutor,
        engine,
    ) -> None:
        self.report_executor = report_executor
        self.extraction_executor = extraction_executor
        self.engine = engine

    def execute(self, job_uuid: str) -> bool:
        with UnitOfWork(self.engine) as uow:
            job = JobOperationsService(uow.session).get(job_uuid)
            job_type = str(job.job_type) if job is not None else ""
        if job_type in SUPPORTED_EXTRACTION_JOB_TYPES:
            return self.extraction_executor.execute(job_uuid)
        return self.report_executor.execute(job_uuid)
