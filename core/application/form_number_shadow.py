"""Ephemeral, log-only observation of deterministic form-number candidates."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal, Mapping

from core.document_intelligence_contracts import (
    DocumentRepresentation,
    FieldResolution,
    SourceDocument,
    SourceDocumentInput,
)
from core.telemetry import log_event
from modules.extraction.document_core_processor import process_document_core
from modules.extraction.form_number_candidates import (
    CONFIGURATION_FINGERPRINT,
    FORM_NUMBER_EXTRACTOR_NAME,
    FORM_NUMBER_EXTRACTOR_VERSION,
    extract_form_number_candidates,
    normalize_form_number,
    resolve_form_number_candidates,
    validate_form_number_candidate,
)


FORM_NUMBER_SHADOW_FAILED = "form_number_shadow_failed"
_ShadowStatus = Literal["success", "failure"]
_ResolutionStatus = Literal[
    "resolved",
    "multiple_expected",
    "conflicting_candidates",
    "no_valid_candidates",
]
_FieldComparison = Literal[
    "match_exact",
    "match_normalized",
    "mismatch",
    "baseline_missing",
    "candidate_missing",
    "both_missing",
    "disabled",
]


@dataclass(frozen=True)
class FormNumberShadowOutcome:
    """Safe aggregate result of one post-baseline form-number observation."""

    status: _ShadowStatus
    duration_ms: int
    candidate_count: int | None = None
    valid_candidate_count: int | None = None
    distinct_normalized_count: int | None = None
    evidence_region_count: int | None = None
    resolution_status: str | None = None
    resolution_reason_code: str | None = None
    field_comparison: str | None = None
    extractor_name: str | None = None
    extractor_version: str | None = None
    configuration_fingerprint: str | None = None
    processor_name: str | None = None
    processor_version: str | None = None
    failure_code: str | None = None


def observe_form_number_shadow(
    file_bytes: bytes,
    baseline_data: Mapping[str, Any] | None,
    *,
    compare: bool,
    process: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
    emit: Callable[..., object] = log_event,
) -> FormNumberShadowOutcome:
    """Observe form-number candidates without changing baseline output.

    Fully contained like observe_naic_number_shadow: any internal failure yields a
    failure outcome; telemetry emission failures are swallowed; callers always keep
    the baseline tuple. Emits event form_number_shadow_observed with a fixed
    metadata allowlist. No values, no text, no evidence text.
    Baseline read path: baseline_data['endorsement']['endorsement_form_number']
    (NOT policy.*; NOT compliance.doc_endorsements).
    """

    started = time.perf_counter()
    try:
        source = SourceDocument(sha256=hashlib.sha256(file_bytes).hexdigest())
        representation = process(SourceDocumentInput(source=source, content=file_bytes))
        processor = representation.processor
        if processor is None:
            raise ValueError("document-core processor identity is required")

        candidates = extract_form_number_candidates(representation)
        validations = tuple(validate_form_number_candidate(item) for item in candidates)
        resolution = resolve_form_number_candidates(validations)
        valid_candidates = tuple(item.candidate for item in validations if item.valid)
        distinct = {
            normalize_form_number(
                item.value if isinstance(item.value, str) else str(item.value or "")
            )
            for item in valid_candidates
        }
        distinct.discard("")
        evidence_region_count = sum(len(item.evidence_refs) for item in candidates)
        field_comparison = _compare_field(baseline_data, resolution, compare=compare)
        outcome = FormNumberShadowOutcome(
            status="success",
            duration_ms=_elapsed_ms(started),
            candidate_count=len(candidates),
            valid_candidate_count=len(valid_candidates),
            distinct_normalized_count=len(distinct),
            evidence_region_count=evidence_region_count,
            resolution_status=_resolution_status(resolution),
            resolution_reason_code=resolution.reason_code,
            field_comparison=field_comparison,
            extractor_name=FORM_NUMBER_EXTRACTOR_NAME,
            extractor_version=FORM_NUMBER_EXTRACTOR_VERSION,
            configuration_fingerprint=CONFIGURATION_FINGERPRINT,
            processor_name=processor.implementation_name,
            processor_version=processor.implementation_version,
        )
    except Exception:
        outcome = FormNumberShadowOutcome(
            status="failure",
            duration_ms=_elapsed_ms(started),
            failure_code=FORM_NUMBER_SHADOW_FAILED,
        )

    _emit_outcome(outcome, emit)
    return outcome


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _resolution_status(resolution: FieldResolution) -> _ResolutionStatus:
    if resolution.reason_code == "single_normalized_value":
        return "resolved"
    if resolution.reason_code == "resolution.multiple_expected":
        return "multiple_expected"
    if resolution.reason_code in {
        "conflicting_candidates",
        "resolution.conflicting_scalar",
    }:
        return "conflicting_candidates"
    return "no_valid_candidates"


def _compare_field(
    baseline_data: Mapping[str, Any] | None,
    resolution: FieldResolution,
    *,
    compare: bool,
) -> _FieldComparison:
    if not compare:
        return "disabled"

    baseline_raw = _baseline_form_number(baseline_data)
    baseline_present = baseline_raw is not None and str(baseline_raw).strip() != ""
    selected = resolution.selected
    candidate_raw = None if selected is None else selected.value
    candidate_present = candidate_raw is not None and str(candidate_raw).strip() != ""

    if not baseline_present and not candidate_present:
        return "both_missing"
    if not baseline_present:
        return "baseline_missing"
    if not candidate_present:
        return "candidate_missing"

    baseline_text = str(baseline_raw)
    candidate_text = str(candidate_raw)
    if baseline_text == candidate_text:
        return "match_exact"
    baseline_norm = normalize_form_number(baseline_text)
    candidate_norm = normalize_form_number(candidate_text)
    if baseline_norm and candidate_norm and baseline_norm == candidate_norm:
        return "match_normalized"
    return "mismatch"


def _baseline_form_number(baseline_data: Mapping[str, Any] | None) -> Any:
    if not isinstance(baseline_data, Mapping):
        return None
    endorsement = baseline_data.get("endorsement")
    if not isinstance(endorsement, Mapping):
        return None
    return endorsement.get("endorsement_form_number")


def _emit_outcome(
    outcome: FormNumberShadowOutcome,
    emit: Callable[..., object],
) -> None:
    """Emit a fixed allowlist only; telemetry availability cannot affect callers."""

    if outcome.status == "success":
        metadata = {
            "mode": "shadow",
            "stage": "shadow",
            "extractor_name": outcome.extractor_name,
            "extractor_version": outcome.extractor_version,
            "configuration_fingerprint": outcome.configuration_fingerprint,
            "processor_name": outcome.processor_name,
            "processor_version": outcome.processor_version,
            "candidate_count": outcome.candidate_count,
            "valid_candidate_count": outcome.valid_candidate_count,
            "distinct_normalized_count": outcome.distinct_normalized_count,
            "evidence_region_count": outcome.evidence_region_count,
            "resolution_status": outcome.resolution_status,
            "resolution_reason_code": outcome.resolution_reason_code,
            "field_comparison": outcome.field_comparison,
            "provider_call_count": 0,
            "retry_count": 0,
            "token_count": 0,
            "estimated_cost_usd": 0.0,
        }
    else:
        metadata = {
            "mode": "shadow",
            "stage": "shadow",
            "failure_code": FORM_NUMBER_SHADOW_FAILED,
            "provider_call_count": 0,
            "retry_count": 0,
            "token_count": 0,
            "estimated_cost_usd": 0.0,
        }
    try:
        emit(
            "form_number_shadow_observed",
            status=outcome.status,
            duration_ms=outcome.duration_ms,
            metadata=metadata,
        )
    except Exception:
        pass
