"""Validate and generate single COI PDFs into short-lived authorized job artifacts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable
from uuid import uuid4

from sqlalchemy.orm import Session

from core.application.artifact_storage import ArtifactStore
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import (
    COIGenerationOptions,
    COIWorkflowService,
    safe_coi_pdf_filename,
)
from core.application.dto.coi import (
    COI_TYPES,
    CoiCompositionJobRead,
    CoiValidationResult,
)
from core.application.dto.operations import ArtifactPurpose, ArtifactStatus, JobStatus
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
)
from core.application.job_operations import JobOperationsService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.database import Job
from core.telemetry import TelemetryService
from modules.coi import COIGenerator
from modules.coi.holders import DEFAULT_HOLDERS_PATH, load_coi_holders


COI_GENERATE_PDF_JOB_TYPE = "coi.generate_pdf"
DEFAULT_COI_ARTIFACT_TTL = timedelta(hours=24)
DEFAULT_COI_TYPE = "Certificate Holder"


def coi_generate_request_fingerprint(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CoiGenerateOutcome:
    validation: CoiValidationResult
    job: CoiCompositionJobRead | None = None


class CoiCompositionService:
    """Actor-scoped COI validate + sync generate into Job + private PDF artifact."""

    def __init__(
        self,
        session: Session,
        artifact_store: ArtifactStore,
        *,
        actor: AuditActor | None = None,
        holders_path: str | Path | None = None,
        generator_factory=COIGenerator,
        now: Callable[[], datetime] = datetime.utcnow,
        artifact_ttl: timedelta = DEFAULT_COI_ARTIFACT_TTL,
        worker_id: str = "inline-coi-worker",
    ) -> None:
        self.session = session
        self.artifact_store = artifact_store
        self.actor = actor
        self.holders_path = Path(holders_path) if holders_path is not None else DEFAULT_HOLDERS_PATH
        self.generator_factory = generator_factory
        self._now = now
        self.artifact_ttl = artifact_ttl
        self.worker_id = worker_id
        self.portfolio = PortfolioService(session, actor=actor)
        self.operations = JobOperationsService(session, actor=actor, now=now)
        self.workflow = COIWorkflowService(
            session=session,
            actor=actor,
            generator_factory=generator_factory,
        )
        self.delivery = COIDeliveryService(session, actor=actor)

    def generate_single(
        self,
        *,
        policy_id: int,
        holder_name: str,
        coi_type: str = DEFAULT_COI_TYPE,
        idempotency_key: str,
        desc_font_size: int = 8,
    ) -> CoiGenerateOutcome:
        key = (idempotency_key or "").strip()
        if not key or len(key) > 128:
            raise ApplicationValidationError(
                "A valid idempotency key is required.",
                field_errors=(FieldError("idempotency_key", "Required."),),
            )
        holder_key = (holder_name or "").strip()
        if not holder_key:
            raise ApplicationValidationError(
                "Select a certificate holder.",
                field_errors=(FieldError("holder", "Required."),),
            )
        cleaned_type = (coi_type or DEFAULT_COI_TYPE).strip() or DEFAULT_COI_TYPE
        if cleaned_type not in COI_TYPES:
            raise ApplicationValidationError(
                "Choose a valid certificate type.",
                field_errors=(FieldError("coi_type", "Unsupported certificate type."),),
            )

        policy = self.portfolio.get_policy_by_id(int(policy_id))
        if policy is None:
            raise ResourceNotFoundError("That policy was not found.")

        holder = self._resolve_holder(holder_key)
        if holder is None:
            raise ApplicationValidationError(
                "That holder is not in the library.",
                field_errors=(FieldError("holder", "Choose a holder from the library."),),
            )

        payload = self.workflow.build_generation_payload(policy)
        payload = dict(payload)
        payload["coi_type"] = cleaned_type
        selected_vehicles: list = []
        errors, warnings = self.workflow.validate_generation(
            payload,
            holder,
            cleaned_type,
            selected_vehicles,
        )
        validation = CoiValidationResult(
            errors=tuple(errors),
            warnings=tuple(warnings),
        )
        if errors:
            return CoiGenerateOutcome(validation=validation)

        request_json: dict[str, object] = {
            "policy_id": int(policy.id),
            "holder_name": str(holder.get("name") or holder_key),
            "coi_type": cleaned_type,
            "desc_font_size": int(desc_font_size),
        }
        job, created = self.operations.create_with_outbox(
            job_type=COI_GENERATE_PDF_JOB_TYPE,
            request_json=request_json,
            request_fingerprint=coi_generate_request_fingerprint(request_json),
            idempotency_key=key,
            audit_action="coi.generate_job_requested",
            audit_category="coi",
        )

        if not created and JobStatus(job.status) == JobStatus.SUCCEEDED:
            detail = self.job_detail(job.job_uuid)
            if detail is None:
                raise ResourceNotFoundError("COI generation job was not found.")
            return CoiGenerateOutcome(
                validation=validation,
                job=CoiCompositionJobRead(
                    job_uuid=detail.job_uuid,
                    status=detail.status,
                    policy_id=detail.policy_id,
                    policy_number=detail.policy_number,
                    insured_name=detail.insured_name,
                    holder_name=detail.holder_name,
                    coi_type=detail.coi_type,
                    filename=detail.filename,
                    warnings=detail.warnings or validation.warnings,
                    byte_count=detail.byte_count,
                    expires_at=detail.expires_at,
                    correlation_id=detail.correlation_id,
                    created=False,
                    artifact_ready=detail.artifact_ready,
                ),
            )

        if JobStatus(job.status) in {
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.AMBIGUOUS,
        }:
            raise ApplicationValidationError(
                "Use a new idempotency key to regenerate this certificate.",
                field_errors=(
                    FieldError(
                        "idempotency_key",
                        "This key already finished with a non-success status.",
                    ),
                ),
            )

        self._execute_generate(
            job,
            policy=policy,
            payload=payload,
            holder=holder,
            coi_type=cleaned_type,
            desc_font_size=int(desc_font_size),
            warnings=validation.warnings,
        )
        detail = self.job_detail(job.job_uuid)
        if detail is None or not detail.artifact_ready:
            raise ApplicationValidationError(
                "The certificate could not be generated.",
            )
        return CoiGenerateOutcome(
            validation=validation,
            job=CoiCompositionJobRead(
                job_uuid=detail.job_uuid,
                status=detail.status,
                policy_id=detail.policy_id,
                policy_number=detail.policy_number,
                insured_name=detail.insured_name,
                holder_name=detail.holder_name,
                coi_type=detail.coi_type,
                filename=detail.filename,
                warnings=detail.warnings or validation.warnings,
                byte_count=detail.byte_count,
                expires_at=detail.expires_at,
                correlation_id=detail.correlation_id,
                created=created,
                artifact_ready=True,
            ),
        )

    def job_detail(self, job_uuid: str) -> CoiCompositionJobRead | None:
        job = self._visible_coi_job(job_uuid)
        if job is None:
            return None
        request = dict(job.request_json or {})
        summary = dict(job.result_summary_json or {})
        artifact = self.operations.artifact_for_job(job)
        ready = bool(
            artifact is not None
            and artifact.status == ArtifactStatus.READY.value
            and (artifact.expires_at is None or artifact.expires_at > self._now())
        )
        filename = ""
        byte_count = None
        expires_at = None
        if artifact is not None:
            filename = str(artifact.filename or "")
            byte_count = int(artifact.byte_count) if artifact.byte_count is not None else None
            expires_at = artifact.expires_at
        if not filename:
            filename = str(summary.get("filename") or "certificate.pdf")
        warnings_raw = summary.get("warnings") or ()
        if isinstance(warnings_raw, str):
            warnings = (warnings_raw,)
        else:
            warnings = tuple(str(item) for item in warnings_raw)
        return CoiCompositionJobRead(
            job_uuid=str(job.job_uuid),
            status=str(job.status),
            policy_id=(
                int(request["policy_id"])
                if request.get("policy_id") is not None
                else None
            ),
            policy_number=str(summary.get("policy_number") or ""),
            insured_name=str(summary.get("insured_name") or ""),
            holder_name=str(
                summary.get("holder_name") or request.get("holder_name") or ""
            ),
            coi_type=str(summary.get("coi_type") or request.get("coi_type") or ""),
            filename=filename,
            warnings=warnings,
            byte_count=byte_count,
            expires_at=expires_at,
            correlation_id=(
                str(summary["correlation_id"])
                if summary.get("correlation_id") is not None
                else None
            ),
            created=False,
            artifact_ready=ready,
        )

    def load_ready_artifact_bytes(
        self,
        job_uuid: str,
    ) -> tuple[bytes, str, str, str]:
        """Return (content, filename, content_type, artifact_uuid) for a ready artifact."""

        job = self._visible_coi_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("COI artifact was not found.")
        artifact = self.operations.artifact_for_job(job)
        if artifact is None or artifact.status != ArtifactStatus.READY.value:
            raise ResourceNotFoundError("COI artifact was not found.")
        if artifact.expires_at is not None and artifact.expires_at <= self._now():
            raise ResourceNotFoundError("COI artifact was not found.")
        storage_key = str(artifact.storage_key)
        content = self.artifact_store.get(storage_key)
        expected_size = int(artifact.byte_count)
        expected_sha = str(artifact.sha256)
        if len(content) != expected_size or hashlib.sha256(content).hexdigest() != expected_sha:
            raise ResourceNotFoundError("COI artifact was not found.")
        return (
            content,
            str(artifact.filename),
            str(artifact.content_type or "application/pdf"),
            str(artifact.artifact_uuid),
        )

    def record_download(self, *, job_uuid: str, artifact_uuid: str, byte_count: int) -> None:
        detail = self.job_detail(job_uuid)
        policy_id = detail.policy_id if detail is not None else None
        if policy_id is None:
            request_job = self._visible_coi_job(job_uuid)
            request = dict(request_job.request_json or {}) if request_job else {}
            policy_id = int(request["policy_id"]) if request.get("policy_id") is not None else 0
        self.delivery.record_coi_audit(
            "coi.downloaded",
            "success",
            policy_id=int(policy_id or 0),
            correlation_id=detail.correlation_id if detail else None,
            metadata={
                "source": "web",
                "job_uuid": job_uuid,
                "artifact_uuid": artifact_uuid,
                "byte_count": byte_count,
            },
        )

    def _visible_coi_job(self, job_uuid: str) -> Job | None:
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type != COI_GENERATE_PDF_JOB_TYPE:
            return None
        return job

    def _resolve_holder(self, holder_name: str) -> dict | None:
        try:
            companies = load_coi_holders(self.holders_path)
        except Exception:
            return None
        needle = holder_name.casefold()
        for name, record in companies.items():
            if str(name).casefold() == needle:
                data = dict(record or {})
                data.setdefault("name", name)
                return data
        return None

    def _execute_generate(
        self,
        job: Job,
        *,
        policy,
        payload: dict,
        holder: dict,
        coi_type: str,
        desc_font_size: int,
        warnings: tuple[str, ...],
    ) -> None:
        claim = self.operations.claim(job.job_uuid, lease_owner=self.worker_id)
        if claim is None:
            refreshed = self.operations.get(job.job_uuid)
            if refreshed is not None and JobStatus(refreshed.status) == JobStatus.SUCCEEDED:
                return
            raise ApplicationValidationError(
                "The certificate generation job could not be claimed.",
            )

        storage_key = f"jobs/{job.job_uuid}/result/{uuid4()}.pdf"
        stored = None
        try:
            telemetry = TelemetryService(self.session) if self.session is not None else None
            result = self.workflow.generate_pdf_from_payload(
                payload,
                holder,
                COIGenerationOptions(
                    desc_font_size=desc_font_size,
                    coi_type=coi_type,
                    selected_vehicle_count=0,
                    telemetry=telemetry,
                ),
                policy_id=int(policy.id),
            )
            if not result.pdf:
                self.operations.mark_failed(
                    claim,
                    error_code="coi_generation_failed",
                    safe_error_message="The certificate could not be generated.",
                )
                self.delivery.record_coi_audit(
                    "coi.generated",
                    "failure",
                    policy_id=int(policy.id),
                    correlation_id=result.correlation_id,
                    metadata={"source": "web", "job_uuid": job.job_uuid},
                )
                return

            filename = safe_coi_pdf_filename(
                str(payload.get("insured_name") or policy.insured_name or ""),
                str(holder.get("name") or ""),
            )
            stored = self.artifact_store.put(
                storage_key,
                result.pdf,
                content_type="application/pdf",
            )
            running = self.operations.get(job.job_uuid)
            if running is None:
                raise ApplicationValidationError("The certificate generation job was lost.")
            self.operations.attach_ready_artifact(
                running,
                artifact_uuid=str(uuid4()),
                storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
                storage_key=storage_key,
                filename=filename,
                content_type="application/pdf",
                byte_count=stored.size_bytes,
                sha256=stored.checksum_sha256,
                expires_at=self._now() + self.artifact_ttl,
                kind="coi_pdf",
                purpose=ArtifactPurpose.DOWNLOAD,
                result_slot="result",
            )
            self.operations.mark_succeeded(
                claim,
                result_summary={
                    "policy_id": int(policy.id),
                    "policy_number": str(payload.get("policy_number") or policy.policy_number or ""),
                    "insured_name": str(payload.get("insured_name") or policy.insured_name or ""),
                    "holder_name": str(holder.get("name") or ""),
                    "coi_type": coi_type,
                    "filename": filename,
                    "warnings": list(warnings),
                    "correlation_id": result.correlation_id,
                    "duration_ms": result.duration_ms,
                    "byte_count": stored.size_bytes,
                },
                audit_action="coi.generate_job_succeeded",
                audit_category="coi",
            )
            self.delivery.record_coi_audit(
                "coi.generated",
                "success",
                policy_id=int(policy.id),
                correlation_id=result.correlation_id,
                metadata={
                    "source": "web",
                    "job_uuid": job.job_uuid,
                    "byte_count": stored.size_bytes,
                    "coi_type": coi_type,
                },
            )
        except ApplicationValidationError:
            raise
        except Exception:
            if stored is not None:
                try:
                    self.artifact_store.delete(storage_key)
                except Exception:
                    pass
            try:
                self.operations.mark_failed(
                    claim,
                    error_code="coi_generation_failed",
                    safe_error_message="The certificate could not be generated.",
                )
            except Exception:
                pass
            raise ApplicationValidationError(
                "The certificate could not be generated.",
            ) from None
