"""Save-time Path B persistence of provider-neutral document-core geometry.

Persists ``pipeline_component_runs``, ``document_pages``, and geometry-only
``document_regions`` for a saved document. Native/region text is never stored.
Callers must contain failures so canonical save outcomes stay unchanged.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from core.application.candidate_persistence import COMPONENT_TYPE_FIELD_EXTRACTOR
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


COMPONENT_TYPE_DOCUMENT_PROCESSOR = "document_processor"


@dataclass(frozen=True)
class DocumentCorePersistenceOutcome:
    """Aggregate result of one document-core persistence attempt."""

    status: str  # "persisted" | "skipped" | "failed"
    reason_code: str | None
    page_count: int = 0
    region_count: int = 0
    duration_ms: int | None = None


def persist_document_core(
    session: Session,
    *,
    document: Document,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> DocumentCorePersistenceOutcome:
    """Idempotently rewrite this document's document-core rows in the caller's UoW.

    Uses a SAVEPOINT so a persistence failure can roll back only these rows and
    leave the caller's outer unit of work (canonical save) intact.
    """
    started = time.perf_counter()
    run = session.get(ExtractionRun, int(extraction_run_id))
    if run is None or run.document_id is None or int(run.document_id) != int(document.id):
        return DocumentCorePersistenceOutcome(
            status="skipped",
            reason_code="run_not_linked",
            duration_ms=_elapsed_ms(started),
        )
    if int(run.tenant_id) != int(document.tenant_id):
        return DocumentCorePersistenceOutcome(
            status="failed",
            reason_code="tenant_mismatch",
            duration_ms=_elapsed_ms(started),
        )
    if representation.processor is None:
        return DocumentCorePersistenceOutcome(
            status="failed",
            reason_code="parse_failed",
            duration_ms=_elapsed_ms(started),
        )

    tenant_id = int(document.tenant_id)
    document_id = int(document.id)
    try:
        with session.begin_nested():
            page_count, region_count = _rewrite_document_core_rows(
                session,
                tenant_id=tenant_id,
                document_id=document_id,
                extraction_run_id=int(extraction_run_id),
                representation=representation,
            )
    except Exception:
        return DocumentCorePersistenceOutcome(
            status="failed",
            reason_code="persist_failed",
            duration_ms=_elapsed_ms(started),
        )

    return DocumentCorePersistenceOutcome(
        status="persisted",
        reason_code=None,
        page_count=page_count,
        region_count=region_count,
        duration_ms=_elapsed_ms(started),
    )


def _rewrite_document_core_rows(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
    extraction_run_id: int,
    representation: DocumentRepresentation,
) -> tuple[int, int]:
    _delete_document_core_rows(session, tenant_id=tenant_id, document_id=document_id)
    session.flush()

    processor = representation.processor
    assert processor is not None
    now = datetime.utcnow()
    write_started = time.perf_counter()
    component_run = PipelineComponentRun(
        tenant_id=tenant_id,
        document_id=document_id,
        extraction_run_id=int(extraction_run_id),
        component_type=COMPONENT_TYPE_DOCUMENT_PROCESSOR,
        implementation_name=processor.implementation_name,
        implementation_version=processor.implementation_version,
        provider_code=None,
        model_name=None,
        config_fingerprint=processor.configuration_fingerprint,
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

    region_count = 0
    for page in representation.pages:
        quality_status = "text_poor" if page.text_quality.text_poor else "ok"
        page_row = DocumentPage(
            tenant_id=tenant_id,
            document_id=document_id,
            component_run_id=int(component_run.id),
            page_number=int(page.number),
            width=page.width,
            height=page.height,
            rotation_degrees=None,
            quality_status=quality_status,
            classification=None,
            artifact_reference=None,
        )
        session.add(page_row)
        session.flush()

        for region in page.regions:
            left, top, right, bottom = region.bounds
            session.add(
                DocumentRegion(
                    tenant_id=tenant_id,
                    document_id=document_id,
                    page_id=int(page_row.id),
                    component_run_id=int(component_run.id),
                    parent_region_id=None,
                    region_type=str(region.kind),
                    reading_order=int(region.reading_order),
                    bbox_left=float(left),
                    bbox_top=float(top),
                    bbox_right=float(right),
                    bbox_bottom=float(bottom),
                    confidence=None,
                )
            )
            region_count += 1

    session.flush()
    return len(representation.pages), region_count


def _delete_document_core_rows(
    session: Session,
    *,
    tenant_id: int,
    document_id: int,
) -> None:
    """Delete geometry and dependent candidate rows for one document in FK-safe order."""
    candidate_ids = [
        row_id
        for (row_id,) in session.query(ExtractionCandidate.id)
        .filter(
            ExtractionCandidate.tenant_id == tenant_id,
            ExtractionCandidate.document_id == document_id,
        )
        .all()
    ]
    if candidate_ids:
        (
            session.query(ExtractionCandidateEvidence)
            .filter(
                ExtractionCandidateEvidence.tenant_id == tenant_id,
                ExtractionCandidateEvidence.document_id == document_id,
                ExtractionCandidateEvidence.candidate_id.in_(candidate_ids),
            )
            .delete(synchronize_session=False)
        )
        (
            session.query(ExtractionCandidate)
            .filter(ExtractionCandidate.id.in_(candidate_ids))
            .delete(synchronize_session=False)
        )

    (
        session.query(PipelineComponentRun)
        .filter(
            PipelineComponentRun.tenant_id == tenant_id,
            PipelineComponentRun.document_id == document_id,
            PipelineComponentRun.component_type == COMPONENT_TYPE_FIELD_EXTRACTOR,
        )
        .delete(synchronize_session=False)
    )

    region_ids = [
        row_id
        for (row_id,) in session.query(DocumentRegion.id)
        .filter(
            DocumentRegion.tenant_id == tenant_id,
            DocumentRegion.document_id == document_id,
        )
        .all()
    ]
    if region_ids:
        # Clear self-FK first so RESTRICT does not block the delete.
        (
            session.query(DocumentRegion)
            .filter(DocumentRegion.id.in_(region_ids))
            .update({DocumentRegion.parent_region_id: None}, synchronize_session=False)
        )
        (
            session.query(DocumentRegion)
            .filter(DocumentRegion.id.in_(region_ids))
            .delete(synchronize_session=False)
        )

    (
        session.query(DocumentPage)
        .filter(
            DocumentPage.tenant_id == tenant_id,
            DocumentPage.document_id == document_id,
        )
        .delete(synchronize_session=False)
    )

    (
        session.query(PipelineComponentRun)
        .filter(
            PipelineComponentRun.tenant_id == tenant_id,
            PipelineComponentRun.document_id == document_id,
            PipelineComponentRun.component_type == COMPONENT_TYPE_DOCUMENT_PROCESSOR,
        )
        .delete(synchronize_session=False)
    )


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))
