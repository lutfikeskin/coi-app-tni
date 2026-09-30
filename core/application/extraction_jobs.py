"""Durable extraction.process_pdf job orchestration and execution."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func

from core.application.artifact_storage import ArtifactNotFoundError, ArtifactStore
from core.application.coi_summary_save import flatten_reviewed_coi_summary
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
    ForbiddenError,
    IdempotencyConflictError,
    OperationNotRetryableError,
    ResourceNotFoundError,
    StaleVersionError,
    TooManyRequestsError,
    UnsupportedMediaError,
)
from core.application.evaluation_corpus import (
    EVALUATION_CORPUS_PURPOSE,
    CorpusIntake,
    corpus_repo_root,
    corpus_slug_from_summary,
    intake_from_corpus_metadata,
    write_corpus_case,
)
from core.application.extraction_review import (
    ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS,
    apply_policy_overrides,
    build_customer_match_summary,
    build_extraction_review_read,
    build_related_policy_summaries,
    collection_editor_kwargs,
    collection_overrides_from_draft_payload,
    merge_collection_overrides_for_save,
    normalize_policy_overrides,
    raise_collection_validation_error,
    sanitize_extraction_payload,
)
from core.application.identity_service import ReviewIdentityDecision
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
from core.customer_resolver import CustomerResolver
from core.database import AppUser, Artifact, ExtractionRun, Job, get_session
from core.document_taxonomy import DOCUMENT_TYPES
from core.extraction_service import ExtractionService
from core.logger import logger
from core.platform.config import DEFAULT_MAX_OUTSTANDING_JOBS_PER_USER

try:
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - celery is optional for web-only installs

    class SoftTimeLimitExceeded(Exception):  # type: ignore[no-redef]
        """Placeholder when Celery is not installed; never raised."""


from core.platform.unit_of_work import UnitOfWork, register_post_commit_callback
from core.policy_limits import FLAT_LIMIT_POLICY_KEYS
from modules.extraction.identifier_protection import (
    SCANNED_OCR,
    normalize_scanned_policy,
    ocr_approval_available,
)
from modules.extraction.schemas import CLASSIFICATION_SCHEMA
from modules.extraction.validation import (
    SystemReviewResult,
    derive_system_review_disposition,
    derive_system_review_from_payload,
    system_review_from_summary,
)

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
SUPPORTED_DOCUMENT_TYPE_OVERRIDES: tuple[str, ...] = tuple(
    doc_type for doc_type, meta in DOCUMENT_TYPES.items() if meta.get("extractable") is not False
)


def extraction_request_fingerprint(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class JobReviewSaveCommand:
    job_uuid: str
    idempotency_key: str
    policy_overrides: Mapping[str, object] | None = None
    collection_overrides: ReviewCollectionOverrides | None = None
    duplicate_action: str | None = None
    confirm_existing_update: bool = False
    review_identity: ReviewIdentityDecision | None = None
    commercial_owner_name: str = ""
    related_policy_id: int | None = None
    relationship_type: str | None = None
    require_pass: bool = False


class ExtractionJobService:
    """Create and read extraction jobs inside a caller-owned unit of work."""

    def __init__(
        self,
        session,
        artifact_store: ArtifactStore,
        *,
        actor: AuditActor | None = None,
        max_outstanding_jobs_per_user: int = DEFAULT_MAX_OUTSTANDING_JOBS_PER_USER,
    ) -> None:
        self.session = session
        self.artifact_store = artifact_store
        self.actor = actor
        self.max_outstanding_jobs_per_user = max(1, int(max_outstanding_jobs_per_user))
        self.operations = JobOperationsService(session, actor=actor)

    def _reserve_outstanding_job_slot(self) -> None:
        """Refuse a new upload once this actor's queued/running extractions hit the cap.

        The actor's AppUser row is locked FOR UPDATE for the rest of the
        transaction so two concurrent uploads on PostgreSQL serialize here
        instead of both passing the count. SQLite ignores the lock, which is
        fine for single-process development.
        """
        if self.actor is None or self.actor.user_id is None:
            return
        self.session.query(AppUser).filter(AppUser.id == self.actor.user_id).with_for_update().all()
        outstanding = (
            self.session.query(func.count(Job.id))
            .filter(
                Job.actor_user_id == self.actor.user_id,
                Job.job_type == EXTRACTION_PROCESS_PDF_JOB_TYPE,
                Job.status.in_((JobStatus.QUEUED.value, JobStatus.RUNNING.value)),
            )
            .scalar()
            or 0
        )
        if int(outstanding) >= self.max_outstanding_jobs_per_user:
            raise TooManyRequestsError(
                f"You already have {int(outstanding)} uploads waiting or processing. "
                "Wait for some to finish before uploading more."
            )

    def create_process_pdf_job(
        self,
        *,
        content: bytes,
        filename: str | None,
        content_type: str | None,
        sha256: str,
        idempotency_key: str,
        requested_policy_type: str | None = None,
        requested_document_type: str | None = None,
        force_refresh: bool = False,
        max_bytes: int | None = None,
        purpose: str | None = None,
        corpus_intake: CorpusIntake | None = None,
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
        document_type = (requested_document_type or "").strip() or None
        if document_type is not None and document_type not in SUPPORTED_DOCUMENT_TYPE_OVERRIDES:
            raise ApplicationValidationError(
                "Choose an extractable document type.",
                field_errors=(
                    FieldError(
                        "requested_document_type",
                        "Choose an extractable document type.",
                    ),
                ),
            )
        job_purpose = (purpose or "").strip() or None
        intake = corpus_intake
        if job_purpose and job_purpose != EVALUATION_CORPUS_PURPOSE:
            raise ApplicationValidationError(
                "Unsupported extraction purpose.",
                field_errors=(FieldError("purpose", "Unsupported extraction purpose."),),
            )
        if job_purpose == EVALUATION_CORPUS_PURPOSE:
            if intake is None:
                raise ApplicationValidationError(
                    "Corpus intake is required.",
                    field_errors=(FieldError("purpose", "Corpus intake is required."),),
                )
            policy_type = intake.policy_type
            document_type = intake.document_type
        fingerprint_payload: dict[str, object] = {
            "document_sha256": sha256.lower(),
            "requested_policy_type": policy_type or "",
            "force_refresh": bool(force_refresh),
        }
        if document_type:
            fingerprint_payload["requested_document_type"] = document_type
        if job_purpose:
            fingerprint_payload["purpose"] = job_purpose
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

        self._reserve_outstanding_job_slot()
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
                requested_document_type=document_type,
                force_refresh=bool(force_refresh),
                purpose=job_purpose,
                corpus_intake=intake,
            )
        except Exception:
            with contextlib.suppress(Exception):
                self.artifact_store.delete(upload.storage_key)
            raise

    def _create_job_with_source_artifact(
        self,
        *,
        upload: QuarantinedPdfUpload,
        fingerprint: str,
        idempotency_key: str,
        requested_policy_type: str | None,
        requested_document_type: str | None = None,
        force_refresh: bool,
        purpose: str | None = None,
        corpus_intake: CorpusIntake | None = None,
    ) -> CreatedJob:
        payload: dict[str, object] = {
            "artifact_uuid": "",  # filled after insert
            "document_sha256": upload.sha256,
            "requested_policy_type": requested_policy_type or "",
            "requested_document_type": requested_document_type or "",
            "force_refresh": force_refresh,
            "display_filename": upload.display_filename,
        }
        if purpose:
            payload["purpose"] = purpose
        if corpus_intake is not None:
            payload["corpus"] = {
                "carrier": corpus_intake.carrier,
                "tier": corpus_intake.tier,
                "scanned": corpus_intake.scanned,
                "compare_mode": corpus_intake.compare_mode,
                "state": corpus_intake.state,
                "covers_variants": list(corpus_intake.covers_variants),
                "known_issues": list(corpus_intake.known_issues),
                "source_filename": corpus_intake.source_filename,
                "policy_type": corpus_intake.policy_type,
                "document_type": corpus_intake.document_type,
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
            with contextlib.suppress(Exception):
                self.artifact_store.delete(upload.storage_key)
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

    def create_corpus_pdf_job(
        self,
        *,
        content: bytes,
        filename: str | None,
        content_type: str | None,
        sha256: str,
        idempotency_key: str,
        intake: CorpusIntake,
        force_refresh: bool = False,
        max_bytes: int | None = None,
    ) -> CreatedJob:
        return self.create_process_pdf_job(
            content=content,
            filename=filename,
            content_type=content_type,
            sha256=sha256,
            idempotency_key=idempotency_key,
            requested_policy_type=intake.policy_type,
            requested_document_type=intake.document_type,
            force_refresh=force_refresh,
            max_bytes=max_bytes,
            purpose=EVALUATION_CORPUS_PURPOSE,
            corpus_intake=intake,
        )

    def link_corpus_collection(self, job_uuid: str, *, collection: str, case_id: str) -> None:
        from core.application.evaluation_collection_review import load_case

        job = self._visible_corpus_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Evaluation corpus job was not found.")
        case = load_case(collection, case_id)
        request = dict(job.request_json or {})
        if request.get("document_sha256") != case["metadata"]["document_sha256"]:
            raise ApplicationValidationError("The job does not match this registered original.")
        corpus = dict(request.get("corpus") or {})
        corpus.update(collection=collection, case_id=case_id)
        request["corpus"] = corpus
        job.request_json = request
        self.session.flush()

    @staticmethod
    def _saved_corpus_draft(job: Job, prediction: dict) -> dict:
        from core.application.evaluation_collection_review import load_case

        corpus = (job.request_json or {}).get("corpus") or {}
        if corpus.get("collection") and corpus.get("case_id"):
            case = load_case(corpus["collection"], corpus["case_id"])
            draft = case["draft"]
            if draft.get("origin") == "human_review" and draft.get("source_job_uuid") == str(
                job.job_uuid
            ):
                return copy.deepcopy(draft["payload"])
        return copy.deepcopy(prediction)

    @staticmethod
    def _job_purpose(job: Job) -> str:
        return str((job.request_json or {}).get("purpose") or "").strip()

    def _visible_owned_extraction_job(self, job_uuid: str) -> Job | None:
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type not in SUPPORTED_EXTRACTION_JOB_TYPES:
            return None
        return job

    def _visible_extraction_job(self, job_uuid: str) -> Job | None:
        job = self._visible_owned_extraction_job(job_uuid)
        if job is None or self._job_purpose(job) == EVALUATION_CORPUS_PURPOSE:
            return None
        return job

    def _visible_corpus_job(self, job_uuid: str) -> Job | None:
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type not in SUPPORTED_EXTRACTION_JOB_TYPES:
            return None
        if self._job_purpose(job) != EVALUATION_CORPUS_PURPOSE:
            return None
        return job

    def corpus_detail(self, job_uuid: str) -> ExtractionJobDetail | None:
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            return None
        return self._job_detail(job)

    def get_corpus_review_for_job(self, job_uuid: str) -> ExtractionReviewRead | None:
        return self._corpus_review(job_uuid)

    def build_corpus_review_with_submitted_values(
        self,
        job_uuid: str,
        *,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
        policy_field_errors: Mapping[str, str] | None = None,
    ) -> ExtractionReviewRead | None:
        return self._corpus_review(
            job_uuid,
            policy_overrides=policy_overrides,
            collection_overrides=collection_overrides,
            policy_field_errors=policy_field_errors,
        )

    def corpus_review_payloads(
        self,
        job_uuid: str,
        *,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
    ) -> tuple[dict, dict] | None:
        """Return (pipeline extracted, edited expected) without writing a Policy."""
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            return None
        loaded = self._load_result_payload(job)
        if loaded is None or loaded[0] is None:
            return None
        extracted = dict(loaded[0])
        edited = self._apply_corpus_edits(
            self._saved_corpus_draft(job, extracted),
            policy_overrides=policy_overrides,
            collection_overrides=collection_overrides,
        )
        return extracted, edited

    def _apply_corpus_edits(
        self,
        payload: dict,
        *,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
    ) -> dict:
        from core.application.extraction_review import resolve_review_edits

        return resolve_review_edits(
            payload,
            policy_overrides,
            collection_overrides
            if collection_overrides is not None and not collection_overrides.has_errors
            else None,
        )

    def _corpus_review(
        self,
        job_uuid: str,
        *,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
        policy_field_errors: Mapping[str, str] | None = None,
    ) -> ExtractionReviewRead | None:
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = source is not None and source.status == ArtifactStatus.READY.value
        document_href = (
            f"/admin/evaluation-corpus/jobs/{job.job_uuid}/document"
            if has_source_document
            else None
        )
        corpus = (job.request_json or {}).get("corpus") or {}
        if corpus.get("collection") and corpus.get("case_id"):
            # Registered originals outlive the job artifact's retention period.
            has_source_document = True
            document_href = (
                f"/admin/evaluation-corpus/collections/{corpus['collection']}/"
                f"{corpus['case_id']}/document/original"
            )
        summary = dict(job.result_summary_json or {})
        run_id_raw = summary.get("extraction_run_id")
        extraction_run_id = int(run_id_raw) if run_id_raw is not None else None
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
                has_source_document=has_source_document,
                document_href=document_href,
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
                has_source_document=has_source_document,
                document_href=document_href,
            )
        original = dict(payload)
        payload = self._saved_corpus_draft(job, payload)
        try:
            edited = self._apply_corpus_edits(
                payload,
                policy_overrides=policy_overrides,
                collection_overrides=collection_overrides,
            )
        except ApplicationValidationError as exc:
            edited = apply_policy_overrides(payload, policy_overrides or {})
            policy_field_errors = {
                **(policy_field_errors or {}),
                **{error.field: error.message for error in exc.field_errors},
            }
        system_review = self._system_review_for(summary, original)
        return build_extraction_review_read(
            job_uuid=str(job.job_uuid),
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            data=edited,
            preview=None,
            available=True,
            system_review=system_review,
            policy_field_errors=policy_field_errors,
            original_data=original,
            has_source_document=has_source_document,
            document_href=document_href,
            allow_skip=False,
            **collection_editor_kwargs(collection_overrides),
            collection_editor_error=(collection_overrides.collection_error or "")
            if collection_overrides
            else "",
        )

    def save_corpus_case_for_job(
        self,
        job_uuid: str,
        *,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
        replace: bool = False,
        repo_root=None,
        env: Mapping[str, str] | None = None,
        collection_version: str = "",
        approve_reference: bool = False,
    ):
        """Write PDF + extracted JSON + golden JSON + stub. Never creates a Policy."""
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Evaluation corpus job was not found.")
        if job.status != JobStatus.SUCCEEDED.value:
            raise ApplicationValidationError(
                "Corpus files can only be saved after extraction succeeds.",
            )
        summary = dict(job.result_summary_json or {})
        request = dict(job.request_json or {})
        corpus = dict(request.get("corpus") or {})
        linked = bool(corpus.get("collection") and corpus.get("case_id"))
        if summary.get("corpus_saved") and not replace and not linked:
            raise ApplicationValidationError(
                "This document is already saved to the corpus. Enable replace to overwrite.",
                field_errors=(FieldError("replace", "Already saved."),),
            )
        payloads = self.corpus_review_payloads(
            job_uuid,
            policy_overrides=policy_overrides,
            collection_overrides=collection_overrides,
        )
        if payloads is None:
            raise ApplicationValidationError(
                "This job has no durable review snapshot.",
            )
        extracted, edited = payloads
        if collection_overrides is not None and collection_overrides.has_errors:
            raise ApplicationValidationError("Correct the collection editor errors before saving.")
        intake = intake_from_corpus_metadata(
            corpus,
            source_filename=str(request.get("display_filename") or "document.pdf"),
        )
        if linked:
            from core.application.evaluation_collection_review import save_extraction_review

            destination = save_extraction_review(
                corpus["collection"],
                corpus["case_id"],
                expected_version=collection_version,
                job_uuid=job_uuid,
                document_sha256=request["document_sha256"],
                intake=intake,
                extracted=sanitize_extraction_payload(extracted),
                expected=sanitize_extraction_payload(edited),
                approve=approve_reference,
                replace_reviewed=replace,
                reviewer=str(self.actor.user_id) if self.actor else "system",
            )
            summary["corpus_draft_saved"] = True
            if approve_reference:
                summary["corpus_saved"] = True
            job.result_summary_json = summary
            self.session.flush()
            return destination
        document = self.get_source_document(job_uuid)
        if document is None:
            raise ApplicationValidationError(
                "The source PDF is no longer available.",
            )
        pdf_bytes, _filename, _content_type = document
        request = dict(job.request_json or {})
        corpus = dict(request.get("corpus") or {})
        intake = intake_from_corpus_metadata(
            corpus,
            source_filename=str(request.get("display_filename") or "document.pdf"),
        )
        if intake.tier != "private":
            raise ApplicationValidationError(
                "Web-authored corpus fixtures must use the private holdout tier.",
                field_errors=(FieldError("tier", "Only private holdouts can be saved here."),),
            )
        saved_slug = (
            corpus_slug_from_summary(summary, intake) if summary.get("corpus_saved") else None
        )
        destination = write_corpus_case(
            intake,
            pdf_bytes=pdf_bytes,
            extracted=sanitize_extraction_payload(extracted),
            edited=sanitize_extraction_payload(edited),
            repo_root=repo_root if repo_root is not None else corpus_repo_root(env=env),
            env=env,
            replace=bool(summary.get("corpus_saved")),
            exact_slug=saved_slug,
            reviewed=True,  # Explicit operator save from the corpus review form.
        )
        summary["corpus_saved"] = True
        summary["corpus_slug"] = destination.slug
        summary["corpus_pdf_path"] = destination.relative_pdf
        summary["corpus_golden_path"] = destination.relative_golden
        summary["corpus_saved_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        job.result_summary_json = summary
        self.session.flush()
        return destination

    def detail(self, job_uuid: str) -> ExtractionJobDetail | None:
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        return self._job_detail(job)

    def list_recent_jobs(self, *, limit: int = 25) -> list[ExtractionJobDetail]:
        """Return the actor's operational extraction jobs newest-first."""

        jobs = self.operations.list_for_actor(
            job_types=SUPPORTED_EXTRACTION_JOB_TYPES, limit=max(limit * 4, 50)
        )
        operational = [job for job in jobs if self._job_purpose(job) != EVALUATION_CORPUS_PURPOSE]
        return [self._job_detail(job) for job in operational[:limit]]

    def list_corpus_jobs(self, *, limit: int = 50) -> list[ExtractionJobDetail]:
        jobs = self.operations.list_for_actor(
            job_types=SUPPORTED_EXTRACTION_JOB_TYPES, limit=max(limit * 4, 80)
        )
        corpus = [job for job in jobs if self._job_purpose(job) == EVALUATION_CORPUS_PURPOSE]
        return [self._job_detail(job) for job in corpus[:limit]]

    def cancel_job(self, job_uuid: str) -> JobSnapshot:
        job = self._visible_owned_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        return self.operations.request_cancel(job_uuid)

    def discard_failed_job(self, job_uuid: str) -> JobSnapshot:
        """Drop a failed or unreviewable job from the queue without loading its snapshot."""
        job = self._visible_owned_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        status = JobStatus(job.status)
        if status == JobStatus.CANCELLED and job.error_code == "discarded_by_user":
            return self.operations.snapshot(job)
        if status == JobStatus.SUCCEEDED:
            summary = dict(job.result_summary_json or {})
            if summary.get("review_disposition"):
                raise OperationNotRetryableError("This extraction was already handled.")
        elif status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            raise OperationNotRetryableError(
                "Only failed or cancelled extraction jobs can be discarded."
            )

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
            metadata={"prior_status": status.value},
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
        retry_fingerprint: dict[str, object] = {
            "document_sha256": str(payload.get("document_sha256") or "").lower(),
            "requested_policy_type": str(payload.get("requested_policy_type") or ""),
            "force_refresh": bool(payload.get("force_refresh")),
            "retry_of": job.job_uuid,
        }
        retry_document_type = str(payload.get("requested_document_type") or "").strip()
        if retry_document_type:
            retry_fingerprint["requested_document_type"] = retry_document_type
        fingerprint = extraction_request_fingerprint(retry_fingerprint)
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
                "requested_document_type": payload.get("requested_document_type", ""),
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

        self._copy_source_to_job(new_job, source, content, name="retry_source.pdf")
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

    def _copy_source_to_job(
        self, new_job: Job, source: Artifact, content: bytes, *, name: str
    ) -> str:
        """Store ``content`` as the new job's source artifact and link it."""
        now = datetime.utcnow()
        new_storage_key = f"extractions/{new_job.job_uuid}/{name}"
        stored = self.artifact_store.put(
            new_storage_key, content, content_type=str(source.content_type)
        )
        artifact_uuid = str(uuid4())
        self.session.add(
            Artifact(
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
        )
        self.session.flush()
        request_json = dict(new_job.request_json or {})
        request_json["artifact_uuid"] = artifact_uuid
        new_job.request_json = request_json
        self.session.flush()
        return artifact_uuid

    def approve_ocr_for_job(self, job_uuid: str, *, idempotency_key: str) -> CreatedJob:
        """Re-run a job whose scanned content was withheld, with OCR, on admin approval.

        The new job belongs to the original uploader so it continues in their
        queue; the approving admin is recorded on the job and in the audit log.
        """
        if self.actor is None or self.actor.role not in {"admin", "system"}:
            raise ForbiddenError("Only an admin can approve OCR for a scanned document.")
        approval_key = idempotency_key.strip()
        if not approval_key or len(approval_key) > 128:
            raise ValueError("A valid approval idempotency key is required.")
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        payload = dict(job.request_json or {})
        fingerprint_payload: dict[str, object] = {
            "document_sha256": str(payload.get("document_sha256") or "").lower(),
            "requested_policy_type": str(payload.get("requested_policy_type") or ""),
            "scanned_policy": SCANNED_OCR,
            "ocr_approved_from": job.job_uuid,
        }
        document_type = str(payload.get("requested_document_type") or "").strip()
        if document_type:
            fingerprint_payload["requested_document_type"] = document_type
        fingerprint = extraction_request_fingerprint(fingerprint_payload)
        owner = self._job_owner_actor(job)
        owner_operations = JobOperationsService(self.session, actor=owner)
        # A replayed approval (same key) returns the job it already created.
        existing = (
            self.session.query(Job)
            .filter(
                Job.actor_user_id == (owner.user_id if owner else None),
                Job.idempotency_key == approval_key,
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
            return CreatedJob(snapshot=owner_operations.snapshot(existing), created=False)

        source = self.operations.source_artifact_for_job(job)
        unavailable_reason = self._ocr_approval_unavailable_reason(job, source)
        if unavailable_reason:
            raise OperationNotRetryableError(unavailable_reason)
        assert source is not None
        try:
            content = self.artifact_store.get(str(source.storage_key))
        except Exception:
            raise OperationNotRetryableError(
                "The original PDF could not be read. Upload it again."
            ) from None

        new_job, created = owner_operations.create_with_outbox(
            job_type=EXTRACTION_PROCESS_PDF_JOB_TYPE,
            request_json={
                "artifact_uuid": "",
                "document_sha256": str(source.sha256),
                "requested_policy_type": payload.get("requested_policy_type", ""),
                "requested_document_type": payload.get("requested_document_type", ""),
                "force_refresh": True,
                "display_filename": payload.get("display_filename", ""),
                "scanned_policy": SCANNED_OCR,
                "ocr_approved_from": job.job_uuid,
                "ocr_approved_by_user_id": self.actor.user_id,
            },
            request_fingerprint=fingerprint,
            idempotency_key=approval_key,
            audit_action="extraction.job_requested",
            audit_category="extraction",
        )
        if not created:
            return CreatedJob(snapshot=owner_operations.snapshot(new_job), created=False)

        self._copy_source_to_job(new_job, source, content, name="ocr_approved_source.pdf")
        summary = dict(job.result_summary_json or {})
        summary["ocr_approved_job_uuid"] = new_job.job_uuid
        job.result_summary_json = summary
        self.session.flush()
        AuditService(self.session).record(
            "extraction.ocr_approved",
            category="extraction",
            outcome="accepted",
            actor=self.actor,
            object_type="job",
            object_id=str(new_job.job_uuid),
            metadata={"source_job_uuid": job.job_uuid},
            commit=False,
        )
        return CreatedJob(snapshot=owner_operations.snapshot(new_job), created=True)

    def _job_owner_actor(self, job: Job) -> AuditActor | None:
        if job.actor_user_id is None:
            return self.actor
        if self.actor is not None and self.actor.user_id == job.actor_user_id:
            return self.actor
        owner = self.session.get(AppUser, job.actor_user_id)
        if owner is None:
            return self.actor
        return AuditActor(
            user_id=owner.id, email=str(owner.email or ""), role=str(owner.role or "operator")
        )

    def _ocr_approval_unavailable_reason(self, job: Job, source: Artifact | None) -> str:
        summary = dict(job.result_summary_json or {})
        if JobStatus(job.status) != JobStatus.SUCCEEDED or not summary.get(
            "ocr_approval_available"
        ):
            return "OCR approval is only available for documents whose scanned pages were withheld."
        if summary.get("ocr_approved_job_uuid"):
            return "OCR was already approved for this document."
        if source is None or source.status == ArtifactStatus.REJECTED.value:
            return "The original PDF is no longer available. Upload it again."
        if source.expires_at is not None and source.expires_at <= datetime.utcnow():
            return "The original PDF has expired. Upload it again."
        try:
            self.artifact_store.stat(str(source.storage_key))
        except Exception:
            return "The original PDF could not be read. Upload it again."
        return ""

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
            has_review_payload=result is not None and result.status == ArtifactStatus.READY.value,
            can_retry=not retry_unavailable_reason,
            retry_unavailable_reason=retry_unavailable_reason,
            ocr_approval_available=bool(summary.get("ocr_approval_available"))
            and not summary.get("ocr_approved_job_uuid"),
            ocr_approved_job_uuid=str(summary.get("ocr_approved_job_uuid") or ""),
            ocr_approved_from=str((job.request_json or {}).get("ocr_approved_from") or ""),
            purpose=self._job_purpose(job),
            corpus=dict((job.request_json or {}).get("corpus") or {}),
        )

    @staticmethod
    def _system_review_for(
        summary: Mapping[str, object] | None,
        payload: Mapping[str, object] | None = None,
    ) -> SystemReviewResult:
        """Resolve additive M10 metadata, conservatively for legacy jobs."""
        stored = system_review_from_summary(summary)
        if stored is not None:
            return stored
        if payload is not None:
            return derive_system_review_from_payload(payload)
        return derive_system_review_disposition(None, None)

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
        has_source_document = source is not None and source.status == ArtifactStatus.READY.value
        document_href = (
            f"/policies/process/jobs/{job.job_uuid}/document" if has_source_document else None
        )
        summary = dict(job.result_summary_json or {})
        run_id_raw = summary.get("extraction_run_id")
        extraction_run_id = int(run_id_raw) if run_id_raw is not None else None
        disposition = summary.get("review_disposition")
        disposition_str = str(disposition) if disposition else None
        review_policy_id = summary.get("policy_id")
        system_review = self._system_review_for(summary)
        try:
            review_policy_id_int = int(review_policy_id) if review_policy_id is not None else None
        except (TypeError, ValueError):
            review_policy_id_int = None
        save_key = str(uuid4())
        skip_key = str(uuid4())
        allow_skip = job.status == JobStatus.SUCCEEDED.value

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
                system_review=system_review,
                save_idempotency_key=save_key,
                skip_idempotency_key=skip_key,
                allow_skip=allow_skip,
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
                system_review=system_review,
                save_idempotency_key=save_key,
                skip_idempotency_key=skip_key,
                allow_skip=allow_skip,
            )
        system_review = self._system_review_for(summary, payload)
        return self._build_hydrated_review(
            job,
            payload=payload,
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            disposition_str=disposition_str,
            review_policy_id_int=review_policy_id_int,
            system_review=system_review,
            save_key=save_key,
            skip_key=skip_key,
            confidence_filter=confidence_filter,
            has_source_document=has_source_document,
            document_href=document_href,
        )

    def get_source_document(self, job_uuid: str) -> tuple[bytes, str, str] | None:
        """Return (content, filename, content_type) for the owner-scoped promoted source PDF."""
        job = self._visible_owned_extraction_job(job_uuid)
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

    def oldest_pending_review_job_uuid(self, *, exclude_job_uuid: str | None = None) -> str | None:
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
        pending: list[tuple[int, object, int, str]] = []
        for job in candidates:
            if exclude_job_uuid and str(job.job_uuid) == exclude_job_uuid:
                continue
            if self._job_purpose(job) == EVALUATION_CORPUS_PURPOSE:
                continue
            summary = dict(job.result_summary_json or {})
            if summary.get("review_disposition"):
                continue
            result = self.operations.result_artifact_for_job(job)
            if result is None or result.status != ArtifactStatus.READY.value:
                continue
            loaded = self._load_result_payload(job)
            payload = loaded[0] if loaded is not None else None
            system_review = self._system_review_for(summary, payload)
            # The query is already oldest-first/id-first.  Keeping those
            # values as tie-breakers makes the rank change deterministic.
            pending.append(
                (
                    -system_review.priority,
                    job.created_at,
                    int(job.id),
                    str(job.job_uuid),
                )
            )
        pending.sort(key=lambda item: item[:3])
        return pending[0][3] if pending else None

    def upsert_review_draft(
        self,
        job_uuid: str,
        *,
        expected_draft_version: int,
        replace_legacy_limit_edits: bool = False,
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
        prior_overrides = prior_draft.get("policy_overrides") or {}
        if set(prior_overrides).intersection(FLAT_LIMIT_POLICY_KEYS):
            if (
                not replace_legacy_limit_edits
                or collection_overrides is None
                or collection_overrides.coverages is None
            ):
                raise ApplicationValidationError(
                    "Re-enter the old limit edits in Coverages and save the revised draft."
                )
            raise_collection_validation_error(collection_overrides)
            overrides = {
                **{
                    key: value
                    for key, value in prior_overrides.items()
                    if key not in FLAT_LIMIT_POLICY_KEYS
                },
                **overrides,
            }
            overrides = normalize_policy_overrides(overrides)
            collection_overrides = merge_collection_overrides_for_save(
                collection_overrides_from_draft_payload(prior_draft),
                collection_overrides,
            )
            policy_overrides = overrides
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
            prior_draft.get("match_meta") if isinstance(prior_draft.get("match_meta"), dict) else {}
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

    def _execute_discard_review_draft(self, job_uuid: str) -> ExtractionReviewRead:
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

    def discard_review_draft(self, job_uuid: str) -> ExtractionReviewRead:
        """Discard a job-owned review draft inside the caller's transaction."""
        return self._execute_discard_review_draft(job_uuid)

    def save_review(self, command: JobReviewSaveCommand) -> ReviewDispositionResult:
        """Persist one reviewed job while retaining job lifecycle ownership."""
        if command.require_pass:
            gate_review = self.get_review_for_job(command.job_uuid)
            if (
                gate_review is None
                or not gate_review.available
                or gate_review.system_review_disposition != "PASS"
            ):
                raise ApplicationValidationError(
                    "This extraction requires review before it can be saved from the queue.",
                    field_errors=(FieldError("return_to", "Open review before saving."),),
                )
        identity = command.review_identity or ReviewIdentityDecision()
        return self._execute_review_save(
            command.job_uuid,
            idempotency_key=command.idempotency_key,
            policy_overrides=command.policy_overrides,
            collection_overrides=command.collection_overrides,
            duplicate_action=command.duplicate_action,
            confirm_existing_update=command.confirm_existing_update,
            confirm_customer_id=identity.confirm_customer_id,
            deny_customer_match=identity.deny_customer_match,
            commercial_owner_name=command.commercial_owner_name,
            create_customer_name=identity.create_customer_name,
            related_policy_id=command.related_policy_id,
            relationship_type=command.relationship_type,
        )

    def _execute_review_save(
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
        existing = self._replay_or_conflict_disposition(
            job, key, expected_actions=("saved", "noop_acknowledged")
        )
        if existing is not None:
            self._schedule_expired_artifact_cleanup(job)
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

        draft = self._load_review_draft_payload(job)
        from core.application.coi_summary_save import prepare_single_policy_extraction
        from core.application.extraction_review import resolve_review_edits

        artifact = prepare_single_policy_extraction(artifact)
        original = copy.deepcopy(artifact)
        merged_policy: dict[str, str] = {}
        if draft is not None:
            draft_policy = draft.get("policy_overrides")
            if isinstance(draft_policy, dict):
                merged_policy.update(
                    normalize_policy_overrides({str(k): v for k, v in draft_policy.items()})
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

        reviewed = resolve_review_edits(artifact, merged_policy, merged_collections)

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
        owner = (
            commercial_owner_name or str(match_meta.get("commercial_owner_name") or "")
        ).strip()
        create_name = (
            create_customer_name or str(match_meta.get("create_customer_name") or "")
        ).strip()
        if create_name:
            name_parts = create_name.split()
            if len(name_parts) < 2:
                raise ApplicationValidationError(
                    "New servicing customer requires first and last name.",
                    field_errors=(
                        FieldError(
                            "new_customer_first_name", "First name and last name are required."
                        ),
                        FieldError(
                            "new_customer_last_name", "First name and last name are required."
                        ),
                    ),
                )
            create_name = " ".join(name_parts)
        selected_customer_actions = sum((confirm_id is not None, deny, bool(create_name)))
        if selected_customer_actions > 1:
            raise ApplicationValidationError(
                "Choose one customer action: existing customer, new servicing customer, or save without customer."
            )
        review_identity = ReviewIdentityDecision(
            confirm_customer_id=int(confirm_id) if confirm_id is not None else None,
            deny_customer_match=bool(deny),
            create_customer_name=create_name,
        )
        if owner:
            reviewed["_review_commercial_owner_name"] = owner

        reviewed = flatten_reviewed_coi_summary(reviewed)
        review = PolicyReviewService(self.session, actor=self.actor)
        preview = review.preview(reviewed)

        if (
            preview.has_existing_policy
            and preview.diff_preview
            and preview.diff_preview.get("is_changed")
            and not confirm_existing_update
        ):
            raise ApplicationValidationError(
                "Review the differences and confirm the existing-policy update before saving.",
                field_errors=[
                    FieldError(
                        "confirm_existing_update",
                        "Required before an existing policy can be updated.",
                    )
                ],
            )

        if related_policy_id and relationship_type:
            success, message = review.save_with_relationship(
                reviewed,
                int(related_policy_id),
                str(relationship_type),
                commit=False,
                review_identity=review_identity,
            )
            if not success:
                raise ApplicationValidationError(message or "Related policy save failed.")
            self._after_policy_review_saved(job, reviewed)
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
            self._dispose_extraction_artifacts(job)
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

        result = review.save_reviewed(
            reviewed,
            original_extraction_result=original,
            has_existing_policy=preview.has_existing_policy,
            duplicate_action=action,
            commit=False,
            review_identity=review_identity,
            prepared_preview=preview,
        )
        if not result.success:
            raise ApplicationValidationError(
                result.message or "The extraction could not be saved.",
            )
        self._after_policy_review_saved(job, reviewed)

        disposition = "saved"
        if result.no_change and "customer assignment" not in (result.message or "").casefold():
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
        return

    def _after_policy_review_saved(self, job: Job, reviewed: Mapping[str, object]) -> None:
        """Failure-injection seam after policy write and before disposition."""
        return

    def _execute_review_skip(
        self,
        job_uuid: str,
        *,
        idempotency_key: str,
    ) -> ReviewDispositionResult:
        key = self._require_idempotency_key(idempotency_key)
        job = self._require_succeeded_job(job_uuid)
        existing = self._replay_or_conflict_disposition(job, key, expected_actions=("discarded",))
        if existing is not None:
            self._schedule_expired_artifact_cleanup(job)
            return existing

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

    def skip_review(
        self,
        job_uuid: str,
        *,
        idempotency_key: str,
    ) -> ReviewDispositionResult:
        """Discard a review while retaining job disposition ownership."""
        return self._execute_review_skip(job_uuid, idempotency_key=idempotency_key)

    def _dispose_extraction_artifacts(self, job: Job) -> None:
        """Expire every transient artifact and delete bytes after commit.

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
            self._schedule_artifact_delete(
                artifact_id=int(artifact.id),
                storage_key=str(artifact.storage_key),
            )

    def _schedule_artifact_delete(
        self,
        *,
        artifact_id: int | None,
        storage_key: str,
    ) -> None:
        engine = self.session.get_bind()

        def delete_after_commit() -> None:
            try:
                self.artifact_store.delete(storage_key)
            except ArtifactNotFoundError:
                pass
            except Exception:
                logger.exception(
                    "Failed to delete extraction artifact artifact_id=%s",
                    artifact_id,
                )
                if artifact_id is not None:
                    try:
                        with UnitOfWork(engine) as cleanup_uow:
                            JobOperationsService(cleanup_uow.session).record_artifact_delete_error(
                                artifact_id,
                                error_code="store_delete_failed",
                            )
                            cleanup_uow.commit()
                    except Exception:
                        logger.exception(
                            "Failed to record artifact cleanup error artifact_id=%s",
                            artifact_id,
                        )
                return
            if artifact_id is not None:
                try:
                    with UnitOfWork(engine) as cleanup_uow:
                        JobOperationsService(cleanup_uow.session).mark_artifact_deleted(artifact_id)
                        cleanup_uow.commit()
                except Exception:
                    logger.exception(
                        "Failed to mark artifact deleted artifact_id=%s",
                        artifact_id,
                    )

        register_post_commit_callback(self.session, delete_after_commit)

    def _schedule_expired_artifact_cleanup(self, job: Job) -> None:
        artifacts = (
            self.session.query(Artifact)
            .filter_by(job_id=job.id, status=ArtifactStatus.EXPIRED.value)
            .order_by(Artifact.id.asc())
            .all()
        )
        for artifact in artifacts:
            self._schedule_artifact_delete(
                artifact_id=int(artifact.id),
                storage_key=str(artifact.storage_key),
            )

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
        system_review: SystemReviewResult | None = None,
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
        submitted_policy_overrides: Mapping[str, str] | None = None,
    ) -> ExtractionReviewRead:
        summary = dict(job.result_summary_json or {})
        draft = (
            None if disposition_str or skip_server_draft else self._load_review_draft_payload(job)
        )
        from core.application.coi_summary_save import prepare_single_policy_extraction
        from core.application.extraction_review import resolve_review_edits

        legacy_draft = draft if draft is not None else self._load_review_draft_payload(job)
        legacy_limit_edits = (
            {
                key: str(value) if value is not None else ""
                for key, value in ((legacy_draft or {}).get("policy_overrides") or {}).items()
                if key in FLAT_LIMIT_POLICY_KEYS
            }
            if not disposition_str
            else {}
        )
        try:
            payload = prepare_single_policy_extraction(payload)
        except ApplicationValidationError as exc:
            return build_extraction_review_read(
                job_uuid=str(job.job_uuid),
                data=payload,
                preview=None,
                available=False,
                unavailable_reason=exc.detail,
                display_filename=display_filename,
                extraction_run_id=extraction_run_id,
                review_disposition=disposition_str,
                save_idempotency_key=save_key,
                skip_idempotency_key=skip_key,
                allow_skip=job.status == JobStatus.SUCCEEDED.value,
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
        final_collections = merge_collection_overrides_for_save(
            collection_overrides_from_draft_payload(draft) if draft else None,
            submitted_collections,
        )
        collection_editor_error = final_collections.collection_error if final_collections else ""
        draft_confirm_customer_id = confirm_customer_id
        draft_deny = deny_customer_match
        draft_owner = commercial_owner_name
        draft_duplicate_action = selected_duplicate_action

        if draft is not None:
            has_draft = draft_version > 0
            match_meta = (
                draft.get("match_meta") if isinstance(draft.get("match_meta"), dict) else {}
            )
            if (
                draft_confirm_customer_id is None
                and match_meta.get("confirm_customer_id") is not None
            ):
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

        review_svc = PolicyReviewService(self.session, actor=self.actor)
        final_policy_overrides = {
            key: value
            for key, value in ((draft or {}).get("policy_overrides") or {}).items()
            if key not in FLAT_LIMIT_POLICY_KEYS
        }
        final_policy_overrides.update(submitted_policy_overrides or {})
        preview = None
        try:
            hydrated = resolve_review_edits(payload, final_policy_overrides, final_collections)
            preview = review_svc.preview(hydrated)
            if preview.has_existing_policy:
                hydrated["additional_interests"] = preview.prepared_candidate[
                    "additional_interests"
                ]
            from core.application.policy_normalization import validate_extraction_candidate

            validation = validate_extraction_candidate(
                preview.prepared_candidate, raise_on_error=False
            )
            if validation is not None:
                fresh_review = derive_system_review_disposition(
                    hydrated.get("extractable"), validation
                )
                source_review = system_review or self._system_review_for(summary, payload)
                # Canonical facts omit some source warning signals. Keep
                # those reviewable; fresh errors always block, and repaired
                # source errors no longer veto the corrected candidate.
                system_review = (
                    source_review
                    if source_review.disposition == "REVIEW" and fresh_review.disposition == "PASS"
                    else fresh_review
                )
                # Save errors use canonical row order; rebuild those paths for the editor.
                policy_field_errors = {
                    path: message
                    for path, message in (policy_field_errors or {}).items()
                    if not re.match(r"(vehicles|coverages)\[", path)
                }
                for item in validation.findings:
                    if item.severity != "ERROR":
                        continue
                    path = item.field_path.removeprefix("policy.").replace(".limits.", ".")
                    match = re.fullmatch(r"(vehicles|coverages)\[(\d+)\]\.(.+)", path)
                    if match:
                        kind, index, field = match.groups()
                        source_row = preview.prepared_candidate[kind][int(index)]
                        keys = ("vin",) if kind == "vehicles" else ("coverage_code", "vehicle_vin")
                        for row_index, row in enumerate(hydrated.get(kind) or []):
                            if all(
                                str(row.get(key) or "").strip().upper()
                                == str(source_row.get(key) or "").strip().upper()
                                for key in keys
                            ):
                                policy_field_errors[f"{kind}.{row_index}.{field}"] = item.message
                    else:
                        policy_field_errors[path] = item.message
        except ApplicationValidationError as exc:
            hydrated = apply_policy_overrides(payload, final_policy_overrides)
            policy_field_errors = {
                **(policy_field_errors or {}),
                **{error.field: error.message for error in exc.field_errors},
            }
            collection_editor_error = collection_editor_error or exc.detail
        run = (
            self.session.get(ExtractionRun, extraction_run_id)
            if extraction_run_id is not None
            else None
        )
        resolved = CustomerResolver(self.session, tenant_id=run.tenant_id if run else 1).resolve(
            hydrated
        )
        customer_match = build_customer_match_summary(
            resolved,
            confirmed_customer_id=draft_confirm_customer_id,
            denied=draft_deny,
            commercial_owner_name=draft_owner,
        )
        related = ()
        if preview is not None and preview.duplicate_info.get("status") in {
            "possible_related_policy",
            "no_match",
            "missing_policy_number",
        }:
            related = build_related_policy_summaries(
                review_svc.queries.find_related_policies(hydrated)
            )
        read = build_extraction_review_read(
            job_uuid=str(job.job_uuid),
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            data=hydrated,
            preview=preview,
            available=True,
            review_disposition=disposition_str,
            review_policy_id=review_policy_id_int,
            system_review=system_review or self._system_review_for(summary, payload),
            save_idempotency_key=save_key,
            skip_idempotency_key=skip_key,
            allow_skip=job.status == JobStatus.SUCCEEDED.value,
            draft_version=draft_version,
            has_draft=has_draft,
            policy_field_errors=policy_field_errors,
            **collection_editor_kwargs(final_collections),
            collection_editor_error=collection_editor_error,
            original_data=original_data if original_data is not None else payload,
            confidence_filter=confidence_filter,
            has_source_document=has_source_document,
            document_href=document_href,
            customer_match=customer_match,
            related_policies=related,
            selected_duplicate_action=draft_duplicate_action,
        )
        return replace(
            read,
            interest_editor=None
            if preview and preview.has_existing_policy
            else read.interest_editor,
            legacy_limit_edits=legacy_limit_edits,
            can_save=read.can_save and not legacy_limit_edits,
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
        has_source_document = source is not None and source.status == ArtifactStatus.READY.value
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
            review_policy_id_int = int(review_policy_id) if review_policy_id is not None else None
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
            submitted_policy_overrides=form_policy,
        )

    def _load_result_payload(self, job: Job) -> tuple[dict | None, str | None] | None:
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
            with contextlib.suppress(Exception):
                self.artifact_store.delete(previous_key)

        summary = dict(job.result_summary_json or {})
        summary["review_draft_version"] = int(version)
        summary["review_draft_updated_at"] = now.isoformat(timespec="seconds") + "Z"
        summary["review_draft_artifact_uuid"] = summary_artifact_uuid
        job.result_summary_json = summary
        self.session.flush()

    def _clear_review_draft(self, job: Job) -> None:
        artifact = self.operations.draft_artifact_for_job(job)
        if artifact is not None:
            self._schedule_artifact_delete(
                artifact_id=None,
                storage_key=str(artifact.storage_key),
            )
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
            with contextlib.suppress(TypeError, ValueError):
                enriched["_extraction_run_id"] = int(run_id)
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
        stage = "load_source"
        try:
            content = self.artifact_store.get(storage_key)
            stage = "malware_scan"
            self._promote_or_reject(artifact_id, storage_key, content, source_sha=source_sha)
            stage = "validate_pdf"
            validate_pdf_structure(content, max_pages=self.max_pages)
            stage = "provider_configuration"
            if not self.api_key and self._process_pdf is None:
                # Terminal configuration failure: no provider request occurred, so no
                # extraction-run or usage records are created. The promoted source
                # artifact stays READY so the existing retry flow can reuse it.
                with UnitOfWork(self.engine) as uow:
                    operations = JobOperationsService(uow.session, actor=actor, now=self._now)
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
            correlation_id = f"extract-job-{job_uuid}"
            # The cancellation precheck must not hold its transaction across
            # provider/extraction latency.  Commit and close this scope before
            # invoking the standalone extraction session.
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                if operations.is_cancellation_requested(job_uuid):
                    operations.complete_cancelled(claim)
                    uow.commit()
                    return True
                uow.commit()

            result = self._run_extraction_standalone(
                content,
                force_refresh=bool(request_payload.get("force_refresh")),
                user_policy_type=(
                    str(request_payload.get("requested_policy_type") or "").strip() or None
                ),
                user_document_type=(
                    str(request_payload.get("requested_document_type") or "").strip() or None
                ),
                correlation_id=correlation_id,
                actor_user_id=actor.user_id if actor is not None else None,
                scanned_policy=normalize_scanned_policy(request_payload.get("scanned_policy")),
            )
            data, usage, error = self._unpack_result(result)
            # Persist the extraction result only in a fresh transaction opened
            # after provider work has completely returned.
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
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
                result_bytes = json.dumps(payload, ensure_ascii=True, default=str).encode("utf-8")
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
                system_review = derive_system_review_from_payload(payload)
                summary = {
                    "extraction_run_id": int(run.id) if run is not None else None,
                    "outcome": "succeeded",
                    "document_type": payload.get("document_type"),
                    "source": ((usage or {}).get("source") if isinstance(usage, dict) else None),
                    "result_artifact_uuid": result_artifact_uuid,
                    # M10 metadata is additive and intentionally excludes the
                    # payload, findings, messages, and model confidence.
                    "system_review_disposition": system_review.disposition,
                    "system_review_priority": system_review.priority,
                    "ocr_approval_available": ocr_approval_available(
                        payload.get("identifier_protection")
                    ),
                    "system_reason_codes": list(system_review.reason_codes),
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
        except SoftTimeLimitExceeded:
            # The worker's soft time limit interrupted this attempt. Terminal:
            # the same input would run out of time again.
            logger.error(
                "extraction.job_execution_timeout job_uuid={job_uuid} stage={stage} "
                "error_code=extraction_timeout",
                job_uuid=job_uuid,
                stage=stage,
            )
            if result_storage_key is not None:
                with contextlib.suppress(Exception):
                    self.artifact_store.delete(result_storage_key)
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                operations.mark_failed(
                    claim,
                    error_code="extraction_timeout",
                    safe_error_message="The document took too long to extract.",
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
                with contextlib.suppress(Exception):
                    self.artifact_store.delete(result_storage_key)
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
        user_document_type: str | None = None,
        correlation_id: str,
        actor_user_id: int | None = None,
        scanned_policy: str | None = None,
    ):
        # Only an approved override is forwarded, so the configured policy
        # applies to every other run.
        override = {"scanned_policy": scanned_policy} if scanned_policy else {}
        if self._process_pdf is not None:
            return self._process_pdf(
                content,
                self.api_key,
                force_refresh=force_refresh,
                user_policy_type=user_policy_type,
                user_document_type=user_document_type,
                correlation_id=correlation_id,
                session=session,
                actor_user_id=actor_user_id,
                **override,
            )
        return ExtractionService(session).process_pdf(
            content,
            self.api_key,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
            correlation_id=correlation_id,
            actor_user_id=actor_user_id,
            **override,
        )

    def _run_extraction_standalone(
        self,
        content: bytes,
        *,
        force_refresh: bool,
        user_policy_type: str | None,
        correlation_id: str,
        user_document_type: str | None = None,
        actor_user_id: int | None = None,
        scanned_policy: str | None = None,
    ):
        """Run provider work on a short-lived session, not the job UoW."""
        extraction_session = get_session(self.engine)
        try:
            result = self._run_extraction(
                extraction_session,
                content,
                force_refresh=force_refresh,
                user_policy_type=user_policy_type,
                user_document_type=user_document_type,
                correlation_id=correlation_id,
                actor_user_id=actor_user_id,
                scanned_policy=scanned_policy,
            )
            # The extraction pipeline owns lifecycle persistence.  Do not
            # commit here: a best-effort lifecycle failure may have left this
            # session poisoned, and that must not overturn a successful result.
            return result
        except Exception:
            extraction_session.rollback()
            raise
        finally:
            extraction_session.close()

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
