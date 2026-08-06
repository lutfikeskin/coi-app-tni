"""Save-time persistence of policy-number candidates and region-linked evidence.

Writes one ``field_extractor`` component run, all competing candidates (valid and
invalid) with validation columns, and evidence rows linked to persisted word
regions. Callers must contain failures so canonical save outcomes stay unchanged.
"""

from __future__ import annotations

import re
import time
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
from core.document_intelligence_contracts import DocumentRepresentation
from modules.extraction.policy_number_candidates import (
    CONFIGURATION_FINGERPRINT,
    POLICY_NUMBER_EXTRACTOR_NAME,
    POLICY_NUMBER_EXTRACTOR_VERSION,
    POLICY_NUMBER_FIELD,
    extract_policy_number_candidates,
    normalize_policy_number,
    validate_policy_number_candidate,
)


COMPONENT_TYPE_FIELD_EXTRACTOR = "field_extractor"

_EVIDENCE_REF_RE = re.compile(r"^page=(?P<page>\d+);word=(?P<word>\d+)$")


@dataclass(frozen=True)
class CandidatePersistenceOutcome:
    """Aggregate result of one candidate+evidence persistence attempt."""

    status: str  # "persisted" | "skipped" | "failed"
    reason_code: str | None
    candidate_count: int = 0
    valid_candidate_count: int = 0
    evidence_link_count: int = 0
    unresolved_evidence_count: int = 0
    duration_ms: int | None = None


def persist_policy_number_candidates(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> CandidatePersistenceOutcome:
    """Insert extractor run, candidates, and evidence inside a SAVEPOINT.

    Unresolved evidence refs are skipped (never invent ``region_id``). A candidate
    with zero resolvable refs is still persisted. No ``extracted_fields`` writes.
    Prior candidate rows are cleared by the shared document-core delete earlier
    in the same save.
    """
    started = time.perf_counter()
    run = session.get(ExtractionRun, int(extraction_run_id))
    if run is None or run.document_id is None or int(run.document_id) != int(document.id):
        return CandidatePersistenceOutcome(
            status="skipped",
            reason_code="run_not_linked",
            duration_ms=_elapsed_ms(started),
        )
    if int(run.tenant_id) != int(document.tenant_id):
        return CandidatePersistenceOutcome(
            status="failed",
            reason_code="tenant_mismatch",
            duration_ms=_elapsed_ms(started),
        )

    tenant_id = int(document.tenant_id)
    document_id = int(document.id)
    try:
        candidates = extract_policy_number_candidates(representation)
    except Exception:
        return CandidatePersistenceOutcome(
            status="failed",
            reason_code="extractor_failed",
            duration_ms=_elapsed_ms(started),
        )

    try:
        with session.begin_nested():
            counts = _write_candidates_and_evidence(
                session,
                tenant_id=tenant_id,
                document_id=document_id,
                extraction_run_id=int(extraction_run_id),
                candidates=candidates,
            )
    except Exception:
        return CandidatePersistenceOutcome(
            status="failed",
            reason_code="persist_failed",
            duration_ms=_elapsed_ms(started),
        )

    return CandidatePersistenceOutcome(
        status="persisted",
        reason_code=None,
        candidate_count=counts["candidate_count"],
        valid_candidate_count=counts["valid_candidate_count"],
        evidence_link_count=counts["evidence_link_count"],
        unresolved_evidence_count=counts["unresolved_evidence_count"],
        duration_ms=_elapsed_ms(started),
    )


def _write_candidates_and_evidence(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    extraction_run_id: int,
    candidates: tuple,
) -> dict[str, int]:
    now = datetime.utcnow()
    write_started = time.perf_counter()
    component_run = PipelineComponentRun(
        tenant_id=tenant_id,
        document_id=document_id,
        extraction_run_id=int(extraction_run_id),
        component_type=COMPONENT_TYPE_FIELD_EXTRACTOR,
        implementation_name=POLICY_NUMBER_EXTRACTOR_NAME,
        implementation_version=POLICY_NUMBER_EXTRACTOR_VERSION,
        provider_code=None,
        model_name=None,
        config_fingerprint=CONFIGURATION_FINGERPRINT,
        status="succeeded",
        error_class=None,
        attempt_number=1,
        started_at=now,
        completed_at=now,
        duration_ms=max(0, int((time.perf_counter() - write_started) * 1000)),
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
        validation = validate_policy_number_candidate(candidate)
        raw = (
            candidate.value
            if isinstance(candidate.value, str)
            else str(candidate.value or "")
        )
        normalized = normalize_policy_number(raw)
        validation_status = "valid" if validation.valid else "invalid"
        if validation.valid:
            valid_candidate_count += 1

        row = ExtractionCandidate(
            tenant_id=tenant_id,
            document_id=document_id,
            component_run_id=int(component_run.id),
            field_name=POLICY_NUMBER_FIELD,
            raw_value=raw,
            normalized_value=normalized,
            producer_confidence=None,
            validation_status=validation_status,
            validation_reason_code=validation.reason_code,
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
    return {
        "candidate_count": candidate_count,
        "valid_candidate_count": valid_candidate_count,
        "evidence_link_count": evidence_link_count,
        "unresolved_evidence_count": unresolved_evidence_count,
    }


def _build_word_region_index(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
) -> dict[tuple[int, int], int]:
    rows = (
        session.query(DocumentRegion.id, DocumentPage.page_number, DocumentRegion.reading_order)
        .join(DocumentPage, DocumentPage.id == DocumentRegion.page_id)
        .filter(
            DocumentRegion.tenant_id == tenant_id,
            DocumentRegion.document_id == document_id,
            DocumentRegion.region_type == "word",
            DocumentPage.tenant_id == tenant_id,
            DocumentPage.document_id == document_id,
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
