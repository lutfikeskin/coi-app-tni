"""Validate and generate single/bulk COI artifacts into short-lived authorized jobs."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from core import business_time
from core.application.artifact_storage import ArtifactStore
from core.application.coi_coverage_overrides import (
    CoiCoverageFormInput,
    apply_coi_coverage_overrides,
    coverage_fingerprint_fields,
)
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_own_name import (
    COI_HOLDER_SOURCE_INSURED,
    insured_holder_record,
    is_own_name,
    validate_own_name_holder,
)
from core.application.coi_physical_damage import resolve_lienholder_input
from core.application.coi_query import normalize_holder_names
from core.application.coi_slots import evaluate_policy_coi_eligibility
from core.application.coi_snapshots import PrintedPolicy, interest_roles, printed_policies
from core.application.coi_sources import (
    apply_sources,
    preparation_changed,
    resolve_coverage,
    selected_sources,
    source_options,
    vehicle_policy,
)
from core.application.coi_workflow import (
    COIGeneratedInterest,
    COIGenerationOptions,
    COIInterestRecordResult,
    COIWorkflowService,
    align_additional_insured_clause,
    safe_bulk_zip_filename,
    safe_coi_pdf_filename,
)
from core.application.document_fingerprints import (
    pdf_sha256,
    record_fingerprint,
    stamp_document_id,
)
from core.application.document_issuances import DOCUMENT_KIND_CERTIFICATE
from core.application.dto.coi import (
    COI_TYPES,
    CoiCompositionJobRead,
    CoiGmailRecipients,
    CoiPreviewRead,
    CoiValidationResult,
)
from core.application.dto.operations import ArtifactPurpose, ArtifactStatus, JobStatus
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
)
from core.application.job_operations import JobOperationsService
from core.application.policy_service_support import policy_contact_email
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.collection_compare import coverage_compare_sig, driver_compare_sig, vehicle_compare_sig
from core.database import Artifact, DocumentFingerprintRecord, Job
from core.telemetry import TelemetryService
from modules.coi import COIGenerator
from modules.coi.holders import DEFAULT_HOLDERS_PATH, load_coi_holders
from policyextract._util.ids import new_correlation_id

logger = logging.getLogger(__name__)

COI_GENERATE_PDF_JOB_TYPE = "coi.generate_pdf"
COI_GENERATE_BULK_ZIP_JOB_TYPE = "coi.generate_bulk_zip"
COI_PREVIEW_JOB_TYPE = "coi.preview_pdf"
COI_COMPOSITION_JOB_TYPES = frozenset({COI_GENERATE_PDF_JOB_TYPE, COI_GENERATE_BULK_ZIP_JOB_TYPE})
DEFAULT_COI_ARTIFACT_TTL = timedelta(minutes=10)
DEFAULT_COI_PREVIEW_TTL = timedelta(minutes=10)
DEFAULT_COI_TYPE = "Additional Insured"
MAX_BULK_HOLDERS = 25
_PREVIEW_RESULT_SLOT = "preview"


def _clean_description(description: str | None) -> str:
    # Native form posts send textarea newlines as CRLF; HTMX sends LF. Normalize
    # so one idempotency key matches the same certificate from either path.
    return (description or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def coi_generate_request_fingerprint(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CoiGenerateOutcome:
    validation: CoiValidationResult
    job: CoiCompositionJobRead | None = None


@dataclass(frozen=True)
class CoiPreparation:
    validation: CoiValidationResult
    request_json: dict[str, object]
    fingerprint: str
    policy: Any
    payload: dict
    holder: dict
    coi_type: str
    selected_vehicles: tuple
    coverage: CoiCoverageFormInput
    vehicle_source: Any


@dataclass(frozen=True)
class CoiPreviewOutcome:
    validation: CoiValidationResult
    preview: CoiPreviewRead | None = None


class CoiCompositionService:
    """Actor-scoped COI validate + sync generate into Job + private PDF/ZIP artifact."""

    def __init__(
        self,
        session: Session,
        artifact_store: ArtifactStore,
        *,
        actor: AuditActor | None = None,
        holders_path: str | Path | None = None,
        generator_factory=None,
        now: Callable[[], datetime] = datetime.utcnow,
        artifact_ttl: timedelta = DEFAULT_COI_ARTIFACT_TTL,
        worker_id: str = "inline-coi-worker",
    ) -> None:
        self.session = session
        self.artifact_store = artifact_store
        self.actor = actor
        self.holders_path = Path(holders_path) if holders_path is not None else DEFAULT_HOLDERS_PATH
        # Resolved at construction time (not as a signature default) so tests can
        # monkeypatch the module-level COIGenerator before the service is built.
        self.generator_factory = (
            generator_factory if generator_factory is not None else COIGenerator
        )
        self._now = now
        self.artifact_ttl = artifact_ttl
        self.worker_id = worker_id
        self.portfolio = PortfolioService(session, actor=actor)
        self.operations = JobOperationsService(session, actor=actor, now=now)
        self.workflow = COIWorkflowService(
            session=session,
            actor=actor,
            generator_factory=self.generator_factory,
        )
        self.delivery = COIDeliveryService(session, actor=actor)

    def prepare_single(
        self,
        *,
        policy_id: int,
        holder_name: str,
        coi_type: str = DEFAULT_COI_TYPE,
        desc_font_size: int = 8,
        coverage: CoiCoverageFormInput | None = None,
        description: str | None = None,
        vehicle_ids: list[int] | tuple[int, ...] | None = None,
        insured_overrides: dict | None = None,
        holder_overrides: dict | None = None,
        holder_source: str = "",
    ) -> CoiPreparation:
        """Resolve and validate one certificate without creating a job or PDF.

        ``fingerprint`` hashes the exact generation request, so a later
        confirmation can prove that policy, holder, vehicles, coverage and
        description are unchanged. ``holder_source="insured"`` issues the
        certificate to the named insured itself instead of a library holder.
        """

        cleaned_type = self._clean_coi_type(coi_type)
        own_name = is_own_name(holder_source)
        holder_key = self._require_holder_key(holder_name, own_name=own_name)

        policy = self.portfolio.get_policy_by_id(int(policy_id))
        if policy is None:
            raise ResourceNotFoundError("That policy was not found.")

        holder = self._selected_holder(policy, holder_key, own_name=own_name)
        holder = self._apply_holder_overrides(holder, holder_overrides)

        coverage_input, sources = resolve_coverage(self.portfolio, policy, coverage, cleaned_type)
        vehicle_source = vehicle_policy(policy, sources)
        selected_vehicles = self._resolve_policy_vehicles(vehicle_source, vehicle_ids)
        if cleaned_type == "Lienholder" or coverage_input.include_physical_damage:
            coverage_input = resolve_lienholder_input(
                vehicle_source, selected_vehicles, coverage_input
            )
        payload, holder = self._compose_payload_and_holder(
            policy=policy,
            sources=sources,
            holder=holder,
            coi_type=cleaned_type,
            coverage=coverage_input,
            description=description,
            selected_vehicles=selected_vehicles,
            insured_overrides=insured_overrides,
        )
        errors, warnings = self.workflow.validate_generation(
            payload,
            holder,
            cleaned_type,
            selected_vehicles,
        )
        if own_name:
            own_errors, own_warnings = validate_own_name_holder(holder, cleaned_type)
            errors = [*errors, *own_errors]
            warnings = [*warnings, *own_warnings]
        validation = CoiValidationResult(
            errors=tuple(errors),
            warnings=tuple(warnings),
        )
        request_json: dict[str, object] = {
            "policy_id": int(policy.id),
            "customer_email": policy_contact_email(policy),
            "holder_name": str(holder.get("name") or holder_key),
            "holder": self._holder_snapshot(holder),
            "holders": [self._holder_snapshot(holder)],
            "coi_type": cleaned_type,
            "desc_font_size": int(desc_font_size),
            "mode": "single",
            "slot_versions": payload["slot_versions"],
            "description": str(holder.get("description") or ""),
            "vehicle_ids": [int(v.id) for v in selected_vehicles],
            **coverage_fingerprint_fields(
                coverage_input, coi_type=cleaned_type, resolved_payload=payload
            ),
        }
        if insured_overrides:
            # Bind certificate-only edits to both preview and job idempotency.
            request_json["insured_overrides_fingerprint"] = coi_generate_request_fingerprint(
                self._clean_insured_overrides(insured_overrides)
            )
        if own_name:
            # Only own-name requests carry the key, so library requests keep their hash.
            request_json["holder_source"] = COI_HOLDER_SOURCE_INSURED
        return CoiPreparation(
            validation=validation,
            request_json=request_json,
            fingerprint=coi_generate_request_fingerprint(request_json),
            policy=policy,
            payload=payload,
            holder=holder,
            coi_type=cleaned_type,
            selected_vehicles=tuple(selected_vehicles),
            coverage=coverage_input,
            vehicle_source=vehicle_source,
        )

    def generate_single(
        self,
        *,
        policy_id: int,
        holder_name: str,
        coi_type: str = DEFAULT_COI_TYPE,
        idempotency_key: str,
        desc_font_size: int = 8,
        coverage: CoiCoverageFormInput | None = None,
        description: str | None = None,
        vehicle_ids: list[int] | tuple[int, ...] | None = None,
        insured_overrides: dict | None = None,
        holder_overrides: dict | None = None,
        expected_fingerprint: str | None = None,
        holder_source: str = "",
        download: bool = False,
    ) -> CoiGenerateOutcome:
        key = self._require_idempotency_key(idempotency_key)
        inputs = {
            "policy_id": policy_id,
            "holder_name": holder_name,
            "coi_type": coi_type,
            "desc_font_size": desc_font_size,
            "coverage": coverage,
            "description": description,
            "vehicle_ids": vehicle_ids,
            "insured_overrides": insured_overrides,
            "holder_overrides": holder_overrides,
            "holder_source": holder_source,
        }
        delivery_input = None
        if download:
            delivery_input = coi_generate_request_fingerprint(
                {
                    **inputs,
                    "description": _clean_description(description),
                    "coverage": asdict(coverage) if coverage else None,
                    "preview": expected_fingerprint,
                }
            )
            replay = self._completed_delivery(key, COI_GENERATE_PDF_JOB_TYPE, delivery_input)
            if replay:
                return replay
        preparation = self._prepare_for_generation(expected_fingerprint, **inputs)
        validation = preparation.validation
        if validation.errors:
            return CoiGenerateOutcome(validation=validation)
        return self._create_and_run_job(
            job_type=COI_GENERATE_PDF_JOB_TYPE,
            request_json=preparation.request_json,
            idempotency_key=key,
            validation=validation,
            execute=lambda job: self._execute_generate_single(
                job,
                policy=preparation.policy,
                payload=preparation.payload,
                holder=preparation.holder,
                coi_type=preparation.coi_type,
                desc_font_size=int(desc_font_size),
                warnings=validation.warnings,
                selected_vehicle_count=len(preparation.selected_vehicles),
                delivery_input=delivery_input,
            ),
        )

    def _prepare_for_generation(self, expected_fingerprint, **inputs):
        try:
            preparation = self.prepare_single(**inputs)
        except ApplicationValidationError as exc:
            if exc.error_code == "coi.source_unavailable":
                raise preparation_changed() from exc
            raise
        if expected_fingerprint is not None and preparation.fingerprint != expected_fingerprint:
            raise preparation_changed()
        return preparation

    def _completed_delivery(self, key, job_type, delivery_input):
        # A native download leaves the old preview and versioned source keys in the form.
        job = (
            self.session.query(Job)
            .filter_by(
                actor_user_id=self.actor.user_id if self.actor else None,
                idempotency_key=key,
                job_type=job_type,
                status=JobStatus.SUCCEEDED.value,
            )
            .one_or_none()
        )
        if job is None or not job.result_summary_json.get("delivery_state"):
            return None
        summary = job.result_summary_json
        if (
            delivery_input != summary["delivery_input"]
            or self._delivery_state(job) != summary["delivery_state"]
        ):
            raise preparation_changed()
        detail = self._job_to_read(job)
        if not detail.artifact_ready:
            raise preparation_changed()
        return CoiGenerateOutcome(
            validation=CoiValidationResult(warnings=detail.warnings), job=detail
        )

    def _delivery_state(self, job):
        """Bind reuse to every policy version and its actual certificate facts."""
        request = job.request_json
        primary = self.portfolio.get_policy_by_id(request["policy_id"])
        if (
            primary is None
            or evaluate_policy_coi_eligibility(primary, business_time.today()).reason
        ):
            return None
        choices = source_options(self.portfolio, primary)
        policies = {primary.id: primary}
        for slot, (policy_id, _) in request["slot_versions"].items():
            if policy_id == primary.id:
                continue
            source = next(
                (s for s in choices.options.get(slot, ()) if s.policy.id == policy_id), None
            )
            if source is None:
                return None
            policies[policy_id] = source.policy

        # Canonical interest writes can replace child IDs. Compare their actual contents.
        return coi_generate_request_fingerprint(
            {
                str(policy.id): {
                    "version": policy.version,
                    "policy": self.workflow.build_generation_payload(policy),
                    "vehicles": sorted(map(vehicle_compare_sig, policy.vehicles)),
                    "drivers": sorted(map(driver_compare_sig, policy.drivers)),
                    "coverages": sorted(map(coverage_compare_sig, policy.coverages)),
                }
                for policy in policies.values()
            }
        )

    def generate_bulk(
        self,
        *,
        policy_id: int,
        holder_names: list[str] | tuple[str, ...],
        coi_type: str = DEFAULT_COI_TYPE,
        idempotency_key: str,
        desc_font_size: int = 8,
        coverage: CoiCoverageFormInput | None = None,
        description: str | None = None,
        vehicle_ids: list[int] | tuple[int, ...] | None = None,
        insured_overrides: dict | None = None,
        expected_fingerprint: str | None = None,
    ) -> CoiGenerateOutcome:
        key = self._require_idempotency_key(idempotency_key)
        cleaned_type = self._clean_coi_type(coi_type)
        names = normalize_holder_names(*holder_names)
        if not names:
            raise ApplicationValidationError(
                "Select at least one certificate holder.",
                field_errors=(FieldError("holder", "Required."),),
            )
        if len(names) > MAX_BULK_HOLDERS:
            raise ApplicationValidationError(
                f"Bulk generation is limited to {MAX_BULK_HOLDERS} holders.",
                field_errors=(
                    FieldError(
                        "holder",
                        f"Select at most {MAX_BULK_HOLDERS} holders.",
                    ),
                ),
            )

        delivery_input = coi_generate_request_fingerprint(
            {
                "policy_id": policy_id,
                "holder_names": names,
                "coi_type": cleaned_type,
                "desc_font_size": desc_font_size,
                "coverage": asdict(coverage) if coverage else None,
                "description": _clean_description(description),
                "vehicle_ids": vehicle_ids,
                "insured_overrides": insured_overrides,
                "preview": expected_fingerprint,
            }
        )
        replay = self._completed_delivery(key, COI_GENERATE_BULK_ZIP_JOB_TYPE, delivery_input)
        if replay:
            return replay
        prepared = self._prepare_for_generation(
            expected_fingerprint,
            policy_id=policy_id,
            holder_name=names[0],
            coi_type=cleaned_type,
            desc_font_size=desc_font_size,
            coverage=coverage,
            description=description,
            vehicle_ids=vehicle_ids,
            insured_overrides=insured_overrides,
        )
        policy, base_payload = prepared.policy, prepared.payload
        selected_vehicles = list(prepared.selected_vehicles)
        resolved = [prepared.holder]
        for name in names[1:]:
            resolved.append(self._selected_holder(policy, name, own_name=False))

        blocking_errors: list[str] = []
        warnings: list[str] = []
        eligible_holders: list[dict] = []
        for holder in resolved:
            holder_with_desc = self._holder_with_description(
                policy=prepared.vehicle_source,
                holder=holder,
                coi_type=cleaned_type,
                description=description,
                selected_vehicles=selected_vehicles,
                coverage=prepared.coverage,
            )
            holder_label = str(holder_with_desc.get("name") or "")
            errors, holder_warnings = self.workflow.validate_generation(
                base_payload,
                holder_with_desc,
                cleaned_type,
                selected_vehicles,
            )
            if errors:
                blocking_errors.extend(f"{holder_label}: {err}" for err in errors)
            else:
                eligible_holders.append(holder_with_desc)
            warnings.extend(f"{holder_label}: {warn}" for warn in holder_warnings)

        if not eligible_holders:
            validation = CoiValidationResult(
                errors=tuple(blocking_errors),
                warnings=tuple(warnings),
            )
            return CoiGenerateOutcome(validation=validation)

        validation = CoiValidationResult(
            errors=(),
            warnings=tuple(list(warnings) + blocking_errors),
        )

        request_json = dict(prepared.request_json)
        request_json.pop("holder")
        request_json.pop("holder_name")
        request_json.update(
            mode="bulk",
            holder_names=[str(h.get("name") or "") for h in eligible_holders],
            holders=[self._holder_snapshot(h) for h in eligible_holders],
            description=_clean_description(description),
        )
        return self._create_and_run_job(
            job_type=COI_GENERATE_BULK_ZIP_JOB_TYPE,
            request_json=request_json,
            idempotency_key=key,
            validation=validation,
            execute=lambda job: self._execute_generate_bulk(
                job,
                policy=policy,
                payload=base_payload,
                holders=eligible_holders,
                delivery_input=delivery_input,
                coi_type=cleaned_type,
                desc_font_size=int(desc_font_size),
                warnings=validation.warnings,
                selected_vehicles=selected_vehicles,
            ),
        )

    def generate_preview(
        self,
        *,
        policy_id: int,
        holder_name: str,
        coi_type: str = DEFAULT_COI_TYPE,
        desc_font_size: int = 8,
        coverage: CoiCoverageFormInput | None = None,
        description: str | None = None,
        vehicle_ids: list[int] | tuple[int, ...] | None = None,
        insured_overrides: dict | None = None,
        holder_overrides: dict | None = None,
        holder_source: str = "",
    ) -> CoiPreviewOutcome:
        """Render an independent, expiring draft so concurrent selections cannot overwrite it."""
        prepared = self.prepare_single(
            policy_id=policy_id,
            holder_name=holder_name,
            coi_type=coi_type,
            desc_font_size=desc_font_size,
            coverage=coverage,
            description=description,
            vehicle_ids=vehicle_ids,
            insured_overrides=insured_overrides,
            holder_overrides=holder_overrides,
            holder_source=holder_source,
        )
        if prepared.validation.errors:
            return CoiPreviewOutcome(validation=prepared.validation)
        policy, payload, holder = prepared.policy, prepared.payload, prepared.holder
        result = self.workflow.generate_pdf_from_payload(
            payload,
            holder,
            COIGenerationOptions(
                desc_font_size=int(desc_font_size),
                coi_type=prepared.coi_type,
                selected_vehicle_count=len(prepared.selected_vehicles),
            ),
            policy_id=int(policy.id),
        )
        if not result.pdf:
            raise ApplicationValidationError("The preview could not be generated.")

        job = self._create_preview_job(int(policy.id))
        filename = safe_coi_pdf_filename(
            str(payload.get("insured_name") or policy.insured_name or ""),
            str(holder.get("name") or ""),
        )
        storage_key = f"jobs/{job.job_uuid}/preview/{uuid4()}.pdf"
        stored = None
        try:
            stored = self.artifact_store.put(
                storage_key,
                result.pdf,
                content_type="application/pdf",
            )
            artifact = self.operations.attach_ready_artifact(
                job,
                artifact_uuid=str(uuid4()),
                storage_backend=getattr(self.artifact_store, "backend_name", "memory"),
                storage_key=storage_key,
                filename=filename,
                content_type="application/pdf",
                byte_count=stored.size_bytes,
                sha256=stored.checksum_sha256,
                expires_at=self._now() + DEFAULT_COI_PREVIEW_TTL,
                kind="coi_preview_pdf",
                purpose=ArtifactPurpose.PROCESSING,
                result_slot=_PREVIEW_RESULT_SLOT,
            )
            job.updated_at = self._now()
            job.request_json = {
                "policy_id": int(policy.id),
                "policy_version": policy.version,
                "coverage_sources": prepared.request_json.get("coverage_sources", {}),
                "slot_versions": prepared.request_json["slot_versions"],
            }
            self.session.flush()
        except Exception as exc:
            logger.warning("Could not store the COI preview: %s", type(exc).__name__)
            if stored is not None:
                try:
                    self.artifact_store.delete(storage_key)
                except Exception as delete_exc:
                    logger.warning(
                        "Could not delete a partial COI artifact after a failed generation: %s",
                        type(delete_exc).__name__,
                    )
            raise ApplicationValidationError("The preview could not be generated.") from None

        preview = CoiPreviewRead(
            fingerprint=prepared.fingerprint,
            job_uuid=str(job.job_uuid),
            artifact_uuid=str(artifact.artifact_uuid),
            filename=filename,
            byte_count=int(artifact.byte_count),
            content_type="application/pdf",
            expires_at=artifact.expires_at,
        )
        return CoiPreviewOutcome(validation=prepared.validation, preview=preview)

    def load_preview_bytes(self, job_uuid: str) -> tuple[bytes, str, str]:
        """Return (content, filename, content_type) for an owner-scoped draft preview."""

        actor_user_id = self.actor.user_id if self.actor else None
        query = self.session.query(Job).filter(
            Job.job_uuid == job_uuid,
            Job.job_type == COI_PREVIEW_JOB_TYPE,
        )
        if self.actor and self.actor.role not in {"admin", "system"}:
            query = query.filter(Job.actor_user_id == actor_user_id)
        job = query.one_or_none()
        if job is None:
            raise ResourceNotFoundError("COI preview was not found.")
        policy = self.portfolio.get_policy_by_id((job.request_json or {}).get("policy_id"))
        if policy is None or (job.request_json or {}).get("policy_version") != policy.version:
            raise ResourceNotFoundError("COI preview was not found.")
        try:
            selected_sources(self.portfolio, policy, job.request_json.get("coverage_sources") or {})
        except ApplicationValidationError:
            raise ResourceNotFoundError("COI preview was not found.") from None
        artifact = self._preview_artifact_for_job(job)
        if artifact is None or artifact.status != ArtifactStatus.READY.value:
            raise ResourceNotFoundError("COI preview was not found.")
        if artifact.expires_at is not None and artifact.expires_at <= self._now():
            raise ResourceNotFoundError("COI preview was not found.")
        content = self.artifact_store.get(str(artifact.storage_key))
        return content, str(artifact.filename), str(artifact.content_type)

    def list_history(self, *, limit: int = 50) -> list[CoiCompositionJobRead]:
        """Return the operator's generated COI jobs (PDF/ZIP), newest first, TTL-bounded."""

        jobs = self.operations.list_for_actor(
            job_types=COI_COMPOSITION_JOB_TYPES,
            limit=limit,
        )
        return [self._job_to_read(job) for job in jobs]

    def _create_preview_job(self, policy_id: int) -> Job:
        now = self._now()
        job = Job(
            job_uuid=str(uuid4()),
            job_type=COI_PREVIEW_JOB_TYPE,
            status=JobStatus.SUCCEEDED.value,
            request_json={"policy_id": int(policy_id)},
            request_fingerprint="preview",
            actor_user_id=self.actor.user_id if self.actor else None,
            available_at=now,
            created_at=now,
            updated_at=now,
            started_at=now,
            finished_at=now,
            result_summary_json={},
        )
        self.session.add(job)
        self.session.flush()
        return job

    def _preview_artifact_for_job(self, job: Job) -> Artifact | None:
        return (
            self.session.query(Artifact)
            .filter(Artifact.job_id == job.id, Artifact.result_slot == _PREVIEW_RESULT_SLOT)
            .one_or_none()
        )

    def _resolve_policy_vehicles(
        self,
        policy,
        vehicle_ids: list[int] | tuple[int, ...] | None,
    ) -> list:
        if not vehicle_ids:
            return []
        by_id = {
            int(v.id): v
            for v in (getattr(policy, "vehicles", None) or [])
            if getattr(v, "id", None) is not None
        }
        resolved: list = []
        seen: set[int] = set()
        unknown: list[str] = []
        for raw in vehicle_ids:
            try:
                vid = int(raw)
            except (TypeError, ValueError):
                unknown.append(str(raw))
                continue
            if vid in seen:
                continue
            vehicle = by_id.get(vid)
            if vehicle is None:
                unknown.append(str(vid))
                continue
            seen.add(vid)
            resolved.append(vehicle)
        if unknown:
            raise ApplicationValidationError(
                "One or more vehicles are not on this policy.",
                field_errors=(
                    FieldError(
                        "vehicle_id",
                        "Choose vehicles from this policy only.",
                    ),
                ),
            )
        return resolved

    def _compose_payload_and_holder(
        self,
        *,
        policy,
        sources,
        holder: dict,
        coi_type: str,
        coverage: CoiCoverageFormInput,
        description: str | None,
        selected_vehicles: list | None = None,
        insured_overrides: dict | None = None,
    ) -> tuple[dict, dict]:
        overrides = apply_coi_coverage_overrides(
            gl_policy_backed="gl" in sources,
            coi_type=coi_type,
            coverage=coverage,
            extra_overrides=self._clean_insured_overrides(insured_overrides),
        )
        payload = dict(self.workflow.build_generation_payload(policy, overrides=overrides))
        payload["coi_type"] = coi_type
        if coverage.include_physical_damage:
            if not selected_vehicles or not (coverage.comp_deductible or coverage.coll_deductible):
                raise ApplicationValidationError(
                    "Select vehicles with recorded physical damage coverage."
                )
            if payload.get("has_cargo"):
                raise ApplicationValidationError(
                    "Cargo and physical damage share a certificate row. Choose one."
                )
            payload["include_physical_damage"] = True
        description_policy = vehicle_policy(policy, sources)
        apply_sources(
            policy, sources, selected_vehicles or description_policy.vehicles, payload, coverage
        )
        holder_out = self._holder_with_description(
            policy=description_policy,
            holder=holder,
            coi_type=coi_type,
            description=description,
            selected_vehicles=selected_vehicles or [],
            coverage=coverage,
        )
        return payload, holder_out

    _INSURED_OVERRIDE_FIELDS = (
        "insured_name",
        "insured_address",
        "insured_city",
        "insured_state_code",
        "insured_zip",
        "carrier_name",
        "naic_number",
    )
    _HOLDER_OVERRIDE_FIELDS = ("name", "address", "city", "state", "zip", "email")

    def _clean_insured_overrides(self, raw: dict | None) -> dict[str, str]:
        """Certificate-only insured/carrier overlay; never persisted to the policy row."""
        if not raw:
            return {}
        cleaned: dict[str, str] = {}
        for field in self._INSURED_OVERRIDE_FIELDS:
            if field in raw and str(raw[field] or "").strip():
                cleaned[field] = str(raw[field]).strip()
        return cleaned

    def _apply_holder_overrides(self, holder: dict, raw: dict | None) -> dict:
        """Merge ad-hoc holder field edits onto the resolved library record."""
        if not raw:
            return holder
        merged = dict(holder)
        for field in self._HOLDER_OVERRIDE_FIELDS:
            if field in raw and (field == "email" or str(raw[field] or "").strip()):
                merged[field] = str(raw[field] or "").strip()
        return merged

    def _holder_with_description(
        self,
        *,
        policy,
        holder: dict,
        coi_type: str,
        description: str | None,
        selected_vehicles: list | None = None,
        coverage: CoiCoverageFormInput,
    ) -> dict:
        data = dict(holder or {})
        text = _clean_description(description)
        typed = (coverage.comp_deductible, coverage.coll_deductible)
        if not text:
            text = self.workflow.default_description(
                policy,
                coi_type,
                selected_vehicles or [],
                str(data.get("name") or ""),
                typed,
            )
        elif coi_type == "Lienholder" or coverage.include_physical_damage or coverage.ntl_source:
            text = self.workflow.refresh_vehicle_description(
                text, policy, coi_type, selected_vehicles or [], str(data.get("name") or ""), typed
            )
        data["description"] = align_additional_insured_clause(text, coverage.line_overrides)
        return data

    def job_request(self, job_uuid: str) -> dict[str, object] | None:
        """The stored request of a visible single or bulk COI job (type, vehicles, description)."""

        job = self._visible_coi_job(job_uuid)
        return dict(job.request_json or {}) if job is not None else None

    def job_detail(self, job_uuid: str) -> CoiCompositionJobRead | None:
        job = self._visible_coi_job(job_uuid)
        if job is None:
            return None
        return self._job_to_read(job)

    def _job_to_read(self, job: Job) -> CoiCompositionJobRead:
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
        content_type = "application/pdf"
        if artifact is not None:
            filename = str(artifact.filename or "")
            byte_count = int(artifact.byte_count) if artifact.byte_count is not None else None
            expires_at = artifact.expires_at
            content_type = str(artifact.content_type or content_type)
        if not filename:
            default_name = (
                "certificates.zip"
                if job.job_type == COI_GENERATE_BULK_ZIP_JOB_TYPE
                else "certificate.pdf"
            )
            filename = str(summary.get("filename") or default_name)
        warnings_raw = summary.get("warnings") or ()
        if isinstance(warnings_raw, str):
            warnings = (warnings_raw,)
        else:
            warnings = tuple(str(item) for item in warnings_raw)

        holder_names_raw = summary.get("holder_names") or request.get("holder_names") or ()
        if isinstance(holder_names_raw, str):
            holder_names = (holder_names_raw,)
        else:
            holder_names = tuple(str(item) for item in holder_names_raw if str(item).strip())
        if not holder_names and request.get("holder_name"):
            holder_names = (str(request.get("holder_name")),)

        holder_display = str(summary.get("holder_name") or request.get("holder_name") or "")
        if not holder_display and holder_names:
            if len(holder_names) == 1:
                holder_display = holder_names[0]
            else:
                holder_display = f"{len(holder_names)} holders"

        generated_count = summary.get("generated_count")
        failed_count = summary.get("failed_count")
        previewable = ready and content_type.startswith("application/pdf")

        return CoiCompositionJobRead(
            job_uuid=str(job.job_uuid),
            status=str(job.status),
            policy_id=(int(request["policy_id"]) if request.get("policy_id") is not None else None),
            policy_number=str(summary.get("policy_number") or ""),
            insured_name=str(summary.get("insured_name") or ""),
            holder_name=holder_display,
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
            job_type=str(job.job_type),
            content_type=content_type,
            holder_names=holder_names,
            generated_count=int(generated_count) if generated_count is not None else None,
            failed_count=int(failed_count) if failed_count is not None else None,
            previewable=previewable,
            created_at=job.created_at,
        )

    def _ready_artifact(self, job_uuid: str, *, require_pdf: bool = False):
        """Return the visible job's ready, unexpired artifact metadata (no store fetch)."""
        job = self._visible_coi_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("COI artifact was not found.")
        artifact = self.operations.artifact_for_job(job)
        if artifact is None or artifact.status != ArtifactStatus.READY.value:
            raise ResourceNotFoundError("COI artifact was not found.")
        if artifact.expires_at is not None and artifact.expires_at <= self._now():
            raise ResourceNotFoundError("COI artifact was not found.")
        content_type = str(artifact.content_type or "application/octet-stream")
        if require_pdf and not content_type.startswith("application/pdf"):
            raise ResourceNotFoundError("COI artifact was not found.")
        return artifact

    def ready_artifact_sha256(self, job_uuid: str, *, require_pdf: bool = False) -> str:
        """Return the ready artifact's recorded sha256 without fetching its bytes."""
        return str(self._ready_artifact(job_uuid, require_pdf=require_pdf).sha256)

    def ready_artifact_metadata(
        self,
        job_uuid: str,
        *,
        require_pdf: bool = False,
    ) -> tuple[str, str, str, str, int, str]:
        """Return (storage_key, filename, content_type, artifact_uuid, byte_count, sha256)
        without fetching artifact bytes from storage."""

        artifact = self._ready_artifact(job_uuid, require_pdf=require_pdf)
        return (
            str(artifact.storage_key),
            str(artifact.filename),
            str(artifact.content_type or "application/octet-stream"),
            str(artifact.artifact_uuid),
            int(artifact.byte_count),
            str(artifact.sha256),
        )

    def load_ready_artifact_bytes(
        self,
        job_uuid: str,
        *,
        require_pdf: bool = False,
    ) -> tuple[bytes, str, str, str]:
        """Return (content, filename, content_type, artifact_uuid) for a ready artifact."""

        artifact = self._ready_artifact(job_uuid, require_pdf=require_pdf)
        content_type = str(artifact.content_type or "application/octet-stream")
        storage_key = str(artifact.storage_key)
        content = self.artifact_store.get(storage_key)
        expected_size = int(artifact.byte_count)
        expected_sha = str(artifact.sha256)
        if len(content) != expected_size or hashlib.sha256(content).hexdigest() != expected_sha:
            raise ResourceNotFoundError("COI artifact was not found.")
        return (
            content,
            str(artifact.filename),
            content_type,
            str(artifact.artifact_uuid),
        )

    def record_download(
        self,
        *,
        job_uuid: str,
        artifact_uuid: str,
        byte_count: int,
        content: bytes | None = None,
        channel: str | None = None,
    ) -> None:
        """Record a delivered certificate. ``channel`` names where it went (for example
        ``bitrix_upload``); by default a PDF or ZIP downloaded from the web."""

        detail = self.job_detail(job_uuid)
        policy_id = detail.policy_id if detail is not None else None
        if policy_id is None:
            request_job = self._visible_coi_job(job_uuid)
            request = dict(request_job.request_json or {}) if request_job else {}
            policy_id = int(request["policy_id"]) if request.get("policy_id") is not None else 0
        correlation_id = detail.correlation_id if detail else None
        delivery_channel = channel or (
            "bulk_zip"
            if detail is not None and detail.job_type == COI_GENERATE_BULK_ZIP_JOB_TYPE
            else "single_pdf"
        )
        self.record_generated_interests_for_job(
            job_uuid,
            delivered_sha256=self.delivered_hashes(job_uuid, content) if content else None,
            correlation_id=correlation_id,
            delivery_channel=delivery_channel,
        )
        self.delivery.record_coi_audit(
            "coi.downloaded",
            "success",
            policy_id=int(policy_id or 0),
            correlation_id=correlation_id,
            metadata={
                "source": "web",
                "job_uuid": job_uuid,
                "artifact_uuid": artifact_uuid,
                "byte_count": byte_count,
                "job_type": detail.job_type if detail else None,
                "delivery_channel": delivery_channel,
            },
        )

    def record_generated_interests_for_job(
        self,
        job_uuid: str,
        *,
        holder_names: list[str] | tuple[str, ...] | None = None,
        delivered_sha256: Mapping[str, str] | None = None,
        correlation_id: str | None = None,
        delivery_channel: str = "single_pdf",
    ) -> list[COIInterestRecordResult]:
        """Persist generated COI holders after download or successful Gmail draft delivery.

        ``delivered_sha256`` maps holder name to the SHA-256 of the exact PDF
        delivered ("" for a single job's one PDF) so each issuance links to its
        fingerprint. Callers pass hashes they already hold; nothing is fetched.
        """
        interests = self._generated_interests_for_job(
            job_uuid,
            holder_names=holder_names,
        )
        if not interests:
            return []
        job = self._visible_coi_job(job_uuid)
        summary = job.result_summary_json
        tenant_id = self.portfolio.query.get_policy_tenant_id(interests[0].policy_id)
        # Every holder in a batch shares the first successful PDF's frozen rows.
        lines = ()
        if fingerprint_id := summary.get("fingerprint_id"):
            fingerprint = (
                self.session.query(DocumentFingerprintRecord)
                .filter_by(
                    id=fingerprint_id,
                    tenant_id=tenant_id,
                    document_kind=DOCUMENT_KIND_CERTIFICATE,
                )
                .one()
            )
            lines = tuple(PrintedPolicy.from_record(row) for row in fingerprint.coi_policies)
        roles = (
            interest_roles(lines, interests[0].interest_type)
            if lines
            else {interests[0].policy_id: interests[0].interest_type}
        )
        hashes = delivered_sha256 or summary.get("pdf_hashes") or {}
        track = (
            summary.get("delivery_state") and self._delivery_state(job) == summary["delivery_state"]
        )
        results: list[COIInterestRecordResult] = []
        for interest in interests:
            anchor_interest_id = None
            if not interest.own_name:
                for pid, role in roles.items():
                    result = self.workflow.record_generated_interest(
                        replace(interest, policy_id=pid, interest_type=role),
                        correlation_id=correlation_id,
                    )
                    if pid == interest.policy_id:
                        anchor_interest_id = result.interest_id
                    results.append(result)
            self.workflow.record_certificate_issuance(
                interest,
                interest_id=anchor_interest_id,
                delivery_channel=delivery_channel,
                correlation_id=correlation_id,
                content_sha256=hashes.get(interest.holder_name, hashes.get("")),
                policies=lines,
                tenant_id=tenant_id,
            )
        if track and any(result.created for result in results):
            # Only advance the replay state when we started at the generated state.
            # A later fresh download must never bless a concurrent policy edit.
            job.result_summary_json = {**summary, "delivery_state": self._delivery_state(job)}
        return results

    def _record_fingerprint(self, pdf, policy, holder_name, tenant_id, lines):
        return record_fingerprint(
            self.session,
            pdf,
            document_kind=DOCUMENT_KIND_CERTIFICATE,
            policy=policy,
            holder_name=holder_name,
            actor=self.actor,
            tenant_id=tenant_id,
            policies=lines,
        )

    def delivered_hashes(self, job_uuid: str, content: bytes) -> dict[str, str]:
        """Map holder name to certificate PDF hash for a downloaded artifact.

        A single job's PDF is keyed by "". Bulk ZIP members follow the order of
        the generated holder names, as the bulk Gmail drafts do.
        """
        if content.startswith(b"%PDF"):
            return {"": pdf_sha256(content)}
        detail = self.job_detail(job_uuid)
        names = list(detail.holder_names) if detail is not None else []
        hashes: dict[str, str] = {}
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                for name, member in zip(names, archive.namelist(), strict=False):
                    hashes.setdefault(name, pdf_sha256(archive.read(member)))
        except zipfile.BadZipFile:
            return {}
        return hashes

    def _holder_snapshot(self, holder: dict) -> dict[str, str]:
        return {
            "name": str(holder.get("name") or ""),
            "address": str(holder.get("address") or ""),
            "city": str(holder.get("city") or ""),
            "state": str(holder.get("state") or ""),
            "zip": str(holder.get("zip") or ""),
            "email": str(holder.get("email") or ""),
        }

    def gmail_recipient_defaults(self, job_uuid: str) -> CoiGmailRecipients:
        """Read delivery addresses captured with the generated certificates.

        Holder emails become To addresses; the customer email becomes CC.
        Older jobs have no email snapshot; use their policy's holder library and
        customer as a fallback. Never resolve a holder from another tenant.
        """
        job = self._visible_coi_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("COI generation job was not found.")
        request = dict(job.request_json or {})
        policy = self.portfolio.get_policy_by_id(request.get("policy_id"))
        if policy is None:
            raise ResourceNotFoundError("That policy was not found.")
        customer_email = request.get("customer_email")
        if customer_email is None:
            customer_email = policy_contact_email(policy)
        snapshots = request.get("holders") or [request.get("holder") or {}]
        library = None
        to_by_holder: dict[str, str] = {}
        for holder in snapshots:
            name = str(holder.get("name") or "")
            email = holder.get("email")
            if email is None:
                if library is None:
                    library = self.holder_library_for_policy(int(policy.id))
                email = (library.get(name) or {}).get("email")
            to_by_holder[name] = str(email or "").strip()
        cc = str(customer_email or "").strip()
        if is_own_name(str(request.get("holder_source") or "")):
            # The holder is the customer: it is already the To address.
            cc = ""
        return CoiGmailRecipients(to_by_holder=to_by_holder, cc=cc)

    def _generated_interests_for_job(
        self,
        job_uuid: str,
        *,
        holder_names: list[str] | tuple[str, ...] | None = None,
    ) -> list[COIGeneratedInterest]:
        job = self._visible_coi_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("COI generation job was not found.")
        request = dict(job.request_json or {})
        summary = dict(job.result_summary_json or {})
        policy_id_raw = request.get("policy_id")
        if policy_id_raw is None:
            return []
        policy_id = int(policy_id_raw)
        coi_type = str(summary.get("coi_type") or request.get("coi_type") or DEFAULT_COI_TYPE)

        snapshots_by_name: dict[str, dict[str, str]] = {}
        holders_raw = request.get("holders") or summary.get("holders") or ()
        if isinstance(holders_raw, dict):
            holders_raw = (holders_raw,)
        for raw in holders_raw:
            if not isinstance(raw, dict):
                continue
            snap = self._holder_snapshot(raw)
            name = snap["name"].strip()
            if name:
                snapshots_by_name[name] = snap
        single = request.get("holder")
        if isinstance(single, dict):
            snap = self._holder_snapshot(single)
            name = snap["name"].strip()
            if name:
                snapshots_by_name[name] = snap

        if holder_names is not None:
            names = [str(n).strip() for n in holder_names if str(n).strip()]
        else:
            names_raw = summary.get("holder_names") or request.get("holder_names") or ()
            if isinstance(names_raw, str):
                names = [names_raw.strip()] if names_raw.strip() else []
            else:
                names = [str(item).strip() for item in names_raw if str(item).strip()]
            if not names and request.get("holder_name"):
                names = [str(request.get("holder_name")).strip()]

        library = self.holder_library_for_policy(policy_id)
        own_name = is_own_name(str(request.get("holder_source") or ""))
        interests: list[COIGeneratedInterest] = []
        for name in names:
            snap = snapshots_by_name.get(name)
            if snap is None:
                record = library.get(name) or {}
                snap = self._holder_snapshot({"name": name, **record})
            if not snap["name"]:
                continue
            interests.append(
                COIGeneratedInterest(
                    policy_id=policy_id,
                    holder_name=snap["name"],
                    address=snap["address"],
                    city=snap["city"],
                    state=snap["state"],
                    zip_code=snap["zip"],
                    interest_type=coi_type,
                    own_name=own_name,
                )
            )
        return interests

    def _create_and_run_job(
        self,
        *,
        job_type: str,
        request_json: dict[str, object],
        idempotency_key: str,
        validation: CoiValidationResult,
        execute,
    ) -> CoiGenerateOutcome:
        job, created = self.operations.create_with_outbox(
            job_type=job_type,
            request_json=request_json,
            request_fingerprint=coi_generate_request_fingerprint(request_json),
            idempotency_key=idempotency_key,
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
                    job_type=detail.job_type,
                    content_type=detail.content_type,
                    holder_names=detail.holder_names,
                    generated_count=detail.generated_count,
                    failed_count=detail.failed_count,
                    previewable=detail.previewable,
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

        execute(job)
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
                job_type=detail.job_type,
                content_type=detail.content_type,
                holder_names=detail.holder_names,
                generated_count=detail.generated_count,
                failed_count=detail.failed_count,
                previewable=detail.previewable,
            ),
        )

    def _visible_coi_job(self, job_uuid: str) -> Job | None:
        job = self.operations.get_visible(job_uuid)
        if job is None or job.job_type not in COI_COMPOSITION_JOB_TYPES:
            return None
        return job

    def _require_idempotency_key(self, idempotency_key: str) -> str:
        key = (idempotency_key or "").strip()
        if not key or len(key) > 128:
            raise ApplicationValidationError(
                "A valid idempotency key is required.",
                field_errors=(FieldError("idempotency_key", "Required."),),
            )
        return key

    def _clean_coi_type(self, coi_type: str) -> str:
        cleaned_type = (coi_type or DEFAULT_COI_TYPE).strip() or DEFAULT_COI_TYPE
        if cleaned_type not in COI_TYPES:
            raise ApplicationValidationError(
                "Choose a valid certificate type.",
                field_errors=(FieldError("coi_type", "Unsupported certificate type."),),
            )
        return cleaned_type

    def holder_library_for_policy(self, policy_id: int) -> dict:
        tenant_id = self.portfolio.query.get_policy_tenant_id(policy_id)
        return load_coi_holders(self.holders_path, session=self.session, tenant_id=tenant_id)

    def _resolve_holder(self, holder_name: str, *, policy_id: int) -> dict | None:
        companies = self.holder_library_for_policy(policy_id)
        needle = holder_name.casefold()
        for name, record in companies.items():
            if str(name).casefold() == needle:
                data = dict(record or {})
                data.setdefault("name", name)
                return data
        return None

    @staticmethod
    def _require_holder_key(holder_name: str, *, own_name: bool) -> str:
        holder_key = (holder_name or "").strip()
        if not holder_key and not own_name:
            raise ApplicationValidationError(
                "Select a certificate holder.",
                field_errors=(FieldError("holder", "Required."),),
            )
        return holder_key

    def _selected_holder(self, policy, holder_key: str, *, own_name: bool) -> dict:
        """The library holder named ``holder_key``, or the insured itself for own-name COIs."""
        if own_name:
            return insured_holder_record(policy)
        holder = self._resolve_holder(holder_key, policy_id=int(policy.id))
        if holder is None:
            raise ApplicationValidationError(
                "That holder is not in the library.",
                field_errors=(FieldError("holder", "Choose a holder from the library."),),
            )
        return holder

    def _execute_generate_single(
        self,
        job: Job,
        *,
        policy,
        payload: dict,
        holder: dict,
        coi_type: str,
        desc_font_size: int,
        warnings: tuple[str, ...],
        selected_vehicle_count: int = 0,
        delivery_input: str | None = None,
    ) -> None:
        tenant_id = self.portfolio.query.get_policy_tenant_id(policy.id)
        lines = printed_policies(self.session, tenant_id, payload)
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
                    selected_vehicle_count=int(selected_vehicle_count),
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
            final_pdf = stamp_document_id(result.pdf)
            stored = self.artifact_store.put(
                storage_key,
                final_pdf,
                content_type="application/pdf",
            )
            fingerprint = self._record_fingerprint(
                final_pdf, policy, str(holder.get("name") or ""), tenant_id, lines
            )
            self.session.flush()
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
                    **(
                        {
                            "delivery_input": delivery_input,
                            "delivery_state": self._delivery_state(job),
                        }
                        if delivery_input
                        else {}
                    ),
                    "policy_id": int(policy.id),
                    "policy_number": str(
                        payload.get("policy_number") or policy.policy_number or ""
                    ),
                    "insured_name": str(payload.get("insured_name") or policy.insured_name or ""),
                    "holder_name": str(holder.get("name") or ""),
                    "holder_names": [str(holder.get("name") or "")],
                    "coi_type": coi_type,
                    "filename": filename,
                    "warnings": list(warnings),
                    "correlation_id": result.correlation_id,
                    "duration_ms": result.duration_ms,
                    "byte_count": stored.size_bytes,
                    "fingerprint_id": fingerprint.id,
                    "pdf_hashes": {"": fingerprint.content_sha256},
                    "generated_count": 1,
                    "failed_count": 0,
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
                except Exception as exc:
                    logger.warning(
                        "Could not delete a partial COI artifact after a failed generation: %s",
                        type(exc).__name__,
                    )
            try:
                self.operations.mark_failed(
                    claim,
                    error_code="coi_generation_failed",
                    safe_error_message="The certificate could not be generated.",
                )
            except Exception as exc:
                logger.warning("Could not mark a failed COI job as failed: %s", type(exc).__name__)
            raise ApplicationValidationError(
                "The certificate could not be generated.",
            ) from None

    def _execute_generate_bulk(
        self,
        job: Job,
        *,
        policy,
        payload: dict,
        holders: list[dict],
        delivery_input: str,
        coi_type: str,
        desc_font_size: int,
        warnings: tuple[str, ...],
        selected_vehicles: list | None = None,
    ) -> None:
        tenant_id = self.portfolio.query.get_policy_tenant_id(policy.id)
        lines = printed_policies(self.session, tenant_id, payload)
        claim = self.operations.claim(job.job_uuid, lease_owner=self.worker_id)
        if claim is None:
            refreshed = self.operations.get(job.job_uuid)
            if refreshed is not None and JobStatus(refreshed.status) == JobStatus.SUCCEEDED:
                return
            raise ApplicationValidationError(
                "The certificate generation job could not be claimed.",
            )

        storage_key = f"jobs/{job.job_uuid}/result/{uuid4()}.zip"
        stored = None
        correlation_id = new_correlation_id("coi")
        started = self._now()
        vehicles = list(selected_vehicles or [])
        try:
            fingerprints = []
            zip_buffer = io.BytesIO()
            generated_count = 0
            failed_count = 0
            issues: list[str] = []
            holder_names: list[str] = []
            insured_name = str(payload.get("insured_name") or policy.insured_name or "")

            with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for holder in holders:
                    holder_name = str(holder.get("name") or "")
                    prepared = self.workflow.prepare_bulk_pdf(
                        policy_data=payload,
                        holder_data=holder,
                        insured_name=insured_name,
                        holder_name=holder_name,
                        recipient_email=str(holder.get("email") or ""),
                        coi_type=coi_type,
                        selected_vehicles=vehicles,
                        desc_font_size=desc_font_size,
                    )
                    if prepared.errors:
                        failed_count += 1
                        issues.append(f"{holder_name}: " + "; ".join(prepared.errors))
                        continue
                    if prepared.warnings:
                        issues.extend(f"{holder_name}: {warn}" for warn in prepared.warnings)
                    pdf = prepared.pdf
                    if not pdf:
                        failed_count += 1
                        issues.append(f"{holder_name}: The certificate could not be generated.")
                        continue
                    filename = prepared.filename or safe_coi_pdf_filename(
                        insured_name,
                        holder_name,
                    )
                    final_pdf = stamp_document_id(pdf)
                    archive.writestr(filename, final_pdf)
                    fingerprints.append(
                        self._record_fingerprint(final_pdf, policy, holder_name, tenant_id, lines)
                    )
                    holder_names.append(holder_name)
                    generated_count += 1

            duration_ms = int((self._now() - started).total_seconds() * 1000)
            zip_bytes = zip_buffer.getvalue()
            if generated_count == 0:
                self.operations.mark_failed(
                    claim,
                    error_code="coi_bulk_generation_failed",
                    safe_error_message="No certificates were generated.",
                )
                self.delivery.record_bulk_generation_outcome(
                    policy_id=int(policy.id),
                    correlation_id=correlation_id,
                    status="failure",
                    duration_ms=duration_ms,
                    metadata={
                        "source": "web",
                        "job_uuid": job.job_uuid,
                        "generated_count": 0,
                        "failed_count": failed_count,
                        "output_bytes": 0,
                    },
                )
                return

            self.session.flush()
            filename = safe_bulk_zip_filename(insured_name)
            stored = self.artifact_store.put(
                storage_key,
                zip_bytes,
                content_type="application/zip",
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
                content_type="application/zip",
                byte_count=stored.size_bytes,
                sha256=stored.checksum_sha256,
                expires_at=self._now() + self.artifact_ttl,
                kind="coi_bulk_zip",
                purpose=ArtifactPurpose.DOWNLOAD,
                result_slot="result",
            )
            status = "success" if failed_count == 0 else "partial_success"
            merged_warnings = list(warnings) + issues
            self.operations.mark_succeeded(
                claim,
                result_summary={
                    "policy_id": int(policy.id),
                    "policy_number": str(
                        payload.get("policy_number") or policy.policy_number or ""
                    ),
                    "insured_name": insured_name,
                    "holder_name": (
                        holder_names[0]
                        if len(holder_names) == 1
                        else f"{len(holder_names)} holders"
                    ),
                    "holder_names": holder_names,
                    "delivery_input": delivery_input,
                    "delivery_state": self._delivery_state(job),
                    "fingerprint_id": fingerprints[0].id,
                    "pdf_hashes": {fp.holder_name: fp.content_sha256 for fp in fingerprints},
                    "coi_type": coi_type,
                    "filename": filename,
                    "warnings": merged_warnings,
                    "correlation_id": correlation_id,
                    "duration_ms": duration_ms,
                    "byte_count": stored.size_bytes,
                    "generated_count": generated_count,
                    "failed_count": failed_count,
                },
                audit_action="coi.generate_job_succeeded",
                audit_category="coi",
            )
            self.delivery.record_bulk_generation_outcome(
                policy_id=int(policy.id),
                correlation_id=correlation_id,
                status=status,
                duration_ms=duration_ms,
                metadata={
                    "source": "web",
                    "job_uuid": job.job_uuid,
                    "generated_count": generated_count,
                    "failed_count": failed_count,
                    "output_bytes": stored.size_bytes,
                    "coi_type": coi_type,
                },
            )
        except ApplicationValidationError:
            raise
        except Exception:
            if stored is not None:
                try:
                    self.artifact_store.delete(storage_key)
                except Exception as exc:
                    logger.warning(
                        "Could not delete a partial COI artifact after a failed generation: %s",
                        type(exc).__name__,
                    )
            try:
                self.operations.mark_failed(
                    claim,
                    error_code="coi_bulk_generation_failed",
                    safe_error_message="The bulk certificates could not be generated.",
                )
            except Exception as exc:
                logger.warning("Could not mark a failed COI job as failed: %s", type(exc).__name__)
            raise ApplicationValidationError(
                "The bulk certificates could not be generated.",
            ) from None
