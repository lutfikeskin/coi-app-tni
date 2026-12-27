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

from core.application.artifact_storage import (
    ArtifactAlreadyExistsError,
    ArtifactNotFoundError,
    ArtifactStore,
    StoredArtifact,
)
from core.application.canonical_policy_writer import UnsuccessfulProjectionError
from core.application.coi_summary_save import (
    MALFORMED_COI_DATA_ERROR_CODE,
    flatten_reviewed_coi_summary,
    validate_coi_summary_containers,
)
from core.application.dto.extraction_review import (
    TERMINAL_REVIEW_DISPOSITIONS,
    ExtractionReviewRead,
    ExtractionReviewRejectedCoverage,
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
    ApplicationError,
    ApplicationValidationError,
    FieldError,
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
    label_from_form,
    saved_corpus_file,
    saved_corpus_payloads,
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
    coverage_drafts_from_payload,
    is_endorsement_payload,
    merge_collection_overrides_for_save,
    normalize_policy_overrides,
    raise_collection_validation_error,
    sanitize_extraction_payload,
    vehicle_drafts_from_payload,
)
from core.application.identity_service import ReviewIdentityDecision
from core.application.job_operations import (
    JobIdempotencyConflictError,
    JobLeaseLostError,
    JobOperationsService,
)
from core.application.malware_scan import (
    MalwareScanner,
    MalwareScannerUnavailableError,
    build_malware_scanner,
)
from core.application.pdf_upload import (
    DEFAULT_MAX_PDF_PAGES,
    QuarantinedPdfUpload,
    store_quarantine_pdf,
)
from core.application.policy_factory import is_malformed_explicit_naic
from core.application.policy_review import PolicyReviewService
from core.audit import AuditActor, AuditService
from core.customer_resolver import CustomerResolver
from core.database import AppUser, Artifact, ExtractionRun, Job, get_session
from core.extraction_compare import is_labelled_golden
from core.extraction_service import ExtractionService
from core.logger import logger
from core.platform.config import DEFAULT_MAX_OUTSTANDING_JOBS_PER_USER
from core.platform.pdf_sandbox import UnsafePdfError, read_pdf
from policyextract.pdf.sandbox import SandboxedPdf
from policyextract.taxonomy import DOCUMENT_TYPES

try:
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - celery is optional for web-only installs

    class SoftTimeLimitExceeded(Exception):  # type: ignore[no-redef]
        """Placeholder when Celery is not installed; never raised."""


from core.platform.unit_of_work import UnitOfWork, register_post_commit_callback
from policyextract._util.naic import normalize_naic
from policyextract._util.policy_number import normalize_policy_number_for_matching
from policyextract.ontology.limits import FLAT_LIMIT_POLICY_KEYS
from policyextract.ontology.registry import coverage_rejection_reason_code
from policyextract.pipeline.canonical import assign_sole_vehicle
from policyextract.products.product_profiles import get_product_profile
from policyextract.prompting.schemas import CLASSIFICATION_SCHEMA
from policyextract.validation import (
    SystemReviewResult,
    ValidationFinding,
    ValidationResult,
    derive_system_review_disposition,
    derive_system_review_from_payload,
    is_known_validation_code,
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


_REQUIRED_SAVE_ERROR_CODE = "validation.required_fields"
FAST_SAVE_OVERRIDES_ERROR_CODE = "validation.fast_save_overrides_rejected"
FAST_SAVE_VERSION_REQUIRED_ERROR_CODE = "validation.fast_save_version_required"
INVALID_NAIC_ERROR_CODE = "validation.invalid_naic"
REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE = "storage.review_draft_unavailable"
_NULLISH_POLICY_NUMBER_TEXT = frozenset({"", "NULL", "NONE", "N/A", "NA", "NAN", "-"})
_NULLISH_INSURED_NAME_TEXT = frozenset({"", "NULL", "NONE", "N/A", "NAN", "-"})
_POLICY_FIELD_PATH_RE = re.compile(r"^(?:policy|coi_summary\.policies\[\d+\])\.([a-z0-9_]+)$")
_VEHICLE_FIELD_PATH_RE = re.compile(r"^vehicles\[\d+\](?:\..+)?$")
_COVERAGE_FIELD_PATH_RE = re.compile(r"^coverages\[\d+\](?:\..+)?$")
_PRIORITY_TO_DISPOSITION = {1: "PASS", 2: "REVIEW", 3: "BLOCK"}
_MAX_REJECTED_COVERAGES_DISPLAY = 40
_INVALID_NAIC_MESSAGE = "NAIC number must be a five-digit code."
_ALLOWED_REVIEW_DRAFT_KEYS = frozenset(
    {
        "policy_overrides",
        "collection_flags",
        "vehicle_drafts",
        "driver_drafts",
        "coverage_drafts",
        "interest_drafts",
        "match_meta",
    }
)
_ALLOWED_COLLECTION_FLAG_KEYS = frozenset({"vehicles", "drivers", "coverages", "interests"})
_DRAFT_ROW_LIST_KEYS = (
    "vehicle_drafts",
    "driver_drafts",
    "coverage_drafts",
    "interest_drafts",
)


def _validate_review_draft_payload(payload: object) -> dict:
    """Validate stored review-draft JSON structure, accepting legacy partial drafts."""
    if not isinstance(payload, dict) or not payload:
        raise ApplicationError(
            "The saved review draft is invalid. Discard the draft or reload to retry.",
            error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
        )
    if not set(payload).issubset(_ALLOWED_REVIEW_DRAFT_KEYS):
        raise ApplicationError(
            "The saved review draft is invalid. Discard the draft or reload to retry.",
            error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
        )
    if "policy_overrides" in payload:
        overrides = payload["policy_overrides"]
        if not isinstance(overrides, dict) or any(
            not isinstance(k, str) or isinstance(v, (dict, list)) for k, v in overrides.items()
        ):
            raise ApplicationError(
                "The saved review draft is invalid. Discard the draft or reload to retry.",
                error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
            )
    if "collection_flags" in payload:
        flags = payload["collection_flags"]
        if (
            not isinstance(flags, dict)
            or not set(flags).issubset(_ALLOWED_COLLECTION_FLAG_KEYS)
            or any(not isinstance(v, bool) for v in flags.values())
        ):
            raise ApplicationError(
                "The saved review draft is invalid. Discard the draft or reload to retry.",
                error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
            )
    if "match_meta" in payload and not isinstance(payload["match_meta"], dict):
        raise ApplicationError(
            "The saved review draft is invalid. Discard the draft or reload to retry.",
            error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
        )
    for list_key in _DRAFT_ROW_LIST_KEYS:
        if list_key in payload:
            rows = payload[list_key]
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ApplicationError(
                    "The saved review draft is invalid. Discard the draft or reload to retry.",
                    error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
                )
    return payload


def compute_review_state_token(
    result_summary: Mapping[str, object] | None,
    *,
    draft_version: int | None = None,
) -> str:
    """Compute a deterministic, PII-free state token for fast-save freshness checks."""
    summary = result_summary if isinstance(result_summary, Mapping) else {}
    if draft_version is not None:
        version = max(0, int(draft_version))
    else:
        try:
            version = max(0, int(summary.get("review_draft_version") or 0))
        except (TypeError, ValueError):
            version = 0
    canonical = json.dumps(
        {
            "result_artifact_uuid": str(summary.get("result_artifact_uuid") or ""),
            "draft_version": version,
            "draft_artifact_uuid": (
                str(summary.get("review_draft_artifact_uuid") or "") if version > 0 else ""
            ),
            "draft_sha256": (str(summary.get("review_draft_sha256") or "") if version > 0 else ""),
            "draft_updated_at": (
                str(summary.get("review_draft_updated_at") or "") if version > 0 else ""
            ),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _validate_payload_containers(payload: Mapping[str, object]) -> None:
    """Validate nested COI and collection structures before hydration or save."""
    validate_coi_summary_containers(payload)
    policy = payload.get("policy")
    if policy is not None and not isinstance(policy, dict):
        raise ApplicationValidationError(
            "Extracted policy section has an invalid structure.",
            error_code=MALFORMED_COI_DATA_ERROR_CODE,
            field_errors=(FieldError("policy", "Policy details must be an object."),),
        )
    coverages = payload.get("coverages")
    if isinstance(coverages, list):
        for index, row in enumerate(coverages):
            if not isinstance(row, dict):
                raise ApplicationValidationError(
                    "Extracted coverage data has an invalid row structure.",
                    error_code=MALFORMED_COI_DATA_ERROR_CODE,
                    field_errors=(
                        FieldError(f"coverages.{index}", "Coverage row must be an object."),
                    ),
                )
            limits = row.get("limits")
            if limits is not None and not isinstance(limits, dict):
                raise ApplicationValidationError(
                    "Extracted coverage limits have an invalid structure.",
                    error_code=MALFORMED_COI_DATA_ERROR_CODE,
                    field_errors=(
                        FieldError(
                            f"coverages.{index}.limits",
                            "Coverage limits must be an object.",
                        ),
                    ),
                )


def _raw_policy_naic_value(policy: Mapping[str, object] | None) -> str:
    if not isinstance(policy, Mapping):
        return ""
    if "naic_number" in policy:
        raw = policy.get("naic_number")
        if raw is None and "naic" in policy:
            raw = policy.get("naic")
    else:
        raw = policy.get("naic")
    if raw is None:
        return ""
    return str(raw).strip()


def _is_malformed_naic_for_review(
    policy: Mapping[str, object] | None,
    *,
    explicit_override_naic: str | None = None,
) -> bool:
    """Distinguish intentional clearing ('') from malformed explicit NAIC input."""
    if explicit_override_naic is not None:
        text = explicit_override_naic.strip()
        if not text:
            return False
        return normalize_naic(text) is None
    return is_malformed_explicit_naic(_raw_policy_naic_value(policy))


def _validate_raw_naic_before_save(
    reviewed: Mapping[str, object],
    *,
    explicit_override_naic: str | None = None,
) -> None:
    if is_endorsement_payload(reviewed):
        return
    policy = reviewed.get("policy")
    policy_map = policy if isinstance(policy, Mapping) else {}
    if _is_malformed_naic_for_review(policy_map, explicit_override_naic=explicit_override_naic):
        raise ApplicationValidationError(
            _INVALID_NAIC_MESSAGE,
            error_code=INVALID_NAIC_ERROR_CODE,
            field_errors=(FieldError("naic_number", _INVALID_NAIC_MESSAGE, "INVALID_NAIC"),),
        )


def _validate_required_save_fields(reviewed: Mapping[str, object]) -> None:
    """Validate DB-required fields before persistence so missing values return 422."""
    if is_endorsement_payload(reviewed):
        endorsement = reviewed.get("endorsement")
        endorsement_map = endorsement if isinstance(endorsement, Mapping) else {}
        parent_number = str(endorsement_map.get("parent_policy_number") or "").strip()
        if (
            not parent_number
            or parent_number.upper() in _NULLISH_POLICY_NUMBER_TEXT
            or not normalize_policy_number_for_matching(parent_number)
        ):
            raise ApplicationValidationError(
                "Parent policy number is required before saving an endorsement.",
                error_code=_REQUIRED_SAVE_ERROR_CODE,
                field_errors=(
                    FieldError(
                        "parent_policy_number",
                        "Parent policy number is required before saving.",
                    ),
                ),
            )
        return

    policy = reviewed.get("policy")
    policy_map = policy if isinstance(policy, Mapping) else {}
    policy_number = str(policy_map.get("policy_number") or "").strip()
    insured_name = str(policy_map.get("insured_name") or "").strip()
    field_errors: list[FieldError] = []
    if (
        not policy_number
        or policy_number.upper() in _NULLISH_POLICY_NUMBER_TEXT
        or not normalize_policy_number_for_matching(policy_number)
    ):
        field_errors.append(FieldError("policy_number", "Policy number is required before saving."))
    if not insured_name or insured_name.upper() in _NULLISH_INSURED_NAME_TEXT:
        field_errors.append(FieldError("insured_name", "Insured name is required before saving."))
    if field_errors:
        if len(field_errors) == 2:
            detail = "Policy number and insured name are required before saving."
        elif field_errors[0].field == "policy_number":
            detail = "Policy number is required before saving."
        else:
            detail = "Insured name is required before saving."
        raise ApplicationValidationError(
            detail,
            error_code=_REQUIRED_SAVE_ERROR_CODE,
            field_errors=tuple(field_errors),
        )


def _inspect_rejected_coverages(
    payload: Mapping[str, object],
) -> tuple[
    tuple[ExtractionReviewRejectedCoverage, ...],
    int,
    tuple[tuple[int, ExtractionReviewRejectedCoverage], ...],
]:
    """Scan the entire rejected_coverages list first, then bound only the display slice."""
    audit = payload.get("extraction_audit")
    if not isinstance(audit, Mapping):
        return (), 0, ()
    raw_items = audit.get("rejected_coverages")
    if not isinstance(raw_items, list):
        return (), 0, ()
    unresolved_indexed: list[tuple[int, ExtractionReviewRejectedCoverage]] = []
    for index, entry in enumerate(raw_items):
        if not isinstance(entry, Mapping):
            unresolved_indexed.append(
                (
                    index,
                    ExtractionReviewRejectedCoverage(
                        coverage_code="",
                        reason_code="MALFORMED_COVERAGE_ROW",
                    ),
                )
            )
            continue
        if entry.get("resolved_by_verification") is True:
            continue
        raw_code = entry.get("coverage_code")
        code = str(raw_code).strip()[:64] if raw_code not in (None, "") else ""
        reason_code = coverage_rejection_reason_code(entry.get("reason")) or ""
        if (
            not reason_code
            and str(entry.get("reason") or "").strip().lower() == "malformed_coverage_row"
        ):
            reason_code = "MALFORMED_COVERAGE_ROW"
        unresolved_indexed.append(
            (
                index,
                ExtractionReviewRejectedCoverage(
                    coverage_code=code,
                    reason_code=reason_code,
                ),
            )
        )
    display_items = tuple(
        item for _idx, item in unresolved_indexed[:_MAX_REJECTED_COVERAGES_DISPLAY]
    )
    return display_items, len(unresolved_indexed), tuple(unresolved_indexed)


def _extract_rejected_coverages(
    payload: Mapping[str, object],
) -> tuple[ExtractionReviewRejectedCoverage, ...]:
    """Return bounded unresolved extraction_audit.rejected_coverages entries for review display."""
    display_items, _total, _indexed = _inspect_rejected_coverages(payload)
    return display_items


def _extract_source_validation_findings(
    payload: Mapping[str, object],
) -> tuple[ValidationFinding, ...] | None:
    """Read validated M9 findings from a persisted payload, or None when absent/invalid."""
    validation = payload.get("validation")
    if not isinstance(validation, Mapping):
        return None
    raw_findings = validation.get("findings")
    if not isinstance(raw_findings, list):
        return None
    checked = derive_system_review_disposition(True, validation)
    if checked.reason_codes in {
        ("VALIDATION_METADATA_UNAVAILABLE",),
        ("VALIDATION_METADATA_MALFORMED",),
    }:
        return None
    findings: list[ValidationFinding] = []
    for item in raw_findings:
        if not isinstance(item, Mapping):
            return None
        severity = item.get("severity")
        code = item.get("code")
        if not isinstance(severity, str) or not isinstance(code, str):
            return None
        entity_key = item.get("entity_key")
        findings.append(
            ValidationFinding(
                severity=severity,
                code=code,
                field_path=str(item.get("field_path") or ""),
                entity_key=str(entity_key) if entity_key is not None else None,
                message=str(item.get("message") or ""),
            )
        )
    return tuple(findings)


def _comparable_policy_value(policy: Mapping[str, object], key: str) -> str:
    raw = policy.get(key)
    if (raw is None or raw == "") and key == "naic_number":
        raw = policy.get("naic")
    text = "" if raw is None else str(raw).strip()
    if key in {"effective_date", "expiration_date"} and text:
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%m/%d/%y"):
            try:
                return datetime.strptime(text, fmt).date().isoformat()
            except ValueError:
                continue
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(text).date().isoformat()
    return text


def _source_finding_repaired_by_edits(
    finding: ValidationFinding,
    *,
    has_product_profile: bool,
    has_fallback_profile: bool,
    edited_policy_fields: set[str],
    vehicles_edited: bool,
    coverages_edited: bool,
    hydrated_policy: Mapping[str, object],
) -> bool:
    """Return True only when operator edits directly targeted and re-validated this finding."""
    path = finding.field_path or ""
    if path.startswith("extraction_audit."):
        return False

    policy_match = _POLICY_FIELD_PATH_RE.fullmatch(path)
    if policy_match:
        field_name = policy_match.group(1)
        if finding.code == "INVALID_DATE_RANGE":
            return bool(edited_policy_fields & {"effective_date", "expiration_date"})
        if finding.code == "INVALID_DATE_FORMAT":
            return field_name in edited_policy_fields
        if finding.code == "MISSING_POLICY_NUMBER":
            return field_name in edited_policy_fields and (
                has_product_profile or bool(str(hydrated_policy.get("policy_number") or "").strip())
            )
        if finding.code == "INVALID_NAIC" and field_name in {"naic_number", "naic"}:
            if "naic_number" not in edited_policy_fields:
                return False
            new_naic = _raw_policy_naic_value(hydrated_policy)
            return not new_naic or normalize_naic(new_naic) is not None
        if not has_product_profile:
            return False
        return field_name in edited_policy_fields

    if _VEHICLE_FIELD_PATH_RE.fullmatch(path):
        if finding.code == "DUPLICATE_VIN":
            return (has_product_profile or has_fallback_profile) and vehicles_edited
        return has_product_profile and vehicles_edited

    if _COVERAGE_FIELD_PATH_RE.fullmatch(path):
        if finding.code in {"VEHICLE_ASSIGNMENT_REQUIRED", "BROKEN_VEHICLE_REFERENCE"}:
            return (has_product_profile or has_fallback_profile) and (
                coverages_edited or vehicles_edited
            )
        return has_product_profile and coverages_edited

    return False


def _merge_hydrated_system_review(
    *,
    source_payload: Mapping[str, object],
    source_review: SystemReviewResult,
    hydrated_payload: Mapping[str, object],
    prepared_candidate: Mapping[str, object] | None,
    fresh_validation: ValidationResult | None,
) -> SystemReviewResult:
    """Combine fresh candidate validation with unaddressed source findings without silent downgrades."""
    extractable = hydrated_payload.get("extractable")
    if extractable is False:
        return derive_system_review_disposition(False, fresh_validation)

    source_findings = _extract_source_validation_findings(source_payload)
    if source_findings is None:
        fresh_review = (
            derive_system_review_disposition(extractable, fresh_validation)
            if fresh_validation is not None
            else source_review
        )
        priority = max(source_review.priority, fresh_review.priority)
        disposition = _PRIORITY_TO_DISPOSITION[priority]
        combined_codes = (
            ()
            if disposition == "PASS"
            else tuple(source_review.reason_codes) + tuple(fresh_review.reason_codes)
        )
        return SystemReviewResult(disposition, priority, combined_codes)

    source_policy = (
        source_payload.get("policy") if isinstance(source_payload.get("policy"), Mapping) else {}
    )
    hydrated_policy = (
        hydrated_payload.get("policy")
        if isinstance(hydrated_payload.get("policy"), Mapping)
        else {}
    )
    candidate_policy = (
        prepared_candidate.get("policy")
        if isinstance(prepared_candidate, Mapping)
        and isinstance(prepared_candidate.get("policy"), Mapping)
        else hydrated_policy
    )
    policy_type = candidate_policy.get("policy_type")
    document_type = candidate_policy.get("document_type")
    has_product_profile = get_product_profile(policy_type, document_type) is not None
    has_fallback_profile = has_product_profile or get_product_profile(policy_type) is not None

    edited_policy_fields = {
        key
        for key in ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS
        if _comparable_policy_value(source_policy, key)
        != _comparable_policy_value(hydrated_policy, key)
    }
    vehicles_edited = vehicle_drafts_from_payload(
        source_payload.get("vehicles")
    ) != vehicle_drafts_from_payload(hydrated_payload.get("vehicles"))
    coverages_edited = coverage_drafts_from_payload(
        source_payload.get("coverages")
    ) != coverage_drafts_from_payload(hydrated_payload.get("coverages"))

    merged_findings: list[ValidationFinding] = list(
        fresh_validation.findings if fresh_validation is not None else ()
    )
    seen = {
        (item.severity, item.code, item.field_path, item.entity_key) for item in merged_findings
    }
    for item in source_findings:
        if _source_finding_repaired_by_edits(
            item,
            has_product_profile=has_product_profile,
            has_fallback_profile=has_fallback_profile,
            edited_policy_fields=edited_policy_fields,
            vehicles_edited=vehicles_edited,
            coverages_edited=coverages_edited,
            hydrated_policy=hydrated_policy,
        ):
            continue
        key = (item.severity, item.code, item.field_path, item.entity_key)
        if key not in seen:
            seen.add(key)
            merged_findings.append(item)
    return derive_system_review_disposition(extractable, ValidationResult(tuple(merged_findings)))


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
    expected_draft_version: int | None = None
    expected_state_token: str | None = None
    require_state_token: bool = False


def _evaluate_candidate_system_review(
    *,
    source_payload: Mapping[str, object],
    source_review: SystemReviewResult,
    hydrated_payload: Mapping[str, object],
    prepared_candidate: Mapping[str, object] | None,
    explicit_override_naic: str | None = None,
) -> tuple[SystemReviewResult, ValidationResult | None]:
    """Validate the exact merged candidate and preserve unresolved rejections/findings."""
    from core.application.policy_normalization import validate_extraction_candidate

    fresh_findings: list[ValidationFinding] = []
    validation: ValidationResult | None = None
    if not is_endorsement_payload(hydrated_payload) and isinstance(prepared_candidate, Mapping):
        candidate_for_validation = dict(prepared_candidate)
        if isinstance(source_payload.get("extraction_audit"), Mapping):
            candidate_for_validation["extraction_audit"] = source_payload["extraction_audit"]
        validation = validate_extraction_candidate(candidate_for_validation, raise_on_error=False)
        if validation is not None:
            fresh_findings.extend(validation.findings)

    # H2: Validate raw NAIC before canonicalization (even when document_type has no profile).
    hydrated_policy = (
        hydrated_payload.get("policy")
        if isinstance(hydrated_payload.get("policy"), Mapping)
        else {}
    )
    if not is_endorsement_payload(hydrated_payload) and _is_malformed_naic_for_review(
        hydrated_policy, explicit_override_naic=explicit_override_naic
    ):
        has_naic_finding = any(item.code == "INVALID_NAIC" for item in fresh_findings)
        if not has_naic_finding:
            fresh_findings.append(
                ValidationFinding(
                    "ERROR",
                    "INVALID_NAIC",
                    "policy.naic_number",
                    "policy[0]",
                    _INVALID_NAIC_MESSAGE,
                )
            )

    # M1: Check unresolved rejected_coverages across the ENTIRE list (never capped at 40).
    _display, _total_unresolved, unresolved_indexed = _inspect_rejected_coverages(source_payload)
    if unresolved_indexed:
        covered_paths = {item.field_path for item in fresh_findings}
        unmapped_code = (
            "UNMAPPED_REJECTION_REASON"
            if is_known_validation_code("UNMAPPED_REJECTION_REASON")
            else "MALFORMED_EXTRACTION_ROW"
        )
        for index, item in unresolved_indexed:
            base_path = f"extraction_audit.rejected_coverages[{index}]"
            if base_path in covered_paths or f"{base_path}.coverage_code" in covered_paths:
                continue
            if item.reason_code == "MALFORMED_COVERAGE_ROW":
                fresh_findings.append(
                    ValidationFinding(
                        "WARNING",
                        "MALFORMED_EXTRACTION_ROW",
                        base_path,
                        f"rejected_coverage[{index}]",
                        "One or more extracted rows had an invalid structure and were isolated for review.",
                    )
                )
            else:
                fresh_findings.append(
                    ValidationFinding(
                        "WARNING",
                        unmapped_code,
                        base_path,
                        f"rejected_coverage[{index}]",
                        "An extracted coverage row was rejected and requires review.",
                    )
                )

    effective_validation = (
        ValidationResult(tuple(fresh_findings))
        if (validation is not None or fresh_findings)
        else None
    )
    merged_review = _merge_hydrated_system_review(
        source_payload=source_payload,
        source_review=source_review,
        hydrated_payload=hydrated_payload,
        prepared_candidate=prepared_candidate,
        fresh_validation=effective_validation,
    )
    return merged_review, effective_validation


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

    def _count_outstanding_jobs(self) -> int:
        if self.actor is None or self.actor.user_id is None:
            return 0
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
        return int(outstanding)

    def _check_outstanding_job_cap(self) -> None:
        outstanding = self._count_outstanding_jobs()
        if outstanding >= self.max_outstanding_jobs_per_user:
            raise TooManyRequestsError(
                f"You already have {outstanding} uploads waiting or processing. "
                "Wait for some to finish before uploading more."
            )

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
        self._check_outstanding_job_cap()

    def _validate_upload_options(
        self,
        *,
        sha256: str,
        idempotency_key: str,
        requested_policy_type: str | None = None,
        requested_document_type: str | None = None,
        force_refresh: bool = False,
        purpose: str | None = None,
        corpus_intake: CorpusIntake | None = None,
    ) -> tuple[str, str | None, str | None, str | None, CorpusIntake | None, str]:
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
        return key, policy_type, document_type, job_purpose, intake, fingerprint

    def _find_existing_upload_job(self, *, key: str, fingerprint: str) -> CreatedJob | None:
        existing = (
            self.session.query(Job)
            .filter(
                Job.actor_user_id == (self.actor.user_id if self.actor else None),
                Job.idempotency_key == key,
            )
            .one_or_none()
        )
        if existing is None:
            return None
        if (
            existing.request_fingerprint != fingerprint
            or existing.job_type != EXTRACTION_PROCESS_PDF_JOB_TYPE
        ):
            raise JobIdempotencyConflictError(
                "The idempotency key was already used for different job options."
            )
        return CreatedJob(snapshot=self.operations.snapshot(existing), created=False)

    def precheck_process_pdf_upload(
        self,
        *,
        sha256: str,
        idempotency_key: str,
        requested_policy_type: str | None = None,
        requested_document_type: str | None = None,
        force_refresh: bool = False,
        purpose: str | None = None,
        corpus_intake: CorpusIntake | None = None,
    ) -> CreatedJob | None:
        """Short read-only admission check so S3 quarantine runs outside DB transactions."""
        key, _pt, _dt, _purpose, _intake, fingerprint = self._validate_upload_options(
            sha256=sha256,
            idempotency_key=idempotency_key,
            requested_policy_type=requested_policy_type,
            requested_document_type=requested_document_type,
            force_refresh=force_refresh,
            purpose=purpose,
            corpus_intake=corpus_intake,
        )
        existing = self._find_existing_upload_job(key=key, fingerprint=fingerprint)
        if existing is not None:
            return existing
        self._check_outstanding_job_cap()
        return None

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
        quarantined_upload: QuarantinedPdfUpload | None = None,
    ) -> CreatedJob:
        key, policy_type, document_type, job_purpose, intake, fingerprint = (
            self._validate_upload_options(
                sha256=sha256,
                idempotency_key=idempotency_key,
                requested_policy_type=requested_policy_type,
                requested_document_type=requested_document_type,
                force_refresh=force_refresh,
                purpose=purpose,
                corpus_intake=corpus_intake,
            )
        )
        if quarantined_upload is not None:
            existing = self._find_existing_upload_job(key=key, fingerprint=fingerprint)
            if existing is not None:
                return existing
            self._reserve_outstanding_job_slot()
            return self._create_job_with_source_artifact(
                upload=quarantined_upload,
                fingerprint=fingerprint,
                idempotency_key=key,
                requested_policy_type=policy_type,
                requested_document_type=document_type,
                force_refresh=bool(force_refresh),
                purpose=job_purpose,
                corpus_intake=intake,
                delete_on_duplicate=False,
            )

        caller_in_tx = self.session.in_transaction()
        existing = self._find_existing_upload_job(key=key, fingerprint=fingerprint)
        if existing is not None:
            return existing
        # Non-locking cap precheck so refused uploads never touch object storage.
        self._check_outstanding_job_cap()
        if not caller_in_tx:
            # Close the read-only transaction before S3/artifact network I/O.
            self.session.rollback()

        upload = store_quarantine_pdf(
            self.artifact_store,
            content=content,
            sha256=sha256,
            filename=filename,
            content_type=content_type,
            max_bytes=max_bytes if max_bytes is not None else 25 * 1024 * 1024,
        )
        try:
            existing = self._find_existing_upload_job(key=key, fingerprint=fingerprint)
            if existing is not None:
                if not caller_in_tx:
                    self.session.rollback()
                    with contextlib.suppress(Exception):
                        self.artifact_store.delete(upload.storage_key)
                else:
                    self._schedule_artifact_delete(artifact_id=None, storage_key=upload.storage_key)
                return existing
            self._reserve_outstanding_job_slot()
            result = self._create_job_with_source_artifact(
                upload=upload,
                fingerprint=fingerprint,
                idempotency_key=key,
                requested_policy_type=policy_type,
                requested_document_type=document_type,
                force_refresh=bool(force_refresh),
                purpose=job_purpose,
                corpus_intake=intake,
                delete_on_duplicate=False,
            )
            if not result.created:
                if not caller_in_tx:
                    self.session.rollback()
                    with contextlib.suppress(Exception):
                        self.artifact_store.delete(upload.storage_key)
                else:
                    self._schedule_artifact_delete(artifact_id=None, storage_key=upload.storage_key)
            return result
        except Exception:
            if not caller_in_tx:
                self.session.rollback()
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
        delete_on_duplicate: bool = True,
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
            if delete_on_duplicate:
                self._schedule_artifact_delete(artifact_id=None, storage_key=upload.storage_key)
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
        caller_in_tx = self.session.in_transaction()
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            return None
        staged = self._stage_job_detail(job)
        if not caller_in_tx:
            self.session.rollback()
        return self._finalize_job_detail(staged)

    def _stage_corpus_case(self, job: Job) -> dict[str, object]:
        summary = dict(job.result_summary_json or {})
        request_json = dict(job.request_json or {})
        corpus_saved = bool(summary.get("corpus_saved"))
        result_storage_key: str | None = None
        if not corpus_saved:
            result = self.operations.result_artifact_for_job(job)
            if result is not None and result.status == ArtifactStatus.READY.value:
                result_storage_key = str(result.storage_key)
        return {
            "corpus_saved": corpus_saved,
            "summary": summary,
            "request_json": request_json,
            "result_storage_key": result_storage_key,
        }

    def _load_staged_corpus_case(
        self, staged: Mapping[str, object], *, env=None
    ) -> tuple[dict, dict | None]:
        """Load corpus payloads outside any open DB transaction."""
        if staged["corpus_saved"]:
            return saved_corpus_payloads(
                staged["request_json"],  # type: ignore[arg-type]
                staged["summary"],  # type: ignore[arg-type]
                env=env,
            )
        result_storage_key = staged["result_storage_key"]
        if not isinstance(result_storage_key, str) or not result_storage_key:
            raise ApplicationValidationError(
                "This job has no durable review snapshot. Re-upload the PDF to "
                "generate a reviewable extraction result."
            )
        payload, load_error = self._load_result_payload_from_key(result_storage_key)
        if payload is None:
            raise ApplicationValidationError(
                load_error or "The review snapshot could not be loaded. Re-upload the PDF to retry."
            )
        return dict(payload), None

    def _corpus_case(self, job: Job, *, env=None) -> tuple[dict, dict | None]:
        """Return (pipeline result, saved golden or None). Raises when files are gone."""
        return self._load_staged_corpus_case(self._stage_corpus_case(job), env=env)

    def get_corpus_review_for_job(self, job_uuid: str) -> ExtractionReviewRead | None:
        """The labelling form: the saved golden or an empty one, never the pipeline's answer."""
        caller_in_tx = self.session.in_transaction()
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        canonical_job_uuid = str(job.job_uuid)
        staged_case = self._stage_corpus_case(job)
        summary = staged_case["summary"]
        request_json = staged_case["request_json"]
        assert isinstance(summary, dict) and isinstance(request_json, dict)
        display_filename = str(
            request_json.get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = bool(summary.get("corpus_saved")) or (
            source is not None and source.status == ArtifactStatus.READY.value
        )
        if not caller_in_tx:
            self.session.rollback()
        golden, problem = None, None
        try:
            _extracted, golden = self._load_staged_corpus_case(staged_case)
        except ApplicationValidationError as exc:
            problem = str(exc)
        return build_extraction_review_read(
            job_uuid=canonical_job_uuid,
            display_filename=display_filename,
            extraction_run_id=None,
            data=golden if golden and is_labelled_golden(golden) else {"policy": {}},
            preview=None,
            available=problem is None,
            unavailable_reason=problem,
            has_source_document=has_source_document,
            document_href=f"/admin/evaluation-corpus/jobs/{canonical_job_uuid}/document"
            if has_source_document
            else None,
            allow_skip=False,
        )

    def saved_corpus_label(self, job_uuid: str) -> dict | None:
        """The saved golden's ``_meta`` when a person labelled it, else None."""
        caller_in_tx = self.session.in_transaction()
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            if not caller_in_tx:
                self.session.rollback()
            return None
        staged_case = self._stage_corpus_case(job)
        if not caller_in_tx:
            self.session.rollback()
        _extracted, golden = self._load_staged_corpus_case(staged_case)
        return golden["_meta"] if golden and is_labelled_golden(golden) else None

    def _locked_corpus_job(self, job_uuid: str, expected_version: str | None) -> Job:
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Evaluation corpus job was not found.")
        self.session.refresh(job, with_for_update=True)
        if job.status != JobStatus.SUCCEEDED.value:
            raise ApplicationValidationError(
                "Corpus files can only be saved after extraction succeeds.",
            )
        saved_version = str((job.result_summary_json or {}).get("corpus_golden_sha256") or "")
        if expected_version is not None and expected_version != saved_version:
            raise StaleVersionError("This case changed. Reopen it before saving another version.")
        return job

    def compare_corpus_label(
        self,
        job_uuid: str,
        *,
        items: list[tuple[str, str]],
        expected_version: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> tuple[dict, dict]:
        """Show the pipeline's answer next to the label so far, and remember it was shown."""
        caller_in_tx = self.session.in_transaction()
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Evaluation corpus job was not found.")
        if job.status != JobStatus.SUCCEEDED.value:
            raise ApplicationValidationError(
                "Corpus files can only be saved after extraction succeeds.",
            )
        saved_version = str((job.result_summary_json or {}).get("corpus_golden_sha256") or "")
        if expected_version is not None and expected_version != saved_version:
            raise StaleVersionError("This case changed. Reopen it before saving another version.")
        staged_case = self._stage_corpus_case(job)
        if not caller_in_tx:
            self.session.rollback()

        label = label_from_form(items, complete=False)
        extracted, _golden = self._load_staged_corpus_case(staged_case, env=env)

        job = self._locked_corpus_job(job_uuid, expected_version)
        summary = dict(job.result_summary_json or {})
        if not summary.get("corpus_saved"):
            summary["corpus_pipeline_shown"] = True
            job.result_summary_json = summary
            self.session.flush()
        return extracted, label

    def save_corpus_case_for_job(
        self,
        job_uuid: str,
        *,
        items: list[tuple[str, str]],
        replace: bool = False,
        expected_version: str | None = None,
        repo_root=None,
        env: Mapping[str, str] | None = None,
    ):
        """Write PDF + extracted JSON + golden JSON + stub. Never creates a Policy."""
        caller_in_tx = self.session.in_transaction()
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Evaluation corpus job was not found.")
        if job.status != JobStatus.SUCCEEDED.value:
            raise ApplicationValidationError(
                "Corpus files can only be saved after extraction succeeds.",
            )
        precheck_summary = dict(job.result_summary_json or {})
        saved_version = str(precheck_summary.get("corpus_golden_sha256") or "")
        if expected_version is not None and expected_version != saved_version:
            raise StaleVersionError("This case changed. Reopen it before saving another version.")
        if bool(precheck_summary.get("corpus_saved")) and not replace:
            raise ApplicationValidationError(
                "This document is already saved to the corpus. Enable replace to overwrite.",
                field_errors=(FieldError("replace", "Already saved."),),
            )
        staged_case = self._stage_corpus_case(job)
        source = self.operations.source_artifact_for_job(job)
        source_storage_key = (
            str(source.storage_key)
            if source is not None and source.status == ArtifactStatus.READY.value
            else None
        )
        if not caller_in_tx:
            self.session.rollback()

        golden = label_from_form(items)
        extracted, previous = self._load_staged_corpus_case(staged_case, env=env)
        if staged_case["corpus_saved"]:
            pdf_bytes = saved_corpus_file(
                staged_case["request_json"],  # type: ignore[arg-type]
                staged_case["summary"],  # type: ignore[arg-type]
                "pdf",
                env=env,
            )
        else:
            if not source_storage_key:
                raise ApplicationValidationError(
                    "The source PDF is no longer available.",
                )
            try:
                pdf_bytes = self.artifact_store.get(source_storage_key)
            except Exception:
                raise ApplicationValidationError(
                    "The source PDF is no longer available.",
                ) from None

        job = self._locked_corpus_job(job_uuid, expected_version)
        summary = dict(job.result_summary_json or {})
        saved = bool(summary.get("corpus_saved"))
        if saved and not replace:
            raise ApplicationValidationError(
                "This document is already saved to the corpus. Enable replace to overwrite.",
                field_errors=(FieldError("replace", "Already saved."),),
            )
        request = dict(job.request_json or {})
        intake = intake_from_corpus_metadata(
            dict(request.get("corpus") or {}),
            source_filename=str(request.get("display_filename") or "document.pdf"),
        )
        if intake.tier != "private":
            raise ApplicationValidationError(
                "Web-authored corpus fixtures must use the private holdout tier.",
                field_errors=(FieldError("tier", "Only private holdouts can be saved here."),),
            )
        saved_at = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        relabelled = previous is not None and is_labelled_golden(previous)
        golden["_meta"].update(
            labelled_by=self.actor.user_id if self.actor else None,
            labelled_at=saved_at,
            # Whether the first label was made before the pipeline's answer was shown.
            labelled_blind=previous["_meta"].get("labelled_blind") is True
            if relabelled
            else previous is None and not summary.get("corpus_pipeline_shown"),
            revised=relabelled,
        )
        destination = write_corpus_case(
            intake,
            pdf_bytes=pdf_bytes,
            extracted=sanitize_extraction_payload(extracted),
            edited=golden,
            repo_root=repo_root if repo_root is not None else corpus_repo_root(env=env),
            env=env,
            replace=saved,
            exact_slug=corpus_slug_from_summary(summary, intake) if saved else None,
            golden_only=saved,
        )
        summary["corpus_golden_sha256"] = hashlib.sha256(
            destination.golden_path.read_bytes()
        ).hexdigest()
        summary["corpus_extracted_sha256"] = hashlib.sha256(
            destination.extracted_path.read_bytes()
        ).hexdigest()
        summary["corpus_reviewer_id"] = self.actor.user_id if self.actor else None
        summary["corpus_saved"] = True
        summary["corpus_slug"] = destination.slug
        summary["corpus_pdf_path"] = destination.relative_pdf
        summary["corpus_golden_path"] = destination.relative_golden
        summary["corpus_saved_at"] = saved_at
        job.result_summary_json = summary
        self.session.flush()
        return destination

    def detail(self, job_uuid: str) -> ExtractionJobDetail | None:
        caller_in_tx = self.session.in_transaction()
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        staged = self._stage_job_detail(job)
        if not caller_in_tx:
            self.session.rollback()
        return self._finalize_job_detail(staged)

    def list_recent_jobs(self, *, limit: int = 25) -> list[ExtractionJobDetail]:
        """Return the actor's operational extraction jobs newest-first."""
        caller_in_tx = self.session.in_transaction()
        jobs = self.operations.list_for_actor(
            job_types=SUPPORTED_EXTRACTION_JOB_TYPES, limit=max(limit * 4, 50)
        )
        operational = [job for job in jobs if self._job_purpose(job) != EVALUATION_CORPUS_PURPOSE]
        staged = [self._stage_job_detail(job) for job in operational[:limit]]
        if not caller_in_tx:
            self.session.rollback()
        return [self._finalize_job_detail(item) for item in staged]

    def list_corpus_jobs(self, *, limit: int = 50) -> list[ExtractionJobDetail]:
        caller_in_tx = self.session.in_transaction()
        jobs = self.operations.list_for_actor(
            job_types=SUPPORTED_EXTRACTION_JOB_TYPES, limit=max(limit * 4, 80)
        )
        corpus = [job for job in jobs if self._job_purpose(job) == EVALUATION_CORPUS_PURPOSE]
        staged = [self._stage_job_detail(job) for job in corpus[:limit]]
        if not caller_in_tx:
            self.session.rollback()
        return [self._finalize_job_detail(item) for item in staged]

    def next_corpus_job_to_review(self, current_job_uuid: str, *, limit: int = 80) -> str | None:
        """The next extracted, unsaved corpus job after the current one, in queue order."""

        jobs = self.operations.list_for_actor(
            job_types=SUPPORTED_EXTRACTION_JOB_TYPES, limit=max(limit * 4, 80)
        )
        queue = [job for job in jobs if self._job_purpose(job) == EVALUATION_CORPUS_PURPOSE]
        queue = queue[:limit]
        ids = [job.job_uuid for job in queue]
        start = ids.index(current_job_uuid) + 1 if current_job_uuid in ids else 0
        for job in queue[start:] + queue[:start]:
            if job.job_uuid == current_job_uuid or job.status != JobStatus.SUCCEEDED.value:
                continue
            if (job.result_summary_json or {}).get("corpus_saved"):
                continue
            # Expired PDFs and snapshots leave the job succeeded but unreviewable.
            if self._artifact_available(
                self.operations.source_artifact_for_job(job)
            ) and self._artifact_available(self.operations.result_artifact_for_job(job)):
                return job.job_uuid
        return None

    @staticmethod
    def _artifact_available(artifact: Artifact | None) -> bool:
        if artifact is None or artifact.status != ArtifactStatus.READY.value:
            return False
        return artifact.expires_at is None or artifact.expires_at > datetime.utcnow()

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

        caller_in_tx = self.session.in_transaction()
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        status = JobStatus(job.status)
        if status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            raise OperationNotRetryableError(
                "Only failed or cancelled extraction jobs can be retried."
            )

        payload = dict(job.request_json or {})
        source_job_uuid = str(job.job_uuid)
        retry_fingerprint: dict[str, object] = {
            "document_sha256": str(payload.get("document_sha256") or "").lower(),
            "requested_policy_type": str(payload.get("requested_policy_type") or ""),
            "force_refresh": bool(payload.get("force_refresh")),
            "retry_of": source_job_uuid,
        }
        retry_document_type = str(payload.get("requested_document_type") or "").strip()
        if retry_document_type:
            retry_fingerprint["requested_document_type"] = retry_document_type
        fingerprint = extraction_request_fingerprint(retry_fingerprint)
        existing = self._find_existing_upload_job(key=retry_key, fingerprint=fingerprint)
        if existing is not None:
            return existing

        source = self.operations.source_artifact_for_job(job)
        static_reason = self._retry_unavailable_reason_without_store(job, source)
        if static_reason:
            raise OperationNotRetryableError(static_reason)
        assert source is not None
        source_storage_key = str(source.storage_key)
        source_sha256 = str(source.sha256)
        source_content_type = str(source.content_type)
        source_filename = str(source.filename)

        if not caller_in_tx:
            # Close read-only DB transaction before artifact_store network I/O.
            self.session.rollback()

        try:
            content = self.artifact_store.get(source_storage_key)
        except Exception:
            raise OperationNotRetryableError(
                "The original PDF could not be read for retry. Upload it again."
            ) from None

        new_storage_key = f"extractions/retry/{uuid4()}/retry_source.pdf"
        stored = self.artifact_store.put(new_storage_key, content, content_type=source_content_type)
        try:
            job = self._visible_extraction_job(job_uuid)
            if job is None:
                raise ResourceNotFoundError("Extraction job was not found.")
            rechecked_status = JobStatus(job.status)
            if rechecked_status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
                raise OperationNotRetryableError(
                    "Only failed or cancelled extraction jobs can be retried."
                )
            existing = self._find_existing_upload_job(key=retry_key, fingerprint=fingerprint)
            if existing is not None:
                if not caller_in_tx:
                    self.session.rollback()
                    with contextlib.suppress(Exception):
                        self.artifact_store.delete(new_storage_key)
                else:
                    self._schedule_artifact_delete(artifact_id=None, storage_key=new_storage_key)
                return existing

            new_job, created = self.operations.create_with_outbox(
                job_type=EXTRACTION_PROCESS_PDF_JOB_TYPE,
                request_json={
                    "artifact_uuid": "",
                    "document_sha256": source_sha256,
                    "requested_policy_type": payload.get("requested_policy_type", ""),
                    "requested_document_type": payload.get("requested_document_type", ""),
                    "force_refresh": payload.get("force_refresh", False),
                    "display_filename": payload.get("display_filename", ""),
                    "retry_of": source_job_uuid,
                },
                request_fingerprint=fingerprint,
                idempotency_key=retry_key,
                audit_action="extraction.job_requested",
                audit_category="extraction",
            )
            if not created:
                if not caller_in_tx:
                    self.session.rollback()
                    with contextlib.suppress(Exception):
                        self.artifact_store.delete(new_storage_key)
                else:
                    self._schedule_artifact_delete(artifact_id=None, storage_key=new_storage_key)
                return CreatedJob(snapshot=self.operations.snapshot(new_job), created=False)

            now = datetime.utcnow()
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
                content_type=source_content_type,
                filename=source_filename,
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
                metadata={
                    "source_job_uuid": source_job_uuid,
                    "source_status": rechecked_status.value,
                },
                commit=False,
            )
            return CreatedJob(snapshot=self.operations.snapshot(new_job), created=True)
        except Exception:
            if not caller_in_tx:
                self.session.rollback()
            with contextlib.suppress(Exception):
                self.artifact_store.delete(new_storage_key)
            raise

    @staticmethod
    def _retry_unavailable_reason_without_store(job: Job, source: Artifact | None) -> str:
        status = JobStatus(job.status)
        if status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
            return "Only failed or cancelled extraction jobs can be retried."
        if source is None or source.status == ArtifactStatus.REJECTED.value:
            return "The original PDF is no longer available for retry. Upload it again."
        if source.expires_at is not None and source.expires_at <= datetime.utcnow():
            return "The original PDF has expired. Upload it again."
        return ""

    def _retry_unavailable_reason(self, job: Job, source: Artifact | None) -> str:
        static_reason = self._retry_unavailable_reason_without_store(job, source)
        if static_reason:
            return static_reason
        assert source is not None
        try:
            self.artifact_store.stat(str(source.storage_key))
        except Exception:
            return "The original PDF could not be read for retry. Upload it again."
        return ""

    def _stage_job_detail(self, job: Job) -> dict[str, object]:
        source = self.operations.source_artifact_for_job(job)
        result = self.operations.result_artifact_for_job(job)
        summary = dict(job.result_summary_json or {})
        run_id = summary.get("extraction_run_id")
        static_reason = self._retry_unavailable_reason_without_store(job, source)
        return {
            "snapshot": self.operations.snapshot(job),
            "source_artifact": (
                self.operations.artifact_descriptor(source, job_uuid=job.job_uuid)
                if source is not None
                else None
            ),
            "result_artifact": (
                self.operations.artifact_descriptor(result, job_uuid=job.job_uuid)
                if result is not None
                else None
            ),
            "extraction_run_id": int(run_id) if run_id is not None else None,
            "display_filename": str(
                (job.request_json or {}).get("display_filename")
                or (source.filename if source is not None else "")
            ),
            "has_review_payload": (
                result is not None and result.status == ArtifactStatus.READY.value
            ),
            "static_retry_reason": static_reason,
            "source_storage_key": (
                str(source.storage_key) if source is not None and not static_reason else None
            ),
            "purpose": self._job_purpose(job),
            "corpus": dict((job.request_json or {}).get("corpus") or {}),
        }

    def _finalize_job_detail(self, staged: dict[str, object]) -> ExtractionJobDetail:
        retry_unavailable_reason = str(staged["static_retry_reason"] or "")
        source_key = staged.get("source_storage_key")
        if not retry_unavailable_reason and isinstance(source_key, str):
            try:
                self.artifact_store.stat(source_key)
            except Exception:
                retry_unavailable_reason = (
                    "The original PDF could not be read for retry. Upload it again."
                )
        return ExtractionJobDetail(
            snapshot=staged["snapshot"],  # type: ignore[arg-type]
            source_artifact=staged["source_artifact"],  # type: ignore[arg-type]
            result_artifact=staged["result_artifact"],  # type: ignore[arg-type]
            extraction_run_id=staged["extraction_run_id"],  # type: ignore[arg-type]
            display_filename=str(staged["display_filename"]),
            has_review_payload=bool(staged["has_review_payload"]),
            can_retry=not retry_unavailable_reason,
            retry_unavailable_reason=retry_unavailable_reason,
            purpose=str(staged["purpose"]),
            corpus=dict(staged["corpus"]),  # type: ignore[arg-type]
        )

    def _job_detail(self, job: Job) -> ExtractionJobDetail:
        return self._finalize_job_detail(self._stage_job_detail(job))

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

    @staticmethod
    def _draft_version_from_summary(summary: Mapping[str, object] | None) -> int:
        if not isinstance(summary, Mapping):
            return 0
        try:
            return max(0, int(summary.get("review_draft_version") or 0))
        except (TypeError, ValueError):
            return 0

    def _stage_draft_descriptor(
        self, job: Job, summary: Mapping[str, object]
    ) -> tuple[bool, str | None, bool, str | None]:
        """Return (draft_expected, storage_key, artifact_available, expected_sha256)."""
        draft_version = self._draft_version_from_summary(summary)
        artifact = self.operations.draft_artifact_for_job(job)
        draft_expected = draft_version > 0 or artifact is not None
        if not draft_expected:
            return False, None, False, None
        if not self._artifact_available(artifact):
            return True, None, False, None
        assert artifact is not None
        summary_sha = str(summary.get("review_draft_sha256") or "").strip().lower()
        artifact_sha = str(artifact.sha256 or "").strip().lower()
        if summary_sha and artifact_sha and summary_sha != artifact_sha:
            return True, None, False, None
        expected_sha256 = summary_sha or artifact_sha
        if not expected_sha256:
            return True, None, False, None
        return True, str(artifact.storage_key), True, expected_sha256

    def get_review_for_job(
        self, job_uuid: str, *, confidence_filter: str = ""
    ) -> ExtractionReviewRead | None:
        caller_in_tx = self.session.in_transaction()
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        result_artifact = self.operations.result_artifact_for_job(job)
        canonical_job_uuid = str(job.job_uuid)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = source is not None and source.status == ArtifactStatus.READY.value
        document_href = (
            f"/policies/process/jobs/{canonical_job_uuid}/document" if has_source_document else None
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
        result_storage_key = (
            str(result_artifact.storage_key)
            if result_artifact is not None and result_artifact.status == ArtifactStatus.READY.value
            else None
        )
        draft_expected, draft_storage_key, draft_available, draft_expected_sha256 = (
            (False, None, False, None)
            if disposition_str
            else self._stage_draft_descriptor(job, summary)
        )

        if not caller_in_tx:
            # Close read-only DB transaction before artifact_store network I/O.
            self.session.rollback()

        if result_storage_key is None:
            return build_extraction_review_read(
                job_uuid=canonical_job_uuid,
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

        payload, load_error = self._load_result_payload_from_key(result_storage_key)
        if payload is None:
            return build_extraction_review_read(
                job_uuid=canonical_job_uuid,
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

        draft_payload: dict | None = None
        if draft_expected:
            try:
                if not draft_available or not draft_storage_key:
                    raise ApplicationError(
                        "The saved review draft could not be loaded. Reload and try again.",
                        error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
                    )
                draft_payload = self._load_review_draft_from_key(
                    draft_storage_key,
                    expected_sha256=draft_expected_sha256,
                )
            except ApplicationError as exc:
                return build_extraction_review_read(
                    job_uuid=canonical_job_uuid,
                    display_filename=display_filename,
                    extraction_run_id=extraction_run_id,
                    data=None,
                    preview=None,
                    available=False,
                    unavailable_reason=exc.detail,
                    review_disposition=disposition_str,
                    review_policy_id=review_policy_id_int,
                    system_review=self._system_review_for(summary, payload),
                    save_idempotency_key=save_key,
                    skip_idempotency_key=skip_key,
                    allow_skip=allow_skip,
                )

        # Re-check ownership in a fresh short DB scope after artifact reads.
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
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
            preloaded_draft=draft_payload,
            preloaded_draft_provided=True,
        )

    def get_corpus_document(self, job_uuid: str, *, env=None) -> tuple[bytes, str, str] | None:
        caller_in_tx = self.session.in_transaction()
        job = self._visible_corpus_job(job_uuid)
        if job is None:
            return None
        summary = dict(job.result_summary_json or {})
        request_json = dict(job.request_json or {})
        if summary.get("corpus_saved"):
            if not caller_in_tx:
                self.session.rollback()
            content = saved_corpus_file(request_json, summary, "pdf", env=env)
            return content, "source.pdf", "application/pdf"
        return self._read_source_document(job, close_tx_before_read=not caller_in_tx)

    def get_source_document(self, job_uuid: str) -> tuple[bytes, str, str] | None:
        """Only serve operational uploads through Process Policies."""
        caller_in_tx = self.session.in_transaction()
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        return self._read_source_document(job, close_tx_before_read=not caller_in_tx)

    def _read_source_document(
        self, job: Job, *, close_tx_before_read: bool = False
    ) -> tuple[bytes, str, str] | None:
        source = self.operations.source_artifact_for_job(job)
        if source is None or source.status != ArtifactStatus.READY.value:
            return None
        storage_key = str(source.storage_key)
        filename = str(source.filename or "document.pdf")
        content_type = str(source.content_type or "application/pdf")
        if close_tx_before_read:
            self.session.rollback()
        try:
            content = self.artifact_store.get(storage_key)
        except Exception:
            return None
        return content, filename, content_type

    def oldest_pending_review_job_uuid(self, *, exclude_job_uuid: str | None = None) -> str | None:
        """Return the oldest still-outstanding review job for Save & Next, if any."""
        caller_in_tx = self.session.in_transaction()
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
        staged: list[tuple[object, int, str, dict[str, object], str]] = []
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
            staged.append(
                (job.created_at, int(job.id), str(job.job_uuid), summary, str(result.storage_key))
            )
        if not caller_in_tx:
            self.session.rollback()

        pending: list[tuple[int, object, int, str]] = []
        for created_at, job_id, candidate_uuid, summary, result_key in staged:
            stored = system_review_from_summary(summary)
            if stored is not None:
                system_review = stored
            else:
                payload, _err = self._load_result_payload_from_key(result_key)
                system_review = self._system_review_for(summary, payload)
            # The query is already oldest-first/id-first.  Keeping those
            # values as tie-breakers makes the rank change deterministic.
            pending.append(
                (
                    -system_review.priority,
                    created_at,
                    job_id,
                    candidate_uuid,
                )
            )
        pending.sort(key=lambda item: item[:3])
        return pending[0][3] if pending else None

    def upsert_review_draft(
        self,
        job_uuid: str,
        *,
        expected_draft_version: int,
        expected_state_token: str | None = None,
        require_state_token: bool = False,
        replace_legacy_limit_edits: bool = False,
        policy_overrides: Mapping[str, object] | None = None,
        collection_overrides: ReviewCollectionOverrides | None = None,
        match_meta: Mapping[str, object] | None = None,
    ) -> ExtractionReviewRead:
        caller_in_tx = self.session.in_transaction()
        job = self._require_succeeded_job(job_uuid)
        summary = dict(job.result_summary_json or {})
        if summary.get("review_disposition"):
            raise ApplicationValidationError(
                "Review drafts cannot be updated after the review is completed.",
            )
        current_version = self._draft_version_from_summary(summary)
        initial_draft_artifact_uuid = str(summary.get("review_draft_artifact_uuid") or "")
        initial_draft_sha256 = str(summary.get("review_draft_sha256") or "")
        initial_result_artifact_uuid = str(summary.get("result_artifact_uuid") or "")
        initial_state_token = compute_review_state_token(summary, draft_version=current_version)
        try:
            expected = int(expected_draft_version)
        except (TypeError, ValueError):
            expected = -1
        if expected != current_version:
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )
        if require_state_token and not (expected_state_token or "").strip():
            raise StaleVersionError(
                "This review draft changed or this page is out of date. Reload and try again.",
            )
        if expected_state_token is not None and (
            str(expected_state_token).strip() != initial_state_token
        ):
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )
        result_artifact = self.operations.result_artifact_for_job(job)
        if result_artifact is None or result_artifact.status != ArtifactStatus.READY.value:
            raise ApplicationValidationError("This job has no durable review snapshot.")
        result_storage_key = str(result_artifact.storage_key)
        canonical_job_uuid = str(job.job_uuid)
        draft_expected, draft_storage_key, draft_available, draft_expected_sha256 = (
            self._stage_draft_descriptor(job, summary)
        )
        source = self.operations.source_artifact_for_job(job)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = source is not None and source.status == ArtifactStatus.READY.value
        document_href = (
            f"/policies/process/jobs/{canonical_job_uuid}/document" if has_source_document else None
        )
        run_id_raw = summary.get("extraction_run_id")
        extraction_run_id = int(run_id_raw) if run_id_raw is not None else None

        if not caller_in_tx:
            # Close read-only DB transaction before artifact_store reads and writes.
            self.session.rollback()

        result_payload, load_error = self._load_result_payload_from_key(result_storage_key)
        if result_payload is None:
            raise ApplicationValidationError(
                load_error or "This job has no durable review snapshot.",
            )
        if draft_expected:
            if not draft_available or not draft_storage_key:
                raise ApplicationError(
                    "The saved review draft could not be loaded. Reload and try again.",
                    error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
                )
            prior_draft = self._load_review_draft_from_key(
                draft_storage_key,
                expected_sha256=draft_expected_sha256,
            )
        else:
            prior_draft = {}

        overrides = normalize_policy_overrides(policy_overrides)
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
        draft_body = json.dumps(draft_payload, ensure_ascii=True, default=str).encode("utf-8")
        new_storage_key, stored = self._put_review_draft_bytes(
            canonical_job_uuid,
            draft_body,
            version=new_version,
        )

        # Fenced DB transaction: recheck ownership, status, disposition, and version.
        try:
            job = self._require_succeeded_job(job_uuid)
            self.session.refresh(job, with_for_update=True)
            if job.status != JobStatus.SUCCEEDED.value:
                raise ApplicationValidationError(
                    "Review actions are only available after extraction succeeds.",
                )
            locked_summary = dict(job.result_summary_json or {})
            if locked_summary.get("review_disposition"):
                raise ApplicationValidationError(
                    "Review drafts cannot be updated after the review is completed.",
                )
            locked_version = self._draft_version_from_summary(locked_summary)
            if (
                locked_version != expected
                or str(locked_summary.get("review_draft_artifact_uuid") or "")
                != initial_draft_artifact_uuid
                or str(locked_summary.get("review_draft_sha256") or "") != initial_draft_sha256
                or str(locked_summary.get("result_artifact_uuid") or "")
                != initial_result_artifact_uuid
            ):
                raise StaleVersionError(
                    "This review draft changed after you opened it. Reload and try again.",
                )
            if expected_state_token is not None and (
                str(expected_state_token).strip()
                != compute_review_state_token(locked_summary, draft_version=locked_version)
            ):
                raise StaleVersionError(
                    "This review draft changed after you opened it. Reload and try again.",
                )
            self._write_review_draft_artifact(
                job,
                draft_payload,
                version=new_version,
                stored_override=(new_storage_key, stored),
            )
            system_review = self._system_review_for(locked_summary, result_payload)
            return self._build_hydrated_review(
                job,
                payload=result_payload,
                display_filename=display_filename,
                extraction_run_id=extraction_run_id,
                disposition_str=None,
                review_policy_id_int=None,
                system_review=system_review,
                save_key=str(uuid4()),
                skip_key=str(uuid4()),
                has_source_document=has_source_document,
                document_href=document_href,
                preloaded_draft=draft_payload,
                preloaded_draft_provided=True,
            )
        except Exception:
            if not caller_in_tx:
                self.session.rollback()
            with contextlib.suppress(Exception):
                self.artifact_store.delete(new_storage_key)
            raise

    def _execute_discard_review_draft(
        self,
        job_uuid: str,
        *,
        expected_draft_version: int | None = None,
        expected_state_token: str | None = None,
        require_freshness: bool = False,
    ) -> ExtractionReviewRead:
        caller_in_tx = self.session.in_transaction()
        job = self._require_succeeded_job(job_uuid)
        summary = dict(job.result_summary_json or {})
        if summary.get("review_disposition"):
            raise ApplicationValidationError(
                "Review drafts cannot be discarded after the review is completed.",
            )
        initial_draft_version = self._draft_version_from_summary(summary)
        initial_draft_artifact_uuid = str(summary.get("review_draft_artifact_uuid") or "")
        initial_draft_sha256 = str(summary.get("review_draft_sha256") or "")
        initial_result_artifact_uuid = str(summary.get("result_artifact_uuid") or "")
        initial_state_token = compute_review_state_token(
            summary, draft_version=initial_draft_version
        )
        if require_freshness and (
            expected_draft_version is None or not (expected_state_token or "").strip()
        ):
            raise StaleVersionError(
                "This review draft changed or this page is out of date. Reload and try again.",
            )
        if (
            expected_draft_version is not None
            and int(expected_draft_version) != initial_draft_version
        ):
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )
        if expected_state_token is not None and (
            str(expected_state_token).strip() != initial_state_token
        ):
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )
        canonical_job_uuid = str(job.job_uuid)
        source = self.operations.source_artifact_for_job(job)
        result_artifact = self.operations.result_artifact_for_job(job)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = source is not None and source.status == ArtifactStatus.READY.value
        document_href = (
            f"/policies/process/jobs/{canonical_job_uuid}/document" if has_source_document else None
        )
        run_id_raw = summary.get("extraction_run_id")
        extraction_run_id = int(run_id_raw) if run_id_raw is not None else None
        result_storage_key = (
            str(result_artifact.storage_key)
            if result_artifact is not None and result_artifact.status == ArtifactStatus.READY.value
            else None
        )
        if not caller_in_tx:
            # Close read-only DB transaction before artifact_store network I/O.
            self.session.rollback()

        result_payload: dict | None = None
        load_error: str | None = None
        if result_storage_key is not None:
            result_payload, load_error = self._load_result_payload_from_key(result_storage_key)

        job = self._require_succeeded_job(job_uuid)
        self.session.refresh(job, with_for_update=True)
        if job.status != JobStatus.SUCCEEDED.value:
            raise ApplicationValidationError(
                "Review actions are only available after extraction succeeds.",
            )
        locked_summary = dict(job.result_summary_json or {})
        if locked_summary.get("review_disposition"):
            raise ApplicationValidationError(
                "Review drafts cannot be discarded after the review is completed.",
            )
        locked_draft_version = self._draft_version_from_summary(locked_summary)
        if (
            locked_draft_version != initial_draft_version
            or str(locked_summary.get("review_draft_artifact_uuid") or "")
            != initial_draft_artifact_uuid
            or str(locked_summary.get("review_draft_sha256") or "") != initial_draft_sha256
            or str(locked_summary.get("result_artifact_uuid") or "") != initial_result_artifact_uuid
        ):
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )
        if (
            expected_draft_version is not None
            and int(expected_draft_version) != locked_draft_version
        ):
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )
        if expected_state_token is not None and (
            str(expected_state_token).strip()
            != compute_review_state_token(locked_summary, draft_version=locked_draft_version)
        ):
            raise StaleVersionError(
                "This review draft changed after you opened it. Reload and try again.",
            )
        self._clear_review_draft(job)
        cleared_summary = dict(job.result_summary_json or {})
        save_key = str(uuid4())
        skip_key = str(uuid4())
        if result_payload is None:
            return build_extraction_review_read(
                job_uuid=canonical_job_uuid,
                display_filename=display_filename,
                extraction_run_id=extraction_run_id,
                data=None,
                preview=None,
                available=False,
                unavailable_reason=(
                    load_error
                    or "This job has no durable review snapshot. Re-upload the PDF to "
                    "generate a reviewable extraction result."
                ),
                review_disposition=None,
                review_policy_id=None,
                system_review=self._system_review_for(cleared_summary),
                save_idempotency_key=save_key,
                skip_idempotency_key=skip_key,
                allow_skip=True,
            )
        system_review = self._system_review_for(cleared_summary, result_payload)
        return self._build_hydrated_review(
            job,
            payload=result_payload,
            display_filename=display_filename,
            extraction_run_id=extraction_run_id,
            disposition_str=None,
            review_policy_id_int=None,
            system_review=system_review,
            save_key=save_key,
            skip_key=skip_key,
            has_source_document=has_source_document,
            document_href=document_href,
            preloaded_draft=None,
            preloaded_draft_provided=True,
        )

    def discard_review_draft(
        self,
        job_uuid: str,
        *,
        expected_draft_version: int | None = None,
        expected_state_token: str | None = None,
        require_freshness: bool = False,
    ) -> ExtractionReviewRead:
        """Discard a job-owned review draft inside the caller's transaction."""
        return self._execute_discard_review_draft(
            job_uuid,
            expected_draft_version=expected_draft_version,
            expected_state_token=expected_state_token,
            require_freshness=require_freshness,
        )

    def save_review(self, command: JobReviewSaveCommand) -> ReviewDispositionResult:
        """Persist one reviewed job while enforcing single-read fail-closed fast-save gates."""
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
            require_pass=command.require_pass,
            expected_draft_version=command.expected_draft_version,
            expected_state_token=command.expected_state_token,
            require_state_token=command.require_state_token,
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
        require_pass: bool = False,
        expected_draft_version: int | None = None,
        expected_state_token: str | None = None,
        require_state_token: bool = False,
    ) -> ReviewDispositionResult:
        key = self._require_idempotency_key(idempotency_key)
        caller_in_tx = self.session.in_transaction()

        # Phase 1: short DB read of ownership, idempotency, draft metadata, and storage keys.
        job = self._require_succeeded_job(job_uuid)
        existing = self._replay_or_conflict_disposition(
            job, key, expected_actions=("saved", "noop_acknowledged")
        )
        if existing is not None:
            self._schedule_expired_artifact_cleanup(job)
            return existing

        # B1: Fast-save MUST strictly reject any submitted field overrides/edits.
        if require_pass and (bool(policy_overrides) or collection_overrides is not None):
            raise ApplicationValidationError(
                "Fast-save cannot accept submitted field edits. Open review to edit and save.",
                error_code=FAST_SAVE_OVERRIDES_ERROR_CODE,
                field_errors=(
                    FieldError("save_mode", "Submitted edits are not allowed on fast-save."),
                ),
            )

        initial_summary = dict(job.result_summary_json or {})
        initial_draft_version = self._draft_version_from_summary(initial_summary)
        initial_draft_artifact_uuid = str(initial_summary.get("review_draft_artifact_uuid") or "")
        initial_draft_sha256 = str(initial_summary.get("review_draft_sha256") or "")
        initial_result_artifact_uuid = str(initial_summary.get("result_artifact_uuid") or "")
        if (
            expected_draft_version is not None
            and int(expected_draft_version) != initial_draft_version
        ):
            raise StaleVersionError(
                "This extraction review changed after you opened it. Reload and try again.",
            )
        if not require_pass and require_state_token and not (expected_state_token or "").strip():
            raise StaleVersionError(
                "This extraction review changed or this page is out of date. Reload and try again.",
            )
        if expected_state_token is not None and (
            str(expected_state_token).strip()
            != compute_review_state_token(initial_summary, draft_version=initial_draft_version)
        ):
            raise StaleVersionError(
                "This extraction review changed after you opened it. Reload and try again.",
            )

        result_artifact = self.operations.result_artifact_for_job(job)
        if result_artifact is None or result_artifact.status != ArtifactStatus.READY.value:
            raise ApplicationValidationError("This job has no durable review snapshot.")
        result_storage_key = str(result_artifact.storage_key)
        draft_expected, draft_storage_key, draft_available, draft_expected_sha256 = (
            self._stage_draft_descriptor(job, initial_summary)
        )

        if not caller_in_tx:
            # Close read-only DB transaction before artifact_store network reads.
            self.session.rollback()

        # Phase 2: Read result snapshot ONCE and draft snapshot ONCE (fail-closed!).
        raw_artifact, load_error = self._load_result_payload_from_key(result_storage_key)
        if raw_artifact is None:
            raise ApplicationValidationError(
                load_error or "This job has no durable review snapshot.",
            )
        draft: dict | None = None
        if draft_expected:
            if not draft_available or not draft_storage_key:
                raise ApplicationError(
                    "The saved review draft could not be loaded. Reload and try again.",
                    error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
                )
            draft = self._load_review_draft_from_key(
                draft_storage_key,
                expected_sha256=draft_expected_sha256,
            )

        # Phase 3: Fenced DB write transaction — recheck ownership, status, disposition, draft version.
        job = self._require_succeeded_job(job_uuid)
        self.session.refresh(job, with_for_update=True)
        if job.status != JobStatus.SUCCEEDED.value:
            raise ApplicationValidationError(
                "Review actions are only available after extraction succeeds.",
            )
        existing = self._replay_or_conflict_disposition(
            job, key, expected_actions=("saved", "noop_acknowledged")
        )
        if existing is not None:
            self._schedule_expired_artifact_cleanup(job)
            return existing

        locked_summary = dict(job.result_summary_json or {})
        locked_draft_version = self._draft_version_from_summary(locked_summary)
        if (
            locked_draft_version != initial_draft_version
            or str(locked_summary.get("review_draft_artifact_uuid") or "")
            != initial_draft_artifact_uuid
            or str(locked_summary.get("review_draft_sha256") or "") != initial_draft_sha256
            or str(locked_summary.get("result_artifact_uuid") or "") != initial_result_artifact_uuid
        ):
            raise StaleVersionError(
                "This extraction review changed after you opened it. Reload and try again.",
            )
        if (
            expected_draft_version is not None
            and int(expected_draft_version) != locked_draft_version
        ):
            raise StaleVersionError(
                "This extraction review changed after you opened it. Reload and try again.",
            )
        if expected_state_token is not None and (
            str(expected_state_token).strip()
            != compute_review_state_token(locked_summary, draft_version=locked_draft_version)
        ):
            raise StaleVersionError(
                "This extraction review changed after you opened it. Reload and try again.",
            )

        artifact = dict(raw_artifact)
        if artifact.get("extractable") is False:
            raise ApplicationValidationError(
                "This document is not extractable. Discard it instead of saving.",
                field_errors=(FieldError("extractable", "Save is not available."),),
            )
        artifact = self._inject_run_identity(job, artifact)

        from core.application.coi_summary_save import prepare_single_policy_extraction
        from core.application.extraction_review import resolve_review_edits

        _validate_payload_containers(artifact)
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
        explicit_override_naic = merged_policy.get("naic_number")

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

        # B1 + M1 + H2: Validate the EXACT merged candidate immediately before persistence.
        if require_pass:
            _display_rejected, total_unresolved_rejected, _indexed = _inspect_rejected_coverages(
                original
            )
            source_review = self._system_review_for(locked_summary, original)
            candidate_review, _fresh_validation = _evaluate_candidate_system_review(
                source_payload=original,
                source_review=source_review,
                hydrated_payload=reviewed,
                prepared_candidate=preview.prepared_candidate,
                explicit_override_naic=explicit_override_naic,
            )
            if candidate_review.disposition != "PASS" or total_unresolved_rejected > 0:
                raise ApplicationValidationError(
                    "This extraction requires review before it can be saved from the queue.",
                    field_errors=(FieldError("save_mode", "Open review before saving."),),
                )
            if require_state_token and not (expected_state_token or "").strip():
                raise ApplicationValidationError(
                    "Reload the page before fast-saving this extraction.",
                    error_code=FAST_SAVE_VERSION_REQUIRED_ERROR_CODE,
                    field_errors=(FieldError("expected_state_token", "Required for fast-save."),),
                )

        _validate_raw_naic_before_save(reviewed, explicit_override_naic=explicit_override_naic)
        _validate_required_save_fields(reviewed)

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

        try:
            result = review.save_reviewed(
                reviewed,
                original_extraction_result=original,
                has_existing_policy=preview.has_existing_policy,
                duplicate_action=action,
                commit=False,
                review_identity=review_identity,
                prepared_preview=preview,
            )
        except UnsuccessfulProjectionError as exc:
            raise ApplicationValidationError(
                exc.message or str(exc) or "The extraction could not be saved.",
            ) from exc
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
        preloaded_draft: dict | None = None,
        preloaded_draft_provided: bool = False,
        preloaded_legacy_draft: dict | None = None,
    ) -> ExtractionReviewRead:
        summary = dict(job.result_summary_json or {})
        if preloaded_draft_provided:
            draft = None if disposition_str or skip_server_draft else preloaded_draft
            legacy_draft = (
                draft
                if draft is not None
                else (
                    preloaded_legacy_draft
                    if preloaded_legacy_draft is not None
                    else preloaded_draft
                )
            )
        else:
            draft = (
                None
                if disposition_str or skip_server_draft
                else self._load_review_draft_payload(job)
            )
            if draft is not None:
                legacy_draft = draft
            elif disposition_str:
                legacy_draft = None
            else:
                try:
                    legacy_draft = self._load_review_draft_payload(job)
                except ApplicationError:
                    legacy_draft = None
        from core.application.coi_summary_save import prepare_single_policy_extraction
        from core.application.extraction_review import resolve_review_edits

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
            _validate_payload_containers(payload)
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
        explicit_override_naic = final_policy_overrides.get("naic_number")
        rejected_coverages, _total_unresolved_rejected, _indexed = _inspect_rejected_coverages(
            payload
        )
        source_review = system_review or self._system_review_for(summary, payload)
        preview = None
        try:
            hydrated = resolve_review_edits(payload, final_policy_overrides, final_collections)
            # Show the vehicle the save will use, so errors land on the right row.
            assign_sole_vehicle(hydrated.get("coverages"), hydrated.get("vehicles"))
            preview = review_svc.preview(hydrated)
            if preview.has_existing_policy:
                hydrated["additional_interests"] = preview.prepared_candidate[
                    "additional_interests"
                ]
            from core.application.policy_normalization import requires_review_correction

            system_review, validation = _evaluate_candidate_system_review(
                source_payload=payload,
                source_review=source_review,
                hydrated_payload=hydrated,
                prepared_candidate=preview.prepared_candidate,
                explicit_override_naic=explicit_override_naic,
            )
            if validation is not None:
                # Save errors use canonical row order; rebuild those paths for the editor.
                policy_field_errors = {
                    path: message
                    for path, message in (policy_field_errors or {}).items()
                    if not re.match(r"(vehicles|coverages)\[", path)
                }
                for item in validation.findings:
                    if not requires_review_correction(item):
                        continue
                    if item.field_path.startswith("extraction_audit."):
                        continue
                    path = item.field_path.removeprefix("policy.").replace(".limits.", ".")
                    match = re.fullmatch(r"(vehicles|coverages)\[(\d+)\]\.(.+)", path)
                    if match:
                        kind, index, field = match.groups()
                        rows_in_candidate = preview.prepared_candidate.get(kind) or []
                        idx = int(index)
                        if idx >= len(rows_in_candidate):
                            continue
                        source_row = rows_in_candidate[idx]
                        keys = ("vin",) if kind == "vehicles" else ("coverage_code", "vehicle_vin")
                        for row_index, row in enumerate(hydrated.get(kind) or []):
                            if all(
                                str(row.get(key) or "").strip().upper()
                                == str(source_row.get(key) or "").strip().upper()
                                for key in keys
                            ):
                                policy_field_errors.setdefault(
                                    f"{kind}.{row_index}.{field}", item.message
                                )
                    else:
                        policy_field_errors.setdefault(path, item.message)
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
            review_state_token=compute_review_state_token(summary, draft_version=draft_version),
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
            rejected_coverages=rejected_coverages,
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
        caller_in_tx = self.session.in_transaction()
        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        source = self.operations.source_artifact_for_job(job)
        result_artifact = self.operations.result_artifact_for_job(job)
        canonical_job_uuid = str(job.job_uuid)
        display_filename = str(
            (job.request_json or {}).get("display_filename")
            or (source.filename if source is not None else "document.pdf")
        )
        has_source_document = source is not None and source.status == ArtifactStatus.READY.value
        document_href = (
            f"/policies/process/jobs/{canonical_job_uuid}/document" if has_source_document else None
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
        result_storage_key = (
            str(result_artifact.storage_key)
            if result_artifact is not None and result_artifact.status == ArtifactStatus.READY.value
            else None
        )
        draft_expected, draft_storage_key, draft_available, draft_expected_sha256 = (
            (False, None, False, None)
            if disposition_str
            else self._stage_draft_descriptor(job, summary)
        )
        if not caller_in_tx:
            self.session.rollback()

        if result_storage_key is None:
            return self.get_review_for_job(job_uuid)
        loaded_payload, _load_error = self._load_result_payload_from_key(result_storage_key)
        if loaded_payload is None:
            return self.get_review_for_job(job_uuid)

        legacy_draft: dict | None = None
        if draft_expected and draft_available and draft_storage_key:
            with contextlib.suppress(ApplicationError):
                legacy_draft = self._load_review_draft_from_key(
                    draft_storage_key,
                    expected_sha256=draft_expected_sha256,
                )

        job = self._visible_extraction_job(job_uuid)
        if job is None:
            return None
        original_payload = dict(loaded_payload)
        payload = dict(loaded_payload)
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
            preloaded_draft=None,
            preloaded_draft_provided=True,
            preloaded_legacy_draft=legacy_draft,
        )

    def _load_result_payload_from_key(self, storage_key: str) -> tuple[dict | None, str | None]:
        try:
            raw = self.artifact_store.get(storage_key)
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            return (
                None,
                "The review snapshot could not be loaded. Re-upload the PDF to retry.",
            )
        if not isinstance(payload, dict):
            return (None, "The review snapshot is invalid. Re-upload the PDF.")
        return (payload, None)

    def _load_result_payload(self, job: Job) -> tuple[dict | None, str | None] | None:
        result = self.operations.result_artifact_for_job(job)
        if result is None or result.status != ArtifactStatus.READY.value:
            return None
        return self._load_result_payload_from_key(str(result.storage_key))

    def _load_review_draft_from_key(
        self,
        storage_key: str,
        *,
        expected_sha256: str | None = None,
    ) -> dict:
        """Fail closed on storage, digest, or structural validation failure."""
        try:
            raw = self.artifact_store.get(storage_key)
        except Exception as exc:
            raise ApplicationError(
                "The saved review draft could not be loaded. Reload and try again.",
                error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
            ) from exc
        if expected_sha256 is not None:
            actual_sha256 = hashlib.sha256(raw).hexdigest().lower()
            if not expected_sha256 or actual_sha256 != expected_sha256.strip().lower():
                raise ApplicationError(
                    "The saved review draft could not be verified. Reload and try again.",
                    error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
                )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ApplicationError(
                "The saved review draft could not be loaded. Reload and try again.",
                error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
            ) from exc
        return _validate_review_draft_payload(payload)

    def _load_review_draft_payload(self, job: Job) -> dict | None:
        summary = dict(job.result_summary_json or {})
        draft_expected, storage_key, available, expected_sha256 = self._stage_draft_descriptor(
            job, summary
        )
        if not draft_expected:
            return None
        if not available or not storage_key:
            raise ApplicationError(
                "The saved review draft could not be loaded. Reload and try again.",
                error_code=REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
            )
        return self._load_review_draft_from_key(storage_key, expected_sha256=expected_sha256)

    def _put_review_draft_bytes(
        self,
        job_uuid: str,
        body: bytes,
        *,
        version: int,
    ) -> tuple[str, StoredArtifact]:
        storage_key = f"extractions/{job_uuid}/review_draft_v{int(version)}.json"
        try:
            stored = self.artifact_store.put(
                storage_key,
                body,
                content_type="application/json",
            )
        except ArtifactAlreadyExistsError:
            storage_key = (
                f"extractions/{job_uuid}/review_draft_v{int(version)}_{uuid4().hex[:8]}.json"
            )
            stored = self.artifact_store.put(
                storage_key,
                body,
                content_type="application/json",
            )
        return storage_key, stored

    def _write_review_draft_artifact(
        self,
        job: Job,
        draft_payload: dict,
        *,
        version: int,
        stored_override: tuple[str, StoredArtifact] | None = None,
    ) -> None:
        now = datetime.utcnow()
        if stored_override is not None:
            storage_key, stored = stored_override
        else:
            body = json.dumps(draft_payload, ensure_ascii=True, default=str).encode("utf-8")
            storage_key, stored = self._put_review_draft_bytes(
                str(job.job_uuid),
                body,
                version=version,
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
            self._schedule_artifact_delete(
                artifact_id=None,
                storage_key=previous_key,
            )

        summary = dict(job.result_summary_json or {})
        summary["review_draft_version"] = int(version)
        summary["review_draft_updated_at"] = now.isoformat(timespec="seconds") + "Z"
        summary["review_draft_artifact_uuid"] = summary_artifact_uuid
        summary["review_draft_sha256"] = stored.checksum_sha256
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
        summary.pop("review_draft_sha256", None)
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
            # The one parse of this PDF: a child process with a deadline and
            # memory/CPU limits. Its page text feeds the extraction pipeline.
            document = read_pdf(content, max_pages=self.max_pages)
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
                document=document,
            )
            data, usage, error = self._unpack_result(result)
            if error:
                with UnitOfWork(self.engine) as uow:
                    operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                    run = (
                        uow.session.query(ExtractionRun)
                        .filter(ExtractionRun.correlation_id == correlation_id)
                        .one_or_none()
                    )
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

            # Upload result artifact OUTSIDE any open DB transaction (M5).
            stage = "upload_result"
            payload = data if isinstance(data, dict) else {}
            result_bytes = json.dumps(payload, ensure_ascii=True, default=str).encode("utf-8")
            result_storage_key = f"extractions/{job_uuid}/result.json"
            try:
                stored = self.artifact_store.put(
                    result_storage_key,
                    result_bytes,
                    content_type="application/json",
                )
            except ArtifactAlreadyExistsError:
                result_storage_key = f"extractions/{job_uuid}/result_attempt_{claim.attempt_count}_{uuid4().hex[:8]}.json"
                stored = self.artifact_store.put(
                    result_storage_key,
                    result_bytes,
                    content_type="application/json",
                )
            system_review = derive_system_review_from_payload(payload)

            # Persist the extraction result in a short, lease-fenced transaction
            # after all provider and artifact-store network I/O has returned.
            stage = "finalize"
            cancelled_after_upload = False
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session, actor=actor, now=self._now)
                if operations.is_cancellation_requested(job_uuid):
                    operations.complete_cancelled(claim)
                    uow.commit()
                    cancelled_after_upload = True
                else:
                    job_row = operations.get(job_uuid)
                    if job_row is None:
                        raise ResourceNotFoundError("Extraction job was not found.")
                    if job_row.status != JobStatus.RUNNING.value or str(
                        job_row.lease_token or ""
                    ) != str(claim.lease_token):
                        raise JobLeaseLostError("The job lease is no longer owned by this worker.")
                    run = (
                        uow.session.query(ExtractionRun)
                        .filter(ExtractionRun.correlation_id == correlation_id)
                        .one_or_none()
                    )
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
                        # M10 metadata is additive and intentionally excludes the
                        # payload, findings, messages, and model confidence.
                        "system_review_disposition": system_review.disposition,
                        "system_review_priority": system_review.priority,
                        "system_reason_codes": list(system_review.reason_codes),
                    }
                    operations.mark_succeeded(claim, result_summary=summary)
                    uow.commit()
            if cancelled_after_upload:
                with contextlib.suppress(Exception):
                    self.artifact_store.delete(result_storage_key)
                return True
            return True
        except JobLeaseLostError:
            logger.warning(
                "extraction.job_lease_lost job_uuid={job_uuid} stage={stage}",
                job_uuid=job_uuid,
                stage=stage,
            )
            if result_storage_key is not None:
                with contextlib.suppress(Exception):
                    self.artifact_store.delete(result_storage_key)
            return False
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
                    # unsafe_pdf: the sandbox stopped the reader (deadline,
                    # memory or CPU limit); the same file would stop again.
                    error_code=("unsafe_pdf" if isinstance(exc, UnsafePdfError) else "invalid_pdf"),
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
        document: SandboxedPdf | None = None,
    ):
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
            )
        return ExtractionService(session).process_pdf(
            content,
            self.api_key,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            user_document_type=user_document_type,
            correlation_id=correlation_id,
            actor_user_id=actor_user_id,
            pdf_document=document,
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
        document: SandboxedPdf | None = None,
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
                document=document,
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
