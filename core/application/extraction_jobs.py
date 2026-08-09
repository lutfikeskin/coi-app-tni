"""Durable extraction.process_pdf job orchestration and execution."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from datetime import datetime, timedelta
from typing import Callable, Mapping
from uuid import uuid4

from core.application.artifact_storage import ArtifactNotFoundError, ArtifactStore
from core.application.dto.extraction_review import (
    TERMINAL_REVIEW_DISPOSITIONS,
    ExtractionReviewRead,
    ReviewCollectionOverrides,
    ReviewDispositionResult,
)
from core.application.dto.operations import (
    ArtifactPurpose,
    ArtifactStatus,
    CreatedJob,
    ExtractionJobDetail,
    JobSnapshot,
    JobStatus,
)
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    IdempotencyConflictError,
    OperationNotRetryableError,
    ResourceNotFoundError,
    StaleVersionError,
    UnsupportedMediaError,
)
from core.application.extraction_review import (
    ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS,
    apply_collection_overrides,
    apply_policy_overrides,
    build_customer_match_summary,
    build_extraction_review_read,
    build_related_policy_summaries,
    collection_overrides_from_draft_payload,
    merge_collection_overrides_for_save,
    normalize_policy_overrides,
    raise_collection_validation_error,
)
from core.application.candidate_persistence import (
    CandidatePersistenceOutcome,
    FieldExtractorSpec,
    persist_field_candidates,
)
from core.application.scalar_field_registry import (
    SCALAR_FIELD_PERSISTENCE_SPECS as CANDIDATE_PERSISTENCE_SPECS,
)
from core.application.document_core_persistence import (
    DocumentCorePersistenceOutcome,
    persist_document_core,
)
from core.customer_resolver import CustomerResolver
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
from core.audit import AuditActor, AuditService
from core.database import AppUser, Artifact, Document, ExtractionRun, Job
from core.document_intelligence_contracts import (
    DocumentRepresentation,
    SourceDocument,
    SourceDocumentInput,
)
from core.extraction_service import ExtractionService
from core.logger import logger
from core.platform.unit_of_work import UnitOfWork
from core.telemetry import TelemetryService, log_event
from modules.extraction.document_core_processor import (
    CONFIGURATION_FINGERPRINT,
    DocumentCoreProcessorError,
    process_document_core,
)
from modules.extraction.schemas import CLASSIFICATION_SCHEMA


EXTRACTION_PROCESS_PDF_JOB_TYPE = "extraction.process_pdf"
SUPPORTED_EXTRACTION_JOB_TYPES = frozenset({EXTRACTION_PROCESS_PDF_JOB_TYPE})
JOB_TYPE_LABELS = {
    EXTRACTION_PROCESS_PDF_JOB_TYPE: "PDF extraction",
}
DEFAULT_SOURCE_ARTIFACT_TTL = timedelta(hours=24)
DEFAULT_RESULT_ARTIFACT_TTL = timedelta(hours=24)
SUPPORTED_POLICY_TYPE_OVERRIDES: tuple[str, ...] = tuple(
    policy_type
    for policy_type in CLASSIFICATION_SCHEMA["properties"]["policy_type"]["enum"]
    if policy_type != "unknown"
)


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
        document_core_persistence_mode: str = "disabled",
        candidate_persistence_mode: str = "disabled",
    ) -> None:
        self.session = session
        self.artifact_store = artifact_store
        self.actor = actor
        self.operations = JobOperationsService(session, actor=actor)
        self.document_core_persistence_mode = (
            document_core_persistence_mode or "disabled"
        ).strip().lower() or "disabled"
        self.candidate_persistence_mode = (
            candidate_persistence_mode or "disabled"
        ).strip().lower() or "disabled"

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
        if policy_type is not None and policy_type not in SUPPORTED_POLICY_TYPE_OVERRIDES:
            raise ApplicationValidationError(
                "Choose a supported policy type or use Auto-detect.",
                field_errors=(
                    FieldError(
                        "requested_policy_type",
                        "Choose a supported policy type or use Auto-detect.",
                    ),
                ),
            )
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
            expires_at=now + DEFAULT_SOURCE_ARTIFACT_TTL,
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
        return self._job_detail(job)

    def list_recent_jobs(self, *, limit: int = 25) -> list[ExtractionJobDetail]:
        """Return the actor's extraction jobs newest-first for the upload queue."""

        jobs = self.operations.list_for_actor(
            job_types=SUPPORTED_EXTRACTION_JOB_TYPES, limit=limit
        )
        return [self._job_detail(job) for job in jobs]

    def cancel_job(self, job_uuid: str) -> JobSnapshot:
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        return self.operations.request_cancel(job_uuid)

    def discard_failed_job(self, job_uuid: str) -> JobSnapshot:
        """Remove a failed intake's transient bytes while retaining its audit trail."""
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        status = JobStatus(job.status)
        if status == JobStatus.CANCELLED and job.error_code == "discarded_by_user":
            return self.operations.snapshot(job)
        if status != JobStatus.FAILED:
            raise OperationNotRetryableError("Only failed extraction jobs can be discarded.")

        now = datetime.utcnow()
        job.status = JobStatus.CANCELLED.value
        job.cancellation_requested = True
        job.error_code = "discarded_by_user"
        job.error_detail = "Discarded by user."
        job.finished_at = now
        job.updated_at = now
        job.lease_owner = None
        job.lease_token = None
        job.lease_expires_at = None
        AuditService(self.session).record(
            "extraction.job_discarded",
            category="extraction",
            outcome="success",
            actor=self.actor,
            object_type="job",
            object_id=str(job.job_uuid),
            metadata={"prior_status": JobStatus.FAILED.value},
            commit=False,
        )
        self._dispose_extraction_artifacts(job)
        self.session.flush()
        return self.operations.snapshot(job)

    def retry_failed_job(
        self,
        job_uuid: str,
        *,
        idempotency_key: str,
    ) -> CreatedJob:
        """Create one replay-safe fresh attempt from a failed/cancelled job."""

        retry_key = idempotency_key.strip()
        if not retry_key or len(retry_key) > 128:
            raise ValueError("A valid retry idempotency key is required.")

        job = self._visible_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        status = JobStatus(job.status)
        if status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            raise OperationNotRetryableError(
                "Only failed or cancelled extraction jobs can be retried."
            )

        payload = dict(job.request_json or {})
        fingerprint = extraction_request_fingerprint(
            {
                "document_sha256": str(payload.get("document_sha256") or "").lower(),
                "requested_policy_type": str(payload.get("requested_policy_type") or ""),
                "force_refresh": bool(payload.get("force_refresh")),
                "retry_of": job.job_uuid,
            }
        )
        existing = (
            self.session.query(Job)
            .filter(
                Job.actor_user_id == (self.actor.user_id if self.actor else None),
                Job.idempotency_key == retry_key,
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

        source = self.operations.source_artifact_for_job(job)
        unavailable_reason = self._retry_unavailable_reason(job, source)
        if unavailable_reason:
            raise OperationNotRetryableError(unavailable_reason)
        assert source is not None
        try:
            content = self.artifact_store.get(str(source.storage_key))
        except Exception:
            raise OperationNotRetryableError(
                "The original PDF could not be read for retry. Upload it again."
            ) from None

        new_job, created = self.operations.create_with_outbox(
            job_type=EXTRACTION_PROCESS_PDF_JOB_TYPE,
            request_json={
                "artifact_uuid": "",
                "document_sha256": str(source.sha256),
                "requested_policy_type": payload.get("requested_policy_type", ""),
                "force_refresh": payload.get("force_refresh", False),
                "display_filename": payload.get("display_filename", ""),
                "retry_of": job.job_uuid,
            },
            request_fingerprint=fingerprint,
            idempotency_key=retry_key,
            audit_action="extraction.job_requested",
            audit_category="extraction",
        )
        if not created:
            return CreatedJob(snapshot=self.operations.snapshot(new_job), created=False)

        now = datetime.utcnow()
        new_storage_key = f"extractions/{new_job.job_uuid}/retry_source.pdf"
        stored = self.artifact_store.put(
            new_storage_key, content, content_type=str(source.content_type)
        )
        artifact_uuid = str(uuid4())
        new_artifact = Artifact(
            artifact_uuid=artifact_uuid,
            job_id=new_job.id,
            result_slot="source",
            kind="pdf_upload",
            purpose=ArtifactPurpose.PROCESSING.value,
            status=ArtifactStatus.READY.value,
            storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
            storage_key=new_storage_key,
            content_type=str(source.content_type),
            filename=str(source.filename),
            byte_count=stored.size_bytes,
            sha256=stored.checksum_sha256,
            created_at=now,
            ready_at=now,
            expires_at=now + DEFAULT_SOURCE_ARTIFACT_TTL,
        )
        self.session.add(new_artifact)
        self.session.flush()
        request_json = dict(new_job.request_json or {})
        request_json["artifact_uuid"] = artifact_uuid
        new_job.request_json = request_json
        self.session.flush()
        AuditService(self.session).record(
            "extraction.job_retry_requested",
            category="extraction",
            outcome="accepted",
            actor=self.actor,
            object_type="job",
            object_id=str(new_job.job_uuid),
            metadata={"source_job_uuid": job.job_uuid, "source_status": status.value},
            commit=False,
        )
        return CreatedJob(snapshot=self.operations.snapshot(new_job), created=True)

    def _retry_unavailable_reason(self, job: Job, source: Artifact | None) -> str:
        status = JobStatus(job.status)
        if status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            return "Only failed or cancelled extraction jobs can be retried."
        if source is None or source.status == ArtifactStatus.REJECTED.value:
            return "The original PDF is no longer available for retry. Upload it again."
        if source.expires_at is not None and source.expires_at <= datetime.utcnow():
            return "The original PDF has expired. Upload it again."
        try:
            self.artifact_store.stat(str(source.storage_key))
        except Exception:
            return "The original PDF could not be read for retry. Upload it again."
        return ""

    def _job_detail(self, job: Job) -> ExtractionJobDetail:
        source = self.operations.source_artifact_for_job(job)
        result = self.operations.result_artifact_for_job(job)
        summary = dict(job.result_summary_json or {})
        run_id = summary.get("extraction_run_id")
        retry_unavailable_reason = self._retry_unavailable_reason(job, source)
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
            can_retry=not retry_unavailable_reason,
            retry_unavailable_reason=retry_unavailable_reason,
        )

    def get_review_for_job(
        self, job_uuid: str, *, confidence_filter: str = ""
    ) -> ExtractionReviewRead | None:
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = (
            source is not None and source.status == ArtifactStatus.READY.value
        )
        document_href = (
            f"/policies/process/jobs/{job.job_uuid}/document" if has_source_document else None
        )
        summary = dict(job.result_summary_json or {})
        run_id_raw = summary.get("extraction_run_id")
        extraction_run_id = int(run_id_raw) if run_id_raw is not None else None
        disposition = summary.get("review_disposition")
        disposition_str = str(disposition) if disposition else None
        review_policy_id = summary.get("policy_id")
        try:
            review_policy_id_int = (
                int(review_policy_id) if review_policy_id is not None else None
            )
        except (TypeError, ValueError):
            review_policy_id_int = None
        save_key = str(uuid4())
        skip_key = str(uuid4())

        loaded = self._load_result_payload(job)
        if loaded is None:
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
                review_disposition=disposition_str,
                review_policy_id=review_policy_id_int,
                save_idempotency_key=save_key,
                skip_idempotency_key=skip_key,
            )
        payload, load_error = loaded
        if payload is None:
            return build_extraction_review_read(
                job_uuid=str(job.job_uuid),
                display_filename=display_filename,
                extraction_run_id=extraction_run_id,
                data=None,
                preview=None,
                available=False,
                unavailable_reason=load_error
                or "The review snapshot could not be loaded. Re-upload the PDF to retry.",
                review_disposition=disposition_str,
                review_policy_id=review_policy_id_int,
                save_idempotency_key=save_key,
                skip_idempotency_key=skip_key,
            )
        return self._build_hydrated_review(
            job,
            payload=payload,
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            disposition_str=disposition_str,
            review_policy_id_int=review_policy_id_int,
            save_key=save_key,
            skip_key=skip_key,
            confidence_filter=confidence_filter,
            has_source_document=has_source_document,
            document_href=document_href,
        )

    def get_source_document(self, job_uuid: str) -> tuple[bytes, str, str] | None:
        """Return (content, filename, content_type) for the owner-scoped promoted source PDF."""
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        if source is None or source.status != ArtifactStatus.READY.value:
            return None
        try:
            content = self.artifact_store.get(str(source.storage_key))
        except Exception:
            return None
        filename = str(source.filename or "document.pdf")
        content_type = str(source.content_type or "application/pdf")
        return content, filename, content_type

    def oldest_pending_review_job_uuid(
        self, *, exclude_job_uuid: str | None = None
    ) -> str | None:
        """Return the oldest still-outstanding review job for Save & Next, if any."""
        actor_user_id = self.actor.user_id if self.actor else None
        candidates = (
            self.session.query(Job)
            .filter(
                Job.job_type.in_(tuple(SUPPORTED_EXTRACTION_JOB_TYPES)),
                Job.actor_user_id == actor_user_id,
                Job.status == JobStatus.SUCCEEDED.value,
            )
            .order_by(Job.created_at.asc(), Job.id.asc())
            .limit(50)
            .all()
        )
        for job in candidates:
            if exclude_job_uuid and str(job.job_uuid) == exclude_job_uuid:
                continue
            summary = dict(job.result_summary_json or {})
            if summary.get("review_disposition"):
                continue
            result = self.operations.result_artifact_for_job(job)
            if result is None or result.status != ArtifactStatus.READY.value:
                continue
            return str(job.job_uuid)
        return None

    def upsert_review_draft(
        self,
        job_uuid: str,
        *,
        expected_draft_version: int,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
        match_meta: Mapping[str, object] | None = None,
    ) -> ExtractionReviewRead:
        job = self._require_succeeded_job(job_uuid)
        summary = dict(job.result_summary_json or {})
        if summary.get("review_disposition"):
            raise ApplicationValidationError(
                "Review drafts cannot be updated after the review is completed.",
            )
        loaded = self._load_result_payload(job)
        if loaded is None or loaded[0] is None:
            raise ApplicationValidationError(
                loaded[1] if loaded else "This job has no durable review snapshot.",
            )

        current_version = int(summary.get("review_draft_version") or 0)
        try:
            expected = int(expected_draft_version)
        except (TypeError, ValueError):
            expected = -1
        if expected != current_version:
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )

        overrides = normalize_policy_overrides(policy_overrides)
        prior_draft = self._load_review_draft_payload(job) or {}
        if policy_overrides is None and isinstance(prior_draft.get("policy_overrides"), dict):
            overrides = normalize_policy_overrides(prior_draft.get("policy_overrides") or {})

        flags = {
            "vehicles": False,
            "drivers": False,
            "coverages": False,
            "interests": False,
        }
        vehicle_drafts: list[dict[str, str]] = []
        driver_drafts: list[dict[str, str]] = []
        coverage_drafts: list[dict[str, str]] = []
        interest_drafts: list[dict[str, str]] = []
        has_collection_update = False
        if collection_overrides is not None:
            if collection_overrides.vehicles is not None:
                has_collection_update = True
                flags["vehicles"] = True
                vehicle_drafts = list(collection_overrides.vehicle_drafts)
            if collection_overrides.drivers is not None:
                has_collection_update = True
                flags["drivers"] = True
                driver_drafts = list(collection_overrides.driver_drafts)
            if collection_overrides.coverages is not None:
                has_collection_update = True
                flags["coverages"] = True
                coverage_drafts = list(collection_overrides.coverage_drafts)
            if collection_overrides.interests is not None:
                has_collection_update = True
                flags["interests"] = True
                interest_drafts = list(collection_overrides.interest_drafts)

        if not has_collection_update and prior_draft:
            prior_flags = prior_draft.get("collection_flags")
            if isinstance(prior_flags, dict):
                flags = {
                    "vehicles": bool(prior_flags.get("vehicles")),
                    "drivers": bool(prior_flags.get("drivers")),
                    "coverages": bool(prior_flags.get("coverages")),
                    "interests": bool(prior_flags.get("interests")),
                }
            vehicle_drafts = list(prior_draft.get("vehicle_drafts") or [])
            driver_drafts = list(prior_draft.get("driver_drafts") or [])
            coverage_drafts = list(prior_draft.get("coverage_drafts") or [])
            interest_drafts = list(prior_draft.get("interest_drafts") or [])

        prior_match = (
            prior_draft.get("match_meta")
            if isinstance(prior_draft.get("match_meta"), dict)
            else {}
        )
        next_match = dict(prior_match)
        if match_meta is not None:
            next_match.update({str(k): v for k, v in match_meta.items()})

        draft_payload = {
            "policy_overrides": overrides,
            "collection_flags": flags,
            "vehicle_drafts": vehicle_drafts,
            "driver_drafts": driver_drafts,
            "coverage_drafts": coverage_drafts,
            "interest_drafts": interest_drafts,
            "match_meta": next_match,
        }
        new_version = current_version + 1
        self._write_review_draft_artifact(job, draft_payload, version=new_version)
        review = self.get_review_for_job(job_uuid)
        if review is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        return review

    def discard_review_draft(self, job_uuid: str) -> ExtractionReviewRead:
        job = self._require_succeeded_job(job_uuid)
        summary = dict(job.result_summary_json or {})
        if summary.get("review_disposition"):
            raise ApplicationValidationError(
                "Review drafts cannot be discarded after the review is completed.",
            )
        self._clear_review_draft(job)
        review = self.get_review_for_job(job_uuid)
        if review is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        return review

    def save_review_for_job(
        self,
        job_uuid: str,
        *,
        idempotency_key: str,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
        duplicate_action: str | None = None,
        confirm_existing_update: bool = False,
        confirm_customer_id: int | None = None,
        deny_customer_match: bool = False,
        commercial_owner_name: str = "",
        create_customer_name: str = "",
        related_policy_id: int | None = None,
        relationship_type: str | None = None,
    ) -> ReviewDispositionResult:
        key = self._require_idempotency_key(idempotency_key)
        job = self._require_succeeded_job(job_uuid)
        existing = self._replay_or_conflict_disposition(job, key, expected_actions=("saved", "noop_acknowledged"))
        if existing is not None:
            return existing

        loaded = self._load_result_payload(job)
        if loaded is None or loaded[0] is None:
            raise ApplicationValidationError(
                loaded[1] if loaded else "This job has no durable review snapshot.",
            )
        artifact = dict(loaded[0])
        if artifact.get("extractable") is False:
            raise ApplicationValidationError(
                "This document is not extractable. Discard it instead of saving.",
                field_errors=(FieldError("extractable", "Save is not available."),),
            )
        artifact = self._inject_run_identity(job, artifact)
        original = copy.deepcopy(artifact)

        draft = self._load_review_draft_payload(job)
        merged_policy: dict[str, str] = {}
        if draft is not None:
            draft_policy = draft.get("policy_overrides")
            if isinstance(draft_policy, dict):
                merged_policy.update(
                    normalize_policy_overrides(
                        {str(k): v for k, v in draft_policy.items()}
                    )
                )
        form_policy = normalize_policy_overrides(policy_overrides)
        merged_policy.update(form_policy)

        draft_collections = (
            collection_overrides_from_draft_payload(draft) if draft is not None else None
        )
        merged_collections = merge_collection_overrides_for_save(
            draft_collections,
            collection_overrides,
        )

        reviewed = (
            apply_policy_overrides(artifact, merged_policy)
            if merged_policy
            else copy.deepcopy(artifact)
        )
        if merged_collections is not None:
            if merged_collections.has_errors:
                raise_collection_validation_error(merged_collections)
            reviewed = apply_collection_overrides(reviewed, merged_collections)

        match_meta = draft.get("match_meta") if isinstance(draft, dict) else None
        if not isinstance(match_meta, dict):
            match_meta = {}
        action = (duplicate_action or match_meta.get("duplicate_action") or "").strip() or None
        confirm_id = confirm_customer_id
        if confirm_id is None and match_meta.get("confirm_customer_id") is not None:
            try:
                confirm_id = int(match_meta["confirm_customer_id"])
            except (TypeError, ValueError):
                confirm_id = None
        deny = deny_customer_match or bool(match_meta.get("deny_customer_match"))
        owner = (commercial_owner_name or str(match_meta.get("commercial_owner_name") or "")).strip()
        create_name = (create_customer_name or str(match_meta.get("create_customer_name") or "")).strip()
        if create_name:
            name_parts = create_name.split()
            if len(name_parts) < 2:
                raise ApplicationValidationError(
                    "New servicing customer requires first and last name.",
                    field_errors=(
                        FieldError("new_customer_first_name", "First name and last name are required."),
                        FieldError("new_customer_last_name", "First name and last name are required."),
                    ),
                )
            create_name = " ".join(name_parts)
        selected_customer_actions = sum((confirm_id is not None, deny, bool(create_name)))
        if selected_customer_actions > 1:
            raise ApplicationValidationError(
                "Choose one customer action: existing customer, new servicing customer, or save without customer."
            )
        if confirm_id is not None:
            reviewed["_review_confirm_customer_id"] = int(confirm_id)
        if deny:
            reviewed["_review_confirm_customer_id"] = None
            reviewed["_review_deny_customer_match"] = True
        if owner:
            reviewed["_review_commercial_owner_name"] = owner
        if create_name:
            reviewed["_review_create_customer_name"] = create_name

        representation, prep_outcome, prep_started = self._prepare_document_core_representation(
            job,
            reviewed,
        )

        review = PolicyReviewService(self.session, actor=self.actor)
        preview = review.preview(reviewed)

        if related_policy_id and relationship_type:
            success, message = review.save_with_relationship(
                reviewed,
                int(related_policy_id),
                str(relationship_type),
                commit=False,
            )
            if not success:
                raise ApplicationValidationError(message or "Related policy save failed.")
            policy_id = self._resolve_policy_id_after_save(
                job,
                reviewed,
                preview=preview,
                disposition="saved",
            )
            self._stamp_review_disposition(
                job,
                disposition="saved",
                idempotency_key=key,
                policy_id=policy_id,
                message=message or "Saved with relationship.",
            )
            core_outcome = self._maybe_persist_document_core_after_save(
                job,
                reviewed,
                disposition="saved",
                representation=representation,
                prep_outcome=prep_outcome,
                prep_started=prep_started,
            )
            self._maybe_persist_candidates_after_save(
                reviewed,
                core_outcome=core_outcome,
                representation=representation,
            )
            return ReviewDispositionResult(
                job_uuid=str(job.job_uuid),
                disposition="saved",
                message=message or "Saved with relationship.",
                policy_id=policy_id,
                created=True,
                success=True,
            )

        if (
            action == "create_new"
            and preview.has_existing_policy
            and preview.duplicate_info.get("status")
            in {"exact_policy_match", "exact_number_carrier_conflict"}
        ):
            raise ApplicationValidationError(
                "Cannot create a new policy with the same policy number. "
                "Edit the policy number or update the existing policy.",
                field_errors=(
                    FieldError(
                        "duplicate_action",
                        "Create as new is blocked while the policy number matches an existing record.",
                    ),
                ),
            )

        is_changed_existing_update = bool(
            preview.has_existing_policy
            and preview.diff_preview is not None
            and preview.diff_preview.get("is_changed")
            and (action or "update_existing") == "update_existing"
        )
        if is_changed_existing_update and not confirm_existing_update:
            raise ApplicationValidationError(
                "Review the differences and confirm the existing-policy update before saving.",
                field_errors=(
                    FieldError(
                        "confirm_existing_update",
                        "Required before an existing policy can be updated.",
                    ),
                ),
            )

        result = review.save_reviewed(
            reviewed,
            original_extraction_result=original,
            has_existing_policy=preview.has_existing_policy,
            duplicate_action=action,
            commit=False,
        )
        if not result.success:
            raise ApplicationValidationError(
                result.message or "The extraction could not be saved.",
            )

        disposition = "saved"
        if (
            preview.has_existing_policy
            and preview.duplicate_info.get("status") == "exact_policy_match"
            and preview.diff_preview is not None
            and not preview.diff_preview.get("is_changed")
            and (action or "update_existing") == "update_existing"
            and "customer assignment" not in (result.message or "").casefold()
        ):
            disposition = "noop_acknowledged"

        if disposition == "noop_acknowledged":
            self._after_noop_match_recorded(job, reviewed)
        policy_id = self._resolve_policy_id_after_save(
            job,
            reviewed,
            preview=preview,
            disposition=disposition,
        )
        message = result.message or (
            "No changes detected — the extracted document matches the current policy."
            if disposition == "noop_acknowledged"
            else "Saved successfully."
        )
        self._stamp_review_disposition(
            job,
            disposition=disposition,
            idempotency_key=key,
            policy_id=policy_id,
            message=message,
        )
        core_outcome = self._maybe_persist_document_core_after_save(
            job,
            reviewed,
            disposition=disposition,
            representation=representation,
            prep_outcome=prep_outcome,
            prep_started=prep_started,
        )
        self._maybe_persist_candidates_after_save(
            reviewed,
            core_outcome=core_outcome,
            representation=representation,
        )
        self._dispose_extraction_artifacts(job)
        return ReviewDispositionResult(
            job_uuid=str(job.job_uuid),
            disposition=disposition,
            message=message,
            policy_id=policy_id,
            created=True,
            success=True,
        )

    def _after_noop_match_recorded(self, job: Job, reviewed: Mapping[str, object]) -> None:
        """Failure-injection seam; caller UnitOfWork owns no-op persistence."""
        return None

    def skip_review_for_job(
        self,
        job_uuid: str,
        *,
        idempotency_key: str,
    ) -> ReviewDispositionResult:
        key = self._require_idempotency_key(idempotency_key)
        job = self._require_succeeded_job(job_uuid)
        existing = self._replay_or_conflict_disposition(job, key, expected_actions=("discarded",))
        if existing is not None:
            return existing

        loaded = self._load_result_payload(job)
        if loaded is None or loaded[0] is None:
            raise ApplicationValidationError(
                loaded[1] if loaded else "This job has no durable review snapshot.",
            )

        message = "Review discarded without saving."
        self._stamp_review_disposition(
            job,
            disposition="discarded",
            idempotency_key=key,
            policy_id=None,
            message=message,
        )
        self._dispose_extraction_artifacts(job)
        return ReviewDispositionResult(
            job_uuid=str(job.job_uuid),
            disposition="discarded",
            message=message,
            policy_id=None,
            created=True,
            success=True,
        )

    def _dispose_extraction_artifacts(self, job: Job) -> None:
        """Delete every transient artifact associated with one extraction job.

        This service is invoked only after a terminal review decision or an
        explicit failed-job discard. It intentionally does not touch artifacts
        belonging to reports, COIs, or any other job type.
        """
        artifacts = (
            self.session.query(Artifact)
            .filter(Artifact.job_id == job.id)
            .order_by(Artifact.id.asc())
            .all()
        )
        for artifact in artifacts:
            if artifact.status == ArtifactStatus.DELETED.value:
                continue
            self.operations.mark_artifact_expired(int(artifact.id))
            try:
                self.artifact_store.delete(str(artifact.storage_key))
            except ArtifactNotFoundError:
                pass
            except Exception:
                logger.exception(
                    "Failed to delete extraction artifact job_uuid=%s artifact_id=%s",
                    job.job_uuid,
                    artifact.id,
                )
                self.operations.record_artifact_delete_error(
                    int(artifact.id), error_code="store_delete_failed"
                )
                continue
            self.operations.mark_artifact_deleted(int(artifact.id))

    def _require_idempotency_key(self, idempotency_key: str) -> str:
        key = (idempotency_key or "").strip()
        if not key or len(key) > 128:
            raise ApplicationValidationError(
                "A valid idempotency key is required.",
                field_errors=(FieldError("idempotency_key", "Required."),),
            )
        return key

    def _require_succeeded_job(self, job_uuid: str) -> Job:
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        if job.status != JobStatus.SUCCEEDED.value:
            raise ApplicationValidationError(
                "Review actions are only available after extraction succeeds.",
            )
        return job

    def _replay_or_conflict_disposition(
        self,
        job: Job,
        idempotency_key: str,
        *,
        expected_actions: tuple[str, ...],
    ) -> ReviewDispositionResult | None:
        summary = dict(job.result_summary_json or {})
        disposition = summary.get("review_disposition")
        if not disposition:
            return None
        disposition_str = str(disposition)
        if disposition_str not in TERMINAL_REVIEW_DISPOSITIONS:
            return None
        prior_key = str(summary.get("review_idempotency_key") or "")
        if prior_key == idempotency_key and disposition_str in expected_actions:
            policy_id = summary.get("policy_id")
            try:
                policy_id_int = int(policy_id) if policy_id is not None else None
            except (TypeError, ValueError):
                policy_id_int = None
            return ReviewDispositionResult(
                job_uuid=str(job.job_uuid),
                disposition=disposition_str,
                message=str(summary.get("review_message") or "Already completed."),
                policy_id=policy_id_int,
                created=False,
                success=True,
            )
        raise IdempotencyConflictError(
            "This extraction review was already completed with a different action or key.",
        )

    def _build_hydrated_review(
        self,
        job: Job,
        *,
        payload: dict,
        display_filename: str,
        extraction_run_id: int | None,
        disposition_str: str | None,
        review_policy_id_int: int | None,
        save_key: str,
        skip_key: str,
        policy_field_errors: Mapping[str, str] | None = None,
        submitted_collections: ReviewCollectionOverrides | None = None,
        skip_server_draft: bool = False,
        confidence_filter: str = "",
        has_source_document: bool = False,
        document_href: str | None = None,
        original_data: Mapping | None = None,
        selected_duplicate_action: str = "",
        confirm_customer_id: int | None = None,
        deny_customer_match: bool = False,
        commercial_owner_name: str = "",
    ) -> ExtractionReviewRead:
        summary = dict(job.result_summary_json or {})
        draft = (
            None
            if disposition_str or skip_server_draft
            else self._load_review_draft_payload(job)
        )
        draft_version = 0
        has_draft = False
        try:
            draft_version = int(summary.get("review_draft_version") or 0)
        except (TypeError, ValueError):
            draft_version = 0
        if skip_server_draft:
            has_draft = draft_version > 0
        hydrated = payload
        override_vehicle_drafts = None
        override_driver_drafts = None
        override_coverage_drafts = None
        override_interest_drafts = None
        vehicle_editor_errors = None
        driver_editor_errors = None
        coverage_editor_errors = None
        interest_editor_errors = None
        collection_editor_error = ""
        draft_confirm_customer_id = confirm_customer_id
        draft_deny = deny_customer_match
        draft_owner = commercial_owner_name
        draft_duplicate_action = selected_duplicate_action

        if draft is not None:
            has_draft = draft_version > 0
            draft_policy = draft.get("policy_overrides")
            if isinstance(draft_policy, dict) and draft_policy:
                hydrated = apply_policy_overrides(
                    payload,
                    normalize_policy_overrides(
                        {str(k): v for k, v in draft_policy.items()}
                    ),
                )
            flags = draft.get("collection_flags") if isinstance(draft.get("collection_flags"), dict) else {}
            if flags.get("vehicles"):
                override_vehicle_drafts = list(draft.get("vehicle_drafts") or [])
            if flags.get("drivers"):
                override_driver_drafts = list(draft.get("driver_drafts") or [])
            if flags.get("coverages"):
                override_coverage_drafts = list(draft.get("coverage_drafts") or [])
            if flags.get("interests"):
                override_interest_drafts = list(draft.get("interest_drafts") or [])
            match_meta = draft.get("match_meta") if isinstance(draft.get("match_meta"), dict) else {}
            if draft_confirm_customer_id is None and match_meta.get("confirm_customer_id") is not None:
                try:
                    draft_confirm_customer_id = int(match_meta["confirm_customer_id"])
                except (TypeError, ValueError):
                    draft_confirm_customer_id = None
            if not draft_deny:
                draft_deny = bool(match_meta.get("deny_customer_match"))
            if not draft_owner:
                draft_owner = str(match_meta.get("commercial_owner_name") or "")
            if not draft_duplicate_action:
                draft_duplicate_action = str(match_meta.get("duplicate_action") or "")
        elif not skip_server_draft:
            draft_version = 0
            has_draft = False

        if submitted_collections is not None:
            if submitted_collections.vehicles is not None:
                override_vehicle_drafts = list(submitted_collections.vehicle_drafts)
                vehicle_editor_errors = submitted_collections.vehicle_errors
            if submitted_collections.drivers is not None:
                override_driver_drafts = list(submitted_collections.driver_drafts)
                driver_editor_errors = submitted_collections.driver_errors
            if submitted_collections.coverages is not None:
                override_coverage_drafts = list(submitted_collections.coverage_drafts)
                coverage_editor_errors = submitted_collections.coverage_errors
            if submitted_collections.interests is not None:
                override_interest_drafts = list(submitted_collections.interest_drafts)
                interest_editor_errors = submitted_collections.interest_errors
            collection_editor_error = submitted_collections.collection_error or ""

        review_svc = PolicyReviewService(self.session, actor=self.actor)
        preview = review_svc.preview(hydrated)
        resolved = CustomerResolver(self.session).resolve(hydrated)
        customer_match = build_customer_match_summary(
            resolved,
            confirmed_customer_id=draft_confirm_customer_id,
            denied=draft_deny,
            commercial_owner_name=draft_owner,
        )
        related = ()
        if preview.duplicate_info.get("status") in {
            "possible_related_policy",
            "no_match",
            "missing_policy_number",
        }:
            related = build_related_policy_summaries(
                review_svc.queries.find_related_policies(hydrated)
            )
        return build_extraction_review_read(
            job_uuid=str(job.job_uuid),
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            data=hydrated,
            preview=preview,
            available=True,
            review_disposition=disposition_str,
            review_policy_id=review_policy_id_int,
            save_idempotency_key=save_key,
            skip_idempotency_key=skip_key,
            draft_version=draft_version,
            has_draft=has_draft,
            policy_field_errors=policy_field_errors,
            override_vehicle_drafts=override_vehicle_drafts,
            override_driver_drafts=override_driver_drafts,
            override_coverage_drafts=override_coverage_drafts,
            override_interest_drafts=override_interest_drafts,
            vehicle_editor_errors=vehicle_editor_errors,
            driver_editor_errors=driver_editor_errors,
            coverage_editor_errors=coverage_editor_errors,
            interest_editor_errors=interest_editor_errors,
            collection_editor_error=collection_editor_error,
            original_data=original_data if original_data is not None else payload,
            confidence_filter=confidence_filter,
            has_source_document=has_source_document,
            document_href=document_href,
            customer_match=customer_match,
            related_policies=related,
            selected_duplicate_action=draft_duplicate_action,
        )

    def build_review_with_submitted_values(
        self,
        job_uuid: str,
        *,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
        policy_field_errors: Mapping[str, str] | None = None,
    ) -> ExtractionReviewRead | None:
        """Rebuild review UI preserving submitted values (409/422 paths)."""
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = (
            source is not None and source.status == ArtifactStatus.READY.value
        )
        document_href = (
            f"/policies/process/jobs/{job.job_uuid}/document" if has_source_document else None
        )
        summary = dict(job.result_summary_json or {})
        run_id_raw = summary.get("extraction_run_id")
        extraction_run_id = int(run_id_raw) if run_id_raw is not None else None
        disposition = summary.get("review_disposition")
        disposition_str = str(disposition) if disposition else None
        review_policy_id = summary.get("policy_id")
        try:
            review_policy_id_int = (
                int(review_policy_id) if review_policy_id is not None else None
            )
        except (TypeError, ValueError):
            review_policy_id_int = None
        loaded = self._load_result_payload(job)
        if loaded is None or loaded[0] is None:
            return self.get_review_for_job(job_uuid)
        original_payload = dict(loaded[0])
        payload = dict(loaded[0])
        try:
            form_policy = normalize_policy_overrides(policy_overrides)
        except ApplicationValidationError:
            form_policy = {
                str(k): "" if v is None else str(v)
                for k, v in (policy_overrides or {}).items()
                if str(k) in ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS
            }
        if form_policy:
            payload = apply_policy_overrides(payload, form_policy)
        return self._build_hydrated_review(
            job,
            payload=payload,
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            disposition_str=disposition_str,
            review_policy_id_int=review_policy_id_int,
            save_key=str(uuid4()),
            skip_key=str(uuid4()),
            policy_field_errors=policy_field_errors,
            submitted_collections=collection_overrides,
            skip_server_draft=True,
            has_source_document=has_source_document,
            document_href=document_href,
            original_data=original_payload,
        )

    def _load_result_payload(
        self, job: Job
    ) -> tuple[dict | None, str | None] | None:
        result = self.operations.result_artifact_for_job(job)
        if result is None or result.status != ArtifactStatus.READY.value:
            return None
        try:
            raw = self.artifact_store.get(str(result.storage_key))
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            return (
                None,
                "The review snapshot could not be loaded. Re-upload the PDF to retry.",
            )
        if not isinstance(payload, dict):
            return (None, "The review snapshot is invalid. Re-upload the PDF.")
        return (payload, None)

    def _load_review_draft_payload(self, job: Job) -> dict | None:
        artifact = self.operations.draft_artifact_for_job(job)
        if artifact is None or artifact.status != ArtifactStatus.READY.value:
            return None
        if artifact.expires_at is not None and artifact.expires_at <= datetime.utcnow():
            return None
        try:
            raw = self.artifact_store.get(str(artifact.storage_key))
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        return payload

    def _write_review_draft_artifact(
        self,
        job: Job,
        draft_payload: dict,
        *,
        version: int,
    ) -> None:
        now = datetime.utcnow()
        body = json.dumps(draft_payload, ensure_ascii=True, default=str).encode("utf-8")
        storage_key = f"extractions/{job.job_uuid}/review_draft_v{int(version)}.json"
        stored = self.artifact_store.put(
            storage_key,
            body,
            content_type="application/json",
        )
        expires_at = now + DEFAULT_RESULT_ARTIFACT_TTL
        existing = self.operations.draft_artifact_for_job(job)
        previous_key = str(existing.storage_key) if existing is not None else None
        if existing is None:
            artifact_uuid = str(uuid4())
            self.operations.attach_ready_artifact(
                job,
                artifact_uuid=artifact_uuid,
                storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
                storage_key=storage_key,
                filename="extraction_review_draft.json",
                content_type="application/json",
                byte_count=stored.size_bytes,
                sha256=stored.checksum_sha256,
                expires_at=expires_at,
                kind="extraction_review_draft",
                purpose=ArtifactPurpose.PROCESSING,
                result_slot="review_draft",
            )
            summary_artifact_uuid = artifact_uuid
        else:
            existing.status = ArtifactStatus.READY.value
            existing.storage_backend = getattr(
                self.artifact_store, "backend_name", existing.storage_backend
            )
            existing.storage_key = storage_key
            existing.filename = "extraction_review_draft.json"
            existing.content_type = "application/json"
            existing.byte_count = stored.size_bytes
            existing.sha256 = stored.checksum_sha256
            existing.ready_at = now
            existing.expires_at = expires_at
            existing.deleted_at = None
            existing.delete_error_code = None
            existing.kind = "extraction_review_draft"
            self.session.flush()
            summary_artifact_uuid = str(existing.artifact_uuid)

        if previous_key and previous_key != storage_key:
            try:
                self.artifact_store.delete(previous_key)
            except Exception:
                pass

        summary = dict(job.result_summary_json or {})
        summary["review_draft_version"] = int(version)
        summary["review_draft_updated_at"] = now.isoformat(timespec="seconds") + "Z"
        summary["review_draft_artifact_uuid"] = summary_artifact_uuid
        job.result_summary_json = summary
        self.session.flush()

    def _clear_review_draft(self, job: Job) -> None:
        artifact = self.operations.draft_artifact_for_job(job)
        if artifact is not None:
            try:
                self.artifact_store.delete(str(artifact.storage_key))
            except Exception:
                pass
            self.session.delete(artifact)
            self.session.flush()
        summary = dict(job.result_summary_json or {})
        summary.pop("review_draft_version", None)
        summary.pop("review_draft_updated_at", None)
        summary.pop("review_draft_artifact_uuid", None)
        job.result_summary_json = summary
        self.session.flush()

    def _inject_run_identity(self, job: Job, payload: dict) -> dict:
        enriched = dict(payload)
        summary = dict(job.result_summary_json or {})
        run_id = enriched.get("_extraction_run_id") or summary.get("extraction_run_id")
        if run_id is not None and "_extraction_run_id" not in enriched:
            try:
                enriched["_extraction_run_id"] = int(run_id)
            except (TypeError, ValueError):
                pass
        source_sha = enriched.get("_source_document_sha256") or (
            (job.request_json or {}).get("document_sha256")
        )
        if source_sha and "_source_document_sha256" not in enriched:
            enriched["_source_document_sha256"] = str(source_sha)
        source = self.operations.source_artifact_for_job(job)
        if source is not None and "_source_document_sha256" not in enriched:
            enriched["_source_document_sha256"] = str(source.sha256)
        return enriched

    def _resolve_policy_id_after_save(
        self,
        job: Job,
        payload: dict,
        *,
        preview,
        disposition: str,
    ) -> int | None:
        if disposition == "noop_acknowledged":
            existing = preview.duplicate_info.get("existing_policy_id")
            try:
                return int(existing) if existing is not None else None
            except (TypeError, ValueError):
                return None
        run_id = payload.get("_extraction_run_id") or (job.result_summary_json or {}).get(
            "extraction_run_id"
        )
        if run_id is not None:
            run = self.session.get(ExtractionRun, int(run_id))
            if run is not None and run.policy_id is not None:
                return int(run.policy_id)
        existing = preview.duplicate_info.get("existing_policy_id")
        try:
            return int(existing) if existing is not None else None
        except (TypeError, ValueError):
            return None

    def _prepare_document_core_representation(
        self,
        job: Job,
        reviewed: Mapping[str, object],
    ) -> tuple[
        DocumentRepresentation | None,
        DocumentCorePersistenceOutcome | None,
        float | None,
    ]:
        """Fetch and re-parse source bytes before the save write path (shadow only)."""
        if self.document_core_persistence_mode != "shadow":
            return None, None, None

        started = time.perf_counter()
        try:
            source = self.operations.source_artifact_for_job(job)
            if source is None:
                return None, DocumentCorePersistenceOutcome(
                    status="skipped",
                    reason_code="artifact_unavailable",
                    duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
                ), started

            expected_sha = str(reviewed.get("_source_document_sha256") or "").strip().lower()
            artifact_sha = str(source.sha256 or "").strip().lower()
            if not expected_sha or artifact_sha != expected_sha:
                return None, DocumentCorePersistenceOutcome(
                    status="skipped",
                    reason_code="sha256_mismatch",
                    duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
                ), started

            try:
                content = self.artifact_store.get(str(source.storage_key))
            except Exception:
                return None, DocumentCorePersistenceOutcome(
                    status="skipped",
                    reason_code="artifact_unavailable",
                    duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
                ), started

            content_sha = hashlib.sha256(content).hexdigest().lower()
            if content_sha != expected_sha:
                return None, DocumentCorePersistenceOutcome(
                    status="skipped",
                    reason_code="sha256_mismatch",
                    duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
                ), started

            representation = process_document_core(
                SourceDocumentInput(
                    source=SourceDocument(sha256=expected_sha),
                    content=content,
                )
            )
            return representation, None, started
        except DocumentCoreProcessorError:
            return None, DocumentCorePersistenceOutcome(
                status="failed",
                reason_code="parse_failed",
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            ), started
        except Exception:
            return None, DocumentCorePersistenceOutcome(
                status="failed",
                reason_code="parse_failed",
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            ), started

    def _maybe_persist_document_core_after_save(
        self,
        job: Job,
        reviewed: Mapping[str, object],
        *,
        disposition: str,
        representation: DocumentRepresentation | None,
        prep_outcome: DocumentCorePersistenceOutcome | None,
        prep_started: float | None,
    ) -> DocumentCorePersistenceOutcome | None:
        """Persist document-core rows after a successful save; never raise to callers."""
        if self.document_core_persistence_mode != "shadow":
            return None
        try:
            outcome = self._document_core_persistence_outcome_after_save(
                reviewed,
                disposition=disposition,
                representation=representation,
                prep_outcome=prep_outcome,
                prep_started=prep_started,
            )
            self._persist_document_core_persistence_telemetry(outcome, representation)
            return outcome
        except Exception:
            logger.debug(
                "document_core_persistence containment swallowed an unexpected error",
                exc_info=True,
            )
            return None

    def _maybe_persist_candidates_after_save(
        self,
        reviewed: Mapping[str, object],
        *,
        core_outcome: DocumentCorePersistenceOutcome | None,
        representation: DocumentRepresentation | None,
    ) -> None:
        """Persist field candidates after document-core persist; never raise."""
        if self.candidate_persistence_mode != "shadow":
            return
        try:
            context = self._resolve_candidate_persistence_context(
                reviewed,
                core_outcome=core_outcome,
                representation=representation,
            )
            for spec in CANDIDATE_PERSISTENCE_SPECS:
                try:
                    outcome = self._candidate_persistence_outcome_for_spec(
                        context, spec=spec
                    )
                    self._persist_candidate_persistence_telemetry(outcome)
                except Exception:
                    logger.debug(
                        "candidate_persistence field containment swallowed an unexpected error",
                        exc_info=True,
                    )
        except Exception:
            logger.debug(
                "candidate_persistence containment swallowed an unexpected error",
                exc_info=True,
            )

    def _resolve_candidate_persistence_context(
        self,
        reviewed: Mapping[str, object],
        *,
        core_outcome: DocumentCorePersistenceOutcome | None,
        representation: DocumentRepresentation | None,
    ) -> dict[str, object]:
        """Resolve gating + run/document once for all field specs."""
        if (
            core_outcome is None
            or core_outcome.status != "persisted"
            or representation is None
        ):
            return {"skip_reason": "regions_missing"}

        run_id_raw = reviewed.get("_extraction_run_id")
        try:
            run_id = int(run_id_raw) if run_id_raw is not None else None
        except (TypeError, ValueError):
            run_id = None
        if run_id is None:
            return {"skip_reason": "run_not_linked"}

        self.session.flush()
        run = self.session.get(ExtractionRun, run_id)
        if run is None or run.document_id is None:
            return {"skip_reason": "run_not_linked"}
        document = self.session.get(Document, int(run.document_id))
        if document is None:
            return {"skip_reason": "run_not_linked"}

        return {
            "skip_reason": None,
            "document": document,
            "run_id": run_id,
            "representation": representation,
        }

    def _candidate_persistence_outcome_for_spec(
        self,
        context: Mapping[str, object],
        *,
        spec: FieldExtractorSpec,
    ) -> CandidatePersistenceOutcome:
        skip_reason = context.get("skip_reason")
        if skip_reason is not None:
            return CandidatePersistenceOutcome(
                status="skipped",
                reason_code=str(skip_reason),
                field_name=spec.field_name,
                extractor_name=spec.extractor_name,
                extractor_version=spec.extractor_version,
                configuration_fingerprint=spec.configuration_fingerprint,
            )
        return persist_field_candidates(
            self.session,
            document=context["document"],  # type: ignore[arg-type]
            extraction_run_id=int(context["run_id"]),  # type: ignore[arg-type]
            representation=context["representation"],  # type: ignore[arg-type]
            spec=spec,
        )

    def _record_persistence_telemetry(
        self,
        event_name: str,
        *,
        status: str,
        duration_ms: int | None,
        metadata: dict[str, object],
    ) -> None:
        """Persist a value-free observation in the caller-owned transaction."""
        try:
            TelemetryService(self.session).record_event(
                event_name,
                status=status,
                duration_ms=duration_ms,
                metadata=metadata,
                commit=False,
            )
        except Exception:
            pass

    def _persist_candidate_persistence_telemetry(
        self,
        outcome: CandidatePersistenceOutcome,
    ) -> None:
        metadata = self._candidate_persistence_telemetry_metadata(outcome)
        self._record_persistence_telemetry(
            "candidate_persistence_observed",
            status=outcome.status,
            duration_ms=outcome.duration_ms,
            metadata=metadata,
        )
        self._emit_candidate_persistence_telemetry(outcome)

    @staticmethod
    def _emit_candidate_persistence_telemetry(
        outcome: CandidatePersistenceOutcome,
    ) -> None:
        metadata = ExtractionJobService._candidate_persistence_telemetry_metadata(
            outcome
        )
        try:
            log_event(
                "candidate_persistence_observed",
                status=outcome.status,
                duration_ms=outcome.duration_ms,
                metadata=metadata,
            )
        except Exception:
            pass

    @staticmethod
    def _candidate_persistence_telemetry_metadata(
        outcome: CandidatePersistenceOutcome,
    ) -> dict[str, object]:
        metadata: dict[str, object] = {
            "stage": "candidate_persistence",
            "mode": "shadow",
            "reason_code": outcome.reason_code,
            "field_name": outcome.field_name,
            "candidate_count": int(outcome.candidate_count),
            "valid_candidate_count": int(outcome.valid_candidate_count),
            "evidence_link_count": int(outcome.evidence_link_count),
            "unresolved_evidence_count": int(outcome.unresolved_evidence_count),
            "extractor_name": outcome.extractor_name,
            "extractor_version": outcome.extractor_version,
            "configuration_fingerprint": outcome.configuration_fingerprint,
            "provider_call_count": 0,
            "retry_count": 0,
            "estimated_cost_usd": 0.0,
        }
        if outcome.status == "persisted" and outcome.component_run_id is not None:
            metadata["component_run_id"] = int(outcome.component_run_id)
        return metadata

    def _document_core_persistence_outcome_after_save(
        self,
        reviewed: Mapping[str, object],
        *,
        disposition: str,
        representation: DocumentRepresentation | None,
        prep_outcome: DocumentCorePersistenceOutcome | None,
        prep_started: float | None,
    ) -> DocumentCorePersistenceOutcome:
        started = prep_started if prep_started is not None else time.perf_counter()
        if prep_outcome is not None:
            return DocumentCorePersistenceOutcome(
                status=prep_outcome.status,
                reason_code=prep_outcome.reason_code,
                component_run_id=prep_outcome.component_run_id,
                page_count=prep_outcome.page_count,
                region_count=prep_outcome.region_count,
                duration_ms=max(
                    0,
                    int((time.perf_counter() - started) * 1000),
                ),
            )
        if disposition != "saved":
            return DocumentCorePersistenceOutcome(
                status="skipped",
                reason_code="disposition_not_saved",
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            )
        if representation is None:
            return DocumentCorePersistenceOutcome(
                status="failed",
                reason_code="parse_failed",
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            )

        run_id_raw = reviewed.get("_extraction_run_id")
        try:
            run_id = int(run_id_raw) if run_id_raw is not None else None
        except (TypeError, ValueError):
            run_id = None
        if run_id is None:
            return DocumentCorePersistenceOutcome(
                status="skipped",
                reason_code="run_not_linked",
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            )

        self.session.flush()
        run = self.session.get(ExtractionRun, run_id)
        if run is None or run.document_id is None:
            return DocumentCorePersistenceOutcome(
                status="skipped",
                reason_code="run_not_linked",
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            )
        document = self.session.get(Document, int(run.document_id))
        if document is None:
            return DocumentCorePersistenceOutcome(
                status="skipped",
                reason_code="run_not_linked",
                duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
            )

        write_outcome = persist_document_core(
            self.session,
            document=document,
            extraction_run_id=run_id,
            representation=representation,
        )
        return DocumentCorePersistenceOutcome(
            status=write_outcome.status,
            reason_code=write_outcome.reason_code,
            component_run_id=write_outcome.component_run_id,
            page_count=write_outcome.page_count,
            region_count=write_outcome.region_count,
            duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
        )

    def _persist_document_core_persistence_telemetry(
        self,
        outcome: DocumentCorePersistenceOutcome,
        representation: DocumentRepresentation | None,
    ) -> None:
        metadata = self._document_core_persistence_telemetry_metadata(
            outcome, representation
        )
        self._record_persistence_telemetry(
            "document_core_persistence_observed",
            status=outcome.status,
            duration_ms=outcome.duration_ms,
            metadata=metadata,
        )
        self._emit_document_core_persistence_telemetry(outcome, representation)

    @staticmethod
    def _emit_document_core_persistence_telemetry(
        outcome: DocumentCorePersistenceOutcome,
        representation: DocumentRepresentation | None,
    ) -> None:
        metadata = ExtractionJobService._document_core_persistence_telemetry_metadata(
            outcome, representation
        )
        try:
            log_event(
                "document_core_persistence_observed",
                status=outcome.status,
                duration_ms=outcome.duration_ms,
                metadata=metadata,
            )
        except Exception:
            pass

    @staticmethod
    def _document_core_persistence_telemetry_metadata(
        outcome: DocumentCorePersistenceOutcome,
        representation: DocumentRepresentation | None,
    ) -> dict[str, object]:
        processor = representation.processor if representation is not None else None
        metadata: dict[str, object] = {
            "stage": "document_core_persistence",
            "mode": "shadow",
            "reason_code": outcome.reason_code,
            "page_count": int(outcome.page_count),
            "region_count": int(outcome.region_count),
            "implementation_name": (
                processor.implementation_name if processor is not None else "pymupdf"
            ),
            "implementation_version": (
                processor.implementation_version if processor is not None else None
            ),
            "configuration_fingerprint": (
                processor.configuration_fingerprint
                if processor is not None
                else CONFIGURATION_FINGERPRINT
            ),
            "provider_call_count": 0,
            "retry_count": 0,
            "estimated_cost_usd": 0.0,
        }
        if outcome.status == "persisted" and outcome.component_run_id is not None:
            metadata["component_run_id"] = int(outcome.component_run_id)
        return metadata

    def _stamp_review_disposition(
        self,
        job: Job,
        *,
        disposition: str,
        idempotency_key: str,
        policy_id: int | None,
        message: str,
    ) -> None:
        self._clear_review_draft(job)
        summary = dict(job.result_summary_json or {})
        summary["review_disposition"] = disposition
        summary["review_idempotency_key"] = idempotency_key
        summary["review_message"] = message[:500]
        summary["saved_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        if policy_id is not None:
            summary["policy_id"] = int(policy_id)
        job.result_summary_json = summary
        self.session.flush()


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
        document_core_mode: str = "disabled",
        candidate_generation_mode: str = "disabled",
        shadow_field_comparison_mode: str = "disabled",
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
        self.document_core_mode = document_core_mode
        self.candidate_generation_mode = candidate_generation_mode
        self.shadow_field_comparison_mode = shadow_field_comparison_mode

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
        stage = "load_source"
        try:
            content = self.artifact_store.get(storage_key)
            stage = "malware_scan"
            self._promote_or_reject(
                artifact_id, storage_key, content, source_sha=source_sha
            )
            stage = "validate_pdf"
            validate_pdf_structure(content, max_pages=self.max_pages)
            stage = "provider_configuration"
            if not self.api_key and self._process_pdf is None:
                # Terminal configuration failure: no provider request occurred, so no
                # extraction-run or usage records are created. The promoted source
                # artifact stays READY so the existing retry flow can reuse it.
                with UnitOfWork(self.engine) as uow:
                    operations = JobOperationsService(
                        uow.session, actor=actor, now=self._now
                    )
                    operations.mark_failed(
                        claim,
                        error_code="extraction_api_key_missing",
                        safe_error_message=(
                            "Extraction is not configured on this server. "
                            "Ask an administrator to configure the extraction API key, "
                            "then retry this upload."
                        ),
                    )
                    uow.commit()
                return False

            stage = "extraction"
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
        except Exception as exc:
            # Bounded diagnostics only: job UUID, stage, exception class, and the
            # persisted safe error code. Never log str(exc), tracebacks, filenames,
            # artifact keys, document content, prompts, settings, or secrets.
            logger.error(
                "extraction.job_execution_unexpected_error "
                "job_uuid={job_uuid} stage={stage} exception_class={exception_class} "
                "error_code=extraction_failed",
                job_uuid=job_uuid,
                stage=stage,
                exception_class=type(exc).__name__,
            )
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
        service_kwargs: dict[str, str] = {
            "document_core_mode": self.document_core_mode,
        }
        # Pass new modes only when non-default so injected fakes that only accept
        # document_core_mode (M04 tests) keep working while defaults stay disabled.
        if self.candidate_generation_mode != "disabled":
            service_kwargs["candidate_generation_mode"] = self.candidate_generation_mode
        if self.shadow_field_comparison_mode != "disabled":
            service_kwargs["shadow_field_comparison_mode"] = (
                self.shadow_field_comparison_mode
            )
        return ExtractionService(session, **service_kwargs).process_pdf(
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
