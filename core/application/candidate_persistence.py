"""Save-time persistence of field candidates and region-linked evidence.

Writes one ``field_extractor`` component run per field extractor, all competing
candidates (valid and invalid) with validation columns, and evidence rows linked
to persisted word regions. Callers must contain failures so canonical save
outcomes stay unchanged.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from core.database import (
    Document,
    DocumentPage,
    DocumentRegion,
    ExtractionCandidate,
    ExtractionCandidateEvidence,
    ExtractionRun,
    PipelineComponentRun,
)
from core.document_intelligence_contracts import (
    CandidateValidation,
    DocumentRepresentation,
    FieldCandidate,
)
from modules.extraction.effective_date_candidates import (
    CONFIGURATION_FINGERPRINT as EFFECTIVE_DATE_CONFIGURATION_FINGERPRINT,
    EFFECTIVE_DATE_EXTRACTOR_NAME,
    EFFECTIVE_DATE_EXTRACTOR_VERSION,
    EFFECTIVE_DATE_FIELD,
    extract_effective_date_candidates,
    normalize_effective_date,
    validate_effective_date_candidate,
)
from modules.extraction.expiration_date_candidates import (
    CONFIGURATION_FINGERPRINT as EXPIRATION_DATE_CONFIGURATION_FINGERPRINT,
    EXPIRATION_DATE_EXTRACTOR_NAME,
    EXPIRATION_DATE_EXTRACTOR_VERSION,
    EXPIRATION_DATE_FIELD,
    extract_expiration_date_candidates,
    normalize_expiration_date,
    validate_expiration_date_candidate,
)
from modules.extraction.carrier_name_candidates import (
    CONFIGURATION_FINGERPRINT as CARRIER_NAME_CONFIGURATION_FINGERPRINT,
    CARRIER_NAME_EXTRACTOR_NAME,
    CARRIER_NAME_EXTRACTOR_VERSION,
    CARRIER_NAME_FIELD,
    extract_carrier_name_candidates,
    normalize_carrier_name,
    validate_carrier_name_candidate,
)
from modules.extraction.insured_name_candidates import (
    CONFIGURATION_FINGERPRINT as INSURED_NAME_CONFIGURATION_FINGERPRINT,
    INSURED_NAME_EXTRACTOR_NAME,
    INSURED_NAME_EXTRACTOR_VERSION,
    INSURED_NAME_FIELD,
    extract_insured_name_candidates,
    normalize_insured_name,
    validate_insured_name_candidate,
)
from modules.extraction.policy_number_candidates import (
    CONFIGURATION_FINGERPRINT,
    POLICY_NUMBER_EXTRACTOR_NAME,
    POLICY_NUMBER_EXTRACTOR_VERSION,
    POLICY_NUMBER_FIELD,
    extract_policy_number_candidates,
    normalize_policy_number,
    validate_policy_number_candidate,
)
from modules.extraction.underwriter_name_candidates import (
    CONFIGURATION_FINGERPRINT as UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT,
    UNDERWRITER_NAME_EXTRACTOR_NAME,
    UNDERWRITER_NAME_EXTRACTOR_VERSION,
    UNDERWRITER_NAME_FIELD,
    extract_underwriter_name_candidates,
    normalize_underwriter_name,
    validate_underwriter_name_candidate,
)
from modules.extraction.naic_number_candidates import (
    CONFIGURATION_FINGERPRINT as NAIC_NUMBER_CONFIGURATION_FINGERPRINT,
    NAIC_NUMBER_EXTRACTOR_NAME,
    NAIC_NUMBER_EXTRACTOR_VERSION,
    NAIC_NUMBER_FIELD,
    extract_naic_number_candidates,
    normalize_naic_number,
    validate_naic_number_candidate,
)
from modules.extraction.form_number_candidates import (
    CONFIGURATION_FINGERPRINT as FORM_NUMBER_CONFIGURATION_FINGERPRINT,
    FORM_NUMBER_EXTRACTOR_NAME,
    FORM_NUMBER_EXTRACTOR_VERSION,
    FORM_NUMBER_FIELD,
    extract_form_number_candidates,
    normalize_form_number,
    validate_form_number_candidate,
)
from modules.extraction.vin_candidates import (
    CONFIGURATION_FINGERPRINT as VIN_CONFIGURATION_FINGERPRINT,
    VIN_EXTRACTOR_NAME,
    VIN_EXTRACTOR_VERSION,
    VIN_FIELD,
    extract_vin_candidates,
    normalize_vin_candidate,
    validate_vin_candidate,
)


COMPONENT_TYPE_FIELD_EXTRACTOR = "field_extractor"

_EVIDENCE_REF_RE = re.compile(r"^page=(?P<page>\d+);word=(?P<word>\d+)$")


@dataclass(frozen=True)
class FieldExtractorSpec:
    """Callable + identity bundle for one field's save-time persistence."""

    field_name: str
    extractor_name: str
    extractor_version: str
    configuration_fingerprint: str
    extract: Callable[[DocumentRepresentation], tuple[FieldCandidate, ...]]
    validate: Callable[[FieldCandidate], CandidateValidation]
    normalize: Callable[[str], str]


def _policy_number_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so existing monkeypatches of the module attribute work.
    return extract_policy_number_candidates(representation)


def _policy_number_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_policy_number_candidate(candidate)


def _policy_number_normalize(value: str) -> str:
    return normalize_policy_number(value)


def _effective_date_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    return extract_effective_date_candidates(representation)


def _effective_date_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_effective_date_candidate(candidate)


def _effective_date_normalize(value: str) -> str:
    return normalize_effective_date(value)


def _expiration_date_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so monkeypatches of the module attribute work.
    return extract_expiration_date_candidates(representation)


def _expiration_date_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_expiration_date_candidate(candidate)


def _expiration_date_normalize(value: str) -> str:
    return normalize_expiration_date(value)


def _insured_name_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so monkeypatches of the module attribute work.
    return extract_insured_name_candidates(representation)


def _insured_name_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_insured_name_candidate(candidate)


def _insured_name_normalize(value: str) -> str:
    return normalize_insured_name(value)


def _carrier_name_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so monkeypatches of the module attribute work.
    return extract_carrier_name_candidates(representation)


def _carrier_name_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_carrier_name_candidate(candidate)


def _carrier_name_normalize(value: str) -> str:
    return normalize_carrier_name(value)


def _underwriter_name_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so monkeypatches of the module attribute work.
    return extract_underwriter_name_candidates(representation)


def _underwriter_name_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_underwriter_name_candidate(candidate)


def _underwriter_name_normalize(value: str) -> str:
    return normalize_underwriter_name(value)


def _naic_number_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so monkeypatches of the module attribute work.
    return extract_naic_number_candidates(representation)


def _naic_number_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_naic_number_candidate(candidate)


def _naic_number_normalize(value: str) -> str:
    return normalize_naic_number(value)


def _form_number_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so monkeypatches of the module attribute work.
    return extract_form_number_candidates(representation)


def _form_number_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_form_number_candidate(candidate)


def _form_number_normalize(value: str) -> str:
    return normalize_form_number(value)


def _vin_extract(
    representation: DocumentRepresentation,
) -> tuple[FieldCandidate, ...]:
    # Call-time global lookup so monkeypatches of the module attribute work.
    return extract_vin_candidates(representation)


def _vin_validate(candidate: FieldCandidate) -> CandidateValidation:
    return validate_vin_candidate(candidate)


def _vin_normalize(value: str) -> str:
    return normalize_vin_candidate(value)


POLICY_NUMBER_SPEC = FieldExtractorSpec(
    field_name=POLICY_NUMBER_FIELD,
    extractor_name=POLICY_NUMBER_EXTRACTOR_NAME,
    extractor_version=POLICY_NUMBER_EXTRACTOR_VERSION,
    configuration_fingerprint=CONFIGURATION_FINGERPRINT,
    extract=_policy_number_extract,
    validate=_policy_number_validate,
    normalize=_policy_number_normalize,
)

EFFECTIVE_DATE_SPEC = FieldExtractorSpec(
    field_name=EFFECTIVE_DATE_FIELD,
    extractor_name=EFFECTIVE_DATE_EXTRACTOR_NAME,
    extractor_version=EFFECTIVE_DATE_EXTRACTOR_VERSION,
    configuration_fingerprint=EFFECTIVE_DATE_CONFIGURATION_FINGERPRINT,
    extract=_effective_date_extract,
    validate=_effective_date_validate,
    normalize=_effective_date_normalize,
)

EXPIRATION_DATE_SPEC = FieldExtractorSpec(
    field_name=EXPIRATION_DATE_FIELD,
    extractor_name=EXPIRATION_DATE_EXTRACTOR_NAME,
    extractor_version=EXPIRATION_DATE_EXTRACTOR_VERSION,
    configuration_fingerprint=EXPIRATION_DATE_CONFIGURATION_FINGERPRINT,
    extract=_expiration_date_extract,
    validate=_expiration_date_validate,
    normalize=_expiration_date_normalize,
)

INSURED_NAME_SPEC = FieldExtractorSpec(
    field_name=INSURED_NAME_FIELD,
    extractor_name=INSURED_NAME_EXTRACTOR_NAME,
    extractor_version=INSURED_NAME_EXTRACTOR_VERSION,
    configuration_fingerprint=INSURED_NAME_CONFIGURATION_FINGERPRINT,
    extract=_insured_name_extract,
    validate=_insured_name_validate,
    normalize=_insured_name_normalize,
)

CARRIER_NAME_SPEC = FieldExtractorSpec(
    field_name=CARRIER_NAME_FIELD,
    extractor_name=CARRIER_NAME_EXTRACTOR_NAME,
    extractor_version=CARRIER_NAME_EXTRACTOR_VERSION,
    configuration_fingerprint=CARRIER_NAME_CONFIGURATION_FINGERPRINT,
    extract=_carrier_name_extract,
    validate=_carrier_name_validate,
    normalize=_carrier_name_normalize,
)

UNDERWRITER_NAME_SPEC = FieldExtractorSpec(
    field_name=UNDERWRITER_NAME_FIELD,
    extractor_name=UNDERWRITER_NAME_EXTRACTOR_NAME,
    extractor_version=UNDERWRITER_NAME_EXTRACTOR_VERSION,
    configuration_fingerprint=UNDERWRITER_NAME_CONFIGURATION_FINGERPRINT,
    extract=_underwriter_name_extract,
    validate=_underwriter_name_validate,
    normalize=_underwriter_name_normalize,
)

NAIC_NUMBER_SPEC = FieldExtractorSpec(
    field_name=NAIC_NUMBER_FIELD,
    extractor_name=NAIC_NUMBER_EXTRACTOR_NAME,
    extractor_version=NAIC_NUMBER_EXTRACTOR_VERSION,
    configuration_fingerprint=NAIC_NUMBER_CONFIGURATION_FINGERPRINT,
    extract=_naic_number_extract,
    validate=_naic_number_validate,
    normalize=_naic_number_normalize,
)

FORM_NUMBER_SPEC = FieldExtractorSpec(
    field_name=FORM_NUMBER_FIELD,
    extractor_name=FORM_NUMBER_EXTRACTOR_NAME,
    extractor_version=FORM_NUMBER_EXTRACTOR_VERSION,
    configuration_fingerprint=FORM_NUMBER_CONFIGURATION_FINGERPRINT,
    extract=_form_number_extract,
    validate=_form_number_validate,
    normalize=_form_number_normalize,
)

VIN_SPEC = FieldExtractorSpec(
    field_name=VIN_FIELD,
    extractor_name=VIN_EXTRACTOR_NAME,
    extractor_version=VIN_EXTRACTOR_VERSION,
    configuration_fingerprint=VIN_CONFIGURATION_FINGERPRINT,
    extract=_vin_extract,
    validate=_vin_validate,
    normalize=_vin_normalize,
)

CANDIDATE_PERSISTENCE_SPECS: tuple[FieldExtractorSpec, ...] = (
    POLICY_NUMBER_SPEC,
    EFFECTIVE_DATE_SPEC,
    EXPIRATION_DATE_SPEC,
    INSURED_NAME_SPEC,
    CARRIER_NAME_SPEC,
    UNDERWRITER_NAME_SPEC,
    NAIC_NUMBER_SPEC,
    FORM_NUMBER_SPEC,
    VIN_SPEC,
)


@dataclass(frozen=True)
class CandidatePersistenceOutcome:
    """Aggregate result of one candidate+evidence persistence attempt."""

    status: str  # "persisted" | "skipped" | "failed"
    reason_code: str | None
    component_run_id: int | None = None
    candidate_count: int = 0
    valid_candidate_count: int = 0
    evidence_link_count: int = 0
    unresolved_evidence_count: int = 0
    duration_ms: int | None = None
    field_name: str | None = None
    extractor_name: str | None = None
    extractor_version: str | None = None
    configuration_fingerprint: str | None = None


def persist_field_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
    spec: FieldExtractorSpec,
) -> CandidatePersistenceOutcome:
    """Insert extractor run, candidates, and evidence inside a SAVEPOINT.

    Unresolved evidence refs are skipped (never invent ``region_id``). A candidate
    with zero resolvable refs is still persisted. No ``extracted_fields`` writes.
    Evidence links resolve against word regions from the latest
    ``document_processor`` component run for the document. Prior candidate rows
    are retained (append-only document-core history).
    """
    identity = _identity_from_spec(spec)
    started = time.perf_counter()
    run = session.get(ExtractionRun, int(extraction_run_id))
    if run is None or run.document_id is None or int(run.document_id) != int(document.id):
        return CandidatePersistenceOutcome(
            status="skipped",
            reason_code="run_not_linked",
            duration_ms=_elapsed_ms(started),
            **identity,
        )
    if int(run.tenant_id) != int(document.tenant_id):
        return CandidatePersistenceOutcome(
            status="failed",
            reason_code="tenant_mismatch",
            duration_ms=_elapsed_ms(started),
            **identity,
        )

    tenant_id = int(document.tenant_id)
    document_id = int(document.id)
    component_started = time.perf_counter()
    component_started_at = datetime.utcnow()
    try:
        candidates = spec.extract(representation)
    except Exception:
        return CandidatePersistenceOutcome(
            status="failed",
            reason_code="extractor_failed",
            duration_ms=_elapsed_ms(started),
            **identity,
        )

    try:
        with session.begin_nested():
            counts = _write_candidates_and_evidence(
                session,
                tenant_id=tenant_id,
                document_id=document_id,
                extraction_run_id=int(extraction_run_id),
                candidates=candidates,
                spec=spec,
                component_started=component_started,
                component_started_at=component_started_at,
            )
    except Exception:
        return CandidatePersistenceOutcome(
            status="failed",
            reason_code="persist_failed",
            duration_ms=_elapsed_ms(started),
            **identity,
        )

    return CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        component_run_id=int(counts["component_run_id"]),
        candidate_count=counts["candidate_count"],
        valid_candidate_count=counts["valid_candidate_count"],
        evidence_link_count=counts["evidence_link_count"],
        unresolved_evidence_count=counts["unresolved_evidence_count"],
        duration_ms=_elapsed_ms(started),
        **identity,
    )


def persist_policy_number_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``policy.policy_number`` candidates (M06c semantics)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=POLICY_NUMBER_SPEC,
    )


def persist_effective_date_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``policy.effective_date`` candidates (M07b)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=EFFECTIVE_DATE_SPEC,
    )


def persist_expiration_date_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``policy.expiration_date`` candidates (M07d)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=EXPIRATION_DATE_SPEC,
    )


def persist_insured_name_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``policy.insured_name`` candidates (M07f)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=INSURED_NAME_SPEC,
    )


def persist_carrier_name_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``policy.carrier_name`` candidates (M07h)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=CARRIER_NAME_SPEC,
    )


def persist_underwriter_name_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``policy.underwriter_name`` candidates (M07j)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=UNDERWRITER_NAME_SPEC,
    )


def persist_naic_number_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``policy.naic_number`` candidates (M07l)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=NAIC_NUMBER_SPEC,
    )


def persist_form_number_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``endorsement.endorsement_form_number`` candidates (M07n)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=FORM_NUMBER_SPEC,
    )


def persist_vin_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Thin wrapper: persist ``vehicles[].vin`` candidates (M07p)."""
    return persist_field_candidates(
        session,
        document=document,
        extraction_run_id=extraction_run_id,
        representation=representation,
        spec=VIN_SPEC,
    )


def _identity_from_spec(spec: FieldExtractorSpec) -> dict[str, str]:
    return {
        "field_name": spec.field_name,
        "extractor_name": spec.extractor_name,
        "extractor_version": spec.extractor_version,
        "configuration_fingerprint": spec.configuration_fingerprint,
    }


def _write_candidates_and_evidence(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    extraction_run_id: int,
    candidates: tuple,
    spec: FieldExtractorSpec,
    component_started: float,
    component_started_at: datetime,
) -> dict[str, int]:
    component_run = PipelineComponentRun(
        tenant_id=tenant_id,
        document_id=document_id,
        extraction_run_id=int(extraction_run_id),
        component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
        implementation_name=spec.extractor_name,
        implementation_version=spec.extractor_version,
        provider_code=None,
        model_name=None,
        config_fingerprint=spec.configuration_fingerprint,
        status="succeeded",
        error_class=None,
        attempt_number=1,
        started_at=component_started_at,
        completed_at=None,
        duration_ms=None,
        input_tokens=None,
        output_tokens=None,
        total_tokens=None,
        cost=None,
    )
    session.add(component_run)
    session.flush()

    region_index = _build_word_region_index(
        session, tenant_id=tenant_id, document_id=document_id
    )

    candidate_count = 0
    valid_candidate_count = 0
    evidence_link_count = 0
    unresolved_evidence_count = 0

    for candidate in candidates:
        validation = spec.validate(candidate)
        raw = (
            candidate.value
            if isinstance(candidate.value, str)
            else str(candidate.value or "")
        )
        normalized = spec.normalize(raw)
        validation_status = "valid" if validation.valid else "invalid"
        if validation.valid:
            valid_candidate_count += 1

        row = ExtractionCandidate(
            tenant_id=tenant_id,
            document_id=document_id,
            component_run_id=int(component_run.id),
            field_name=spec.field_name,
            raw_value=raw,
            normalized_value=normalized,
            producer_confidence=None,
            validation_status=validation_status,
            validation_reason_code=validation.reason_code,
            entity_type=candidate.entity_type,
            entity_key=candidate.entity_key,
            ordinal=candidate.ordinal,
        )
        session.add(row)
        session.flush()
        candidate_count += 1

        seen_region_ids: set[int] = set()
        for ref in candidate.evidence_refs:
            parsed = _parse_evidence_ref(ref)
            if parsed is None:
                unresolved_evidence_count += 1
                continue
            page_number, reading_order = parsed
            region_id = region_index.get((page_number, reading_order))
            if region_id is None:
                unresolved_evidence_count += 1
                continue
            if region_id in seen_region_ids:
                continue
            seen_region_ids.add(region_id)
            session.add(
                ExtractionCandidateEvidence(
                    tenant_id=tenant_id,
                    document_id=document_id,
                    candidate_id=int(row.id),
                    region_id=int(region_id),
                    page_number=int(page_number),
                )
            )
            evidence_link_count += 1

    session.flush()
    duration_ms = _elapsed_ms(component_started)
    component_run.duration_ms = duration_ms
    component_run.completed_at = datetime.utcnow()
    session.flush()
    return {
        "component_run_id": int(component_run.id),
        "candidate_count": candidate_count,
        "valid_candidate_count": valid_candidate_count,
        "evidence_link_count": evidence_link_count,
        "unresolved_evidence_count": unresolved_evidence_count,
    }


def _latest_document_processor_run_id(
    session: Session, *, tenant_id: int, document_id: int
) -> int | None:
    """Return the latest document_processor component run id, or None."""
    row_id = (
        session.query(PipelineComponentRun.id)
        .filter(
            PipelineComponentRun.tenant_id == tenant_id,
            PipelineComponentRun.document_id == document_id,
            PipelineComponentRun.component_type == "document_processor",
        )
        .order_by(PipelineComponentRun.id.desc())
        .limit(1)
        .scalar()
    )
    return int(row_id) if row_id is not None else None


def _build_word_region_index(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
) -> dict[tuple[int, int], int]:
    """Index word regions for the latest document_processor run only.

    Returns an empty index when no processor run exists for the document.
    """
    component_run_id = _latest_document_processor_run_id(
        session, tenant_id=tenant_id, document_id=document_id
    )
    if component_run_id is None:
        return {}

    rows = (
        session.query(DocumentRegion.id, DocumentPage.page_number, DocumentRegion.reading_order)
        .join(DocumentPage, DocumentPage.id == DocumentRegion.page_id)
        .filter(
            DocumentRegion.tenant_id == tenant_id,
            DocumentRegion.document_id == document_id,
            DocumentRegion.region_type == "word",
            DocumentRegion.component_run_id == component_run_id,
            DocumentPage.tenant_id == tenant_id,
            DocumentPage.document_id == document_id,
            DocumentPage.component_run_id == component_run_id,
        )
        .all()
    )
    index: dict[tuple[int, int], int] = {}
    for region_id, page_number, reading_order in rows:
        index[(int(page_number), int(reading_order))] = int(region_id)
    return index


def _parse_evidence_ref(ref: str) -> tuple[int, int] | None:
    match = _EVIDENCE_REF_RE.fullmatch(str(ref or "").strip())
    if match is None:
        return None
    return int(match.group("page")), int(match.group("word"))


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))
