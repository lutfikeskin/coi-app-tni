"""Display models for Process Policies extraction-run history and jobs."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode
from uuid import uuid4

from core.application.dto.common import PageResult
from core.application.dto.extraction_review import ExtractionReviewRead
from core.application.dto.extraction_runs import ExtractionRunDetail, ExtractionRunSummary
from core.application.dto.operations import ExtractionJobDetail, JobStatus
from core.application.policy_collection_edits import (
    coverage_code_options,
    interest_type_options,
)


@dataclass(frozen=True)
class ProcessPoliciesRunRow:
    id: int
    status: str
    correlation_id: str
    document_sha256_short: str
    started_at: str
    completed_at: str
    duration_label: str
    document_type: str
    policy_type: str
    model: str
    policy_id_label: str
    detail_href: str


@dataclass(frozen=True)
class ProcessPoliciesPageLinks:
    previous: str | None
    next: str | None
    label: str


@dataclass(frozen=True)
class ProcessPoliciesUploadView:
    enabled: bool
    idempotency_key: str
    max_bytes: int
    max_bytes_label: str
    note: str


@dataclass(frozen=True)
class ProcessPoliciesListView:
    rows: tuple[ProcessPoliciesRunRow, ...]
    page: int
    total_items: int
    links: ProcessPoliciesPageLinks
    empty: bool
    migration_note: str
    upload: ProcessPoliciesUploadView


@dataclass(frozen=True)
class ProcessPoliciesDetailView:
    id: int
    status: str
    correlation_id: str
    document_sha256: str
    document_sha256_short: str
    started_at: str
    completed_at: str
    duration_label: str
    requested_policy_type: str
    resolved_policy_type: str
    document_type: str
    extraction_goal: str
    routing_source: str
    source: str
    contract_version: str
    routing_model: str
    extraction_model: str
    config_fingerprint: str
    input_tokens: str
    cached_input_tokens: str
    output_tokens: str
    total_tokens: str
    cost_label: str
    retry_count: str
    error_class: str
    policy_id_label: str
    document_id_label: str
    step_count: str
    quality_flag_count: str
    back_href: str
    policy_href: str | None


@dataclass(frozen=True)
class ProcessPoliciesJobView:
    job_uuid: str
    status: str
    status_label: str
    attempt_count: int
    filename: str
    error_message: str
    run_href: str | None
    review_href: str | None
    back_href: str
    poll: bool
    note: str


@dataclass(frozen=True)
class ProcessPoliciesReviewFieldView:
    label: str
    value: str
    confidence: str


@dataclass(frozen=True)
class ProcessPoliciesReviewEditableFieldView:
    name: str
    label: str
    input_type: str
    value: str
    error: str


@dataclass(frozen=True)
class ProcessPoliciesReviewTableView:
    title: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    truncated: bool
    empty_label: str


@dataclass(frozen=True)
class ProcessPoliciesReviewEditableRowView:
    index: int
    values: dict[str, str]
    errors: dict[str, str]


@dataclass(frozen=True)
class ProcessPoliciesReviewCollectionEditorView:
    kind: str
    rows: tuple[ProcessPoliciesReviewEditableRowView, ...]
    collection_error: str
    blocked_reason: str
    enabled: bool
    code_options: tuple[tuple[str, str], ...] = ()
    type_options: tuple[str, ...] = ()
    vehicle_options: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ProcessPoliciesReviewView:
    job_uuid: str
    available: bool
    unavailable_reason: str
    filename: str
    extraction_run_id_label: str
    document_type: str
    policy_type: str
    extractable_label: str
    classification_summary: str
    policy_fields: tuple[ProcessPoliciesReviewFieldView, ...]
    editable_policy_fields: tuple[ProcessPoliciesReviewEditableFieldView, ...]
    coverage_table: ProcessPoliciesReviewTableView
    vehicle_table: ProcessPoliciesReviewTableView
    driver_table: ProcessPoliciesReviewTableView
    interest_table: ProcessPoliciesReviewTableView
    evidence_fields: tuple[ProcessPoliciesReviewFieldView, ...]
    repair_notes: tuple[str, ...]
    duplicate_status: str
    duplicate_action: str
    duplicate_message: str
    duplicate_policy_href: str | None
    duplicate_change_count: str
    run_href: str | None
    job_href: str
    back_href: str
    note: str
    can_save: bool
    can_skip: bool
    save_action: str
    skip_action: str
    save_idempotency_key: str
    skip_idempotency_key: str
    disposition_label: str
    disposition_message: str
    policy_href: str | None
    notice: str
    vehicle_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    driver_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    coverage_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    interest_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    draft_version: int = 0
    has_draft: bool = False
    draft_action: str = ""
    draft_discard_action: str = ""
    draft_notice: str = ""
    draft_notice_tone: str = ""


def _fmt_dt(value) -> str:
    if value is None:
        return "—"
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _fmt_duration(ms: int | None) -> str:
    if ms is None:
        return "—"
    if ms < 1000:
        return f"{ms} ms"
    return f"{ms / 1000:.1f} s"


def _fmt_optional(value) -> str:
    if value is None or value == "":
        return "—"
    return str(value)


def _fmt_cost(cost: float | None) -> str:
    if cost is None:
        return "—"
    return f"${cost:.4f}"


def _page_url(page: int) -> str:
    return "/policies/process?" + urlencode({"page": page})


def present_process_policies_upload(
    *,
    enabled: bool,
    max_bytes: int,
) -> ProcessPoliciesUploadView:
    if enabled:
        note = (
            "Upload one PDF to enqueue a durable extraction job. After extraction, "
            "Confirm & Save the as-extracted snapshot from the job review page."
        )
    else:
        note = (
            "Durable web upload is disabled. Set WEB_EXTRACTION_JOBS_INLINE=1 "
            "(development) or WEB_EXTRACTION_JOBS_CELERY=1 to enable. Streamlit "
            "remains the upload path."
        )
    return ProcessPoliciesUploadView(
        enabled=enabled,
        idempotency_key=str(uuid4()),
        max_bytes=max_bytes,
        max_bytes_label=f"{max_bytes // (1024 * 1024)} MiB",
        note=note,
    )


def present_process_policies_list(
    result: PageResult[ExtractionRunSummary],
    *,
    upload: ProcessPoliciesUploadView,
) -> ProcessPoliciesListView:
    rows = tuple(
        ProcessPoliciesRunRow(
            id=item.id,
            status=item.status,
            correlation_id=item.correlation_id,
            document_sha256_short=item.document_sha256_short,
            started_at=_fmt_dt(item.started_at),
            completed_at=_fmt_dt(item.completed_at),
            duration_label=_fmt_duration(item.duration_ms),
            document_type=_fmt_optional(item.document_type),
            policy_type=_fmt_optional(item.resolved_policy_type),
            model=_fmt_optional(item.extraction_model),
            policy_id_label=_fmt_optional(item.policy_id),
            detail_href=f"/policies/process/runs/{item.id}",
        )
        for item in result.items
    )
    return ProcessPoliciesListView(
        rows=rows,
        page=result.page,
        total_items=result.total_items,
        links=ProcessPoliciesPageLinks(
            previous=_page_url(result.page - 1) if result.has_previous else None,
            next=_page_url(result.page + 1) if result.has_next else None,
            label=(
                f"Page {result.page} of {max(1, result.total_pages)} · "
                f"{result.total_items} runs"
            ),
        ),
        empty=result.total_items == 0,
        migration_note=(
            "Overview scalar edits, Confirm & Save, and Discard are available on the job "
            "review page. Inventory collections, relationships, and PDF preview remain in Streamlit."
        ),
        upload=upload,
    )


def present_process_policies_detail(
    detail: ExtractionRunDetail,
    *,
    back_href: str = "/policies/process",
) -> ProcessPoliciesDetailView:
    policy_href = f"/database/policies/{detail.policy_id}" if detail.policy_id else None
    return ProcessPoliciesDetailView(
        id=detail.id,
        status=detail.status,
        correlation_id=detail.correlation_id,
        document_sha256=detail.document_sha256,
        document_sha256_short=detail.document_sha256_short,
        started_at=_fmt_dt(detail.started_at),
        completed_at=_fmt_dt(detail.completed_at),
        duration_label=_fmt_duration(detail.duration_ms),
        requested_policy_type=_fmt_optional(detail.requested_policy_type),
        resolved_policy_type=_fmt_optional(detail.resolved_policy_type),
        document_type=_fmt_optional(detail.document_type),
        extraction_goal=_fmt_optional(detail.extraction_goal),
        routing_source=_fmt_optional(detail.routing_source),
        source=_fmt_optional(detail.source),
        contract_version=_fmt_optional(detail.contract_version),
        routing_model=_fmt_optional(detail.routing_model),
        extraction_model=_fmt_optional(detail.extraction_model),
        config_fingerprint=_fmt_optional(detail.config_fingerprint),
        input_tokens=_fmt_optional(detail.input_tokens),
        cached_input_tokens=_fmt_optional(detail.cached_input_tokens),
        output_tokens=_fmt_optional(detail.output_tokens),
        total_tokens=_fmt_optional(detail.total_tokens),
        cost_label=_fmt_cost(detail.cost),
        retry_count=str(detail.retry_count),
        error_class=_fmt_optional(detail.error_class),
        policy_id_label=_fmt_optional(detail.policy_id),
        document_id_label=_fmt_optional(detail.document_id),
        step_count=str(detail.step_count),
        quality_flag_count=str(detail.quality_flag_count),
        back_href=back_href,
        policy_href=policy_href,
    )


def present_process_policies_job(detail: ExtractionJobDetail) -> ProcessPoliciesJobView:
    snapshot = detail.snapshot
    status = snapshot.status
    run_href = (
        f"/policies/process/runs/{detail.extraction_run_id}"
        if detail.extraction_run_id is not None
        else None
    )
    review_href = (
        f"/policies/process/jobs/{snapshot.job_id}/review"
        if detail.has_review_payload and status == JobStatus.SUCCEEDED
        else None
    )
    return ProcessPoliciesJobView(
        job_uuid=str(snapshot.job_id),
        status=status.value,
        status_label=status.value.replace("_", " ").title(),
        attempt_count=snapshot.attempt_count,
        filename=detail.display_filename or "document.pdf",
        error_message=snapshot.safe_error_message or "",
        run_href=run_href,
        review_href=review_href,
        back_href="/policies/process",
        poll=status
        in {JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.CANCELLING},
        note=(
            "Extraction runs on a durable worker. Open review to Confirm & Save the "
            "as-extracted snapshot or Discard it. Field edits remain in Streamlit."
        ),
    )


def _table_from_rows(
    *,
    title: str,
    rows,
    truncated: bool,
    empty_label: str,
) -> ProcessPoliciesReviewTableView:
    headers: list[str] = []
    body: list[tuple[str, ...]] = []
    for row in rows:
        for key in row.cells:
            if key not in headers:
                headers.append(key)
    for row in rows:
        body.append(tuple(row.cells.get(header, "—") for header in headers))
    return ProcessPoliciesReviewTableView(
        title=title,
        headers=tuple(headers),
        rows=tuple(body),
        truncated=truncated,
        empty_label=empty_label,
    )


def _collection_editor_view(editor) -> ProcessPoliciesReviewCollectionEditorView | None:
    if editor is None:
        return None
    return ProcessPoliciesReviewCollectionEditorView(
        kind=editor.kind,
        rows=tuple(
            ProcessPoliciesReviewEditableRowView(
                index=row.index,
                values=dict(row.values),
                errors=dict(row.errors),
            )
            for row in editor.rows
        ),
        collection_error=editor.collection_error,
        blocked_reason=editor.blocked_reason,
        enabled=editor.enabled,
        code_options=coverage_code_options() if editor.kind == "coverages" else (),
        type_options=interest_type_options() if editor.kind == "interests" else (),
    )


def present_process_policies_review(
    review: ExtractionReviewRead,
    *,
    notice: str = "",
    draft_notice: str = "",
    draft_notice_tone: str = "",
) -> ProcessPoliciesReviewView:
    extractable_label = "—"
    if review.extractable is True:
        extractable_label = "Yes"
    elif review.extractable is False:
        extractable_label = "No"
    duplicate = review.duplicate
    duplicate_policy_href = None
    if duplicate is not None and duplicate.existing_policy_id is not None:
        duplicate_policy_href = f"/database/policies/{duplicate.existing_policy_id}"
    run_href = (
        f"/policies/process/runs/{review.extraction_run_id}"
        if review.extraction_run_id is not None
        else None
    )
    disposition = review.review_disposition
    disposition_label = ""
    disposition_message = ""
    if disposition == "saved":
        disposition_label = "Saved"
        disposition_message = "Policy save completed."
    elif disposition == "noop_acknowledged":
        disposition_label = "No-op match"
        disposition_message = (
            "Exact match acknowledged — no policy history or field rows were created."
        )
    elif disposition == "discarded":
        disposition_label = "Discarded"
        disposition_message = "Review discarded without saving."
    policy_href = (
        f"/database/policies/{review.review_policy_id}"
        if review.review_policy_id is not None
        else None
    )
    draft_note = (
        "Edits autosave to a server draft so refresh keeps your work. "
        "Dirty-leave warns only when the form differs from the last saved draft. "
        "Relationships, endorsement, and PDF.js remain deferred."
        if review.can_save
        else (
            "Relationships, endorsement, and PDF.js remain deferred."
        )
    )
    return ProcessPoliciesReviewView(
        job_uuid=review.job_uuid,
        available=review.available,
        unavailable_reason=review.unavailable_reason or "",
        filename=review.display_filename or "document.pdf",
        extraction_run_id_label=_fmt_optional(review.extraction_run_id),
        document_type=review.document_type,
        policy_type=review.policy_type,
        extractable_label=extractable_label,
        classification_summary=review.classification_summary,
        policy_fields=tuple(
            ProcessPoliciesReviewFieldView(
                label=field.label,
                value=field.value,
                confidence=field.confidence or "—",
            )
            for field in review.policy_fields
        ),
        editable_policy_fields=tuple(
            ProcessPoliciesReviewEditableFieldView(
                name=field.name,
                label=field.label,
                input_type=field.input_type,
                value=field.value,
                error=field.error,
            )
            for field in review.editable_policy_fields
        ),
        coverage_table=_table_from_rows(
            title="Coverages",
            rows=review.coverages,
            truncated=review.coverage_truncated,
            empty_label="No coverages in this snapshot.",
        ),
        vehicle_table=_table_from_rows(
            title="Vehicles",
            rows=review.vehicles,
            truncated=review.vehicle_truncated,
            empty_label="No vehicles in this snapshot.",
        ),
        driver_table=_table_from_rows(
            title="Drivers",
            rows=review.drivers,
            truncated=review.driver_truncated,
            empty_label="No drivers in this snapshot.",
        ),
        interest_table=_table_from_rows(
            title="Additional interests",
            rows=review.interests,
            truncated=review.interest_truncated,
            empty_label="No additional interests in this snapshot.",
        ),
        evidence_fields=tuple(
            ProcessPoliciesReviewFieldView(
                label=field.label,
                value=field.value,
                confidence="—",
            )
            for field in review.evidence_fields
        ),
        repair_notes=review.repair_notes,
        duplicate_status=duplicate.status if duplicate else "—",
        duplicate_action=duplicate.action if duplicate else "—",
        duplicate_message=duplicate.message if duplicate else "—",
        duplicate_policy_href=duplicate_policy_href,
        duplicate_change_count=(
            str(duplicate.change_count)
            if duplicate is not None and duplicate.change_count is not None
            else "—"
        ),
        run_href=run_href,
        job_href=f"/policies/process/jobs/{review.job_uuid}",
        back_href="/policies/process",
        note=draft_note,
        can_save=review.can_save,
        can_skip=review.can_skip,
        save_action=f"/policies/process/jobs/{review.job_uuid}/save",
        skip_action=f"/policies/process/jobs/{review.job_uuid}/skip",
        save_idempotency_key=review.save_idempotency_key or str(uuid4()),
        skip_idempotency_key=review.skip_idempotency_key or str(uuid4()),
        disposition_label=disposition_label,
        disposition_message=disposition_message,
        policy_href=policy_href,
        notice=notice,
        vehicle_editor=_collection_editor_view(review.vehicle_editor),
        driver_editor=_collection_editor_view(review.driver_editor),
        coverage_editor=_collection_editor_view(review.coverage_editor),
        interest_editor=_collection_editor_view(review.interest_editor),
        draft_version=int(review.draft_version or 0),
        has_draft=bool(review.has_draft),
        draft_action=f"/policies/process/jobs/{review.job_uuid}/review/draft",
        draft_discard_action=f"/policies/process/jobs/{review.job_uuid}/review/draft/discard",
        draft_notice=draft_notice,
        draft_notice_tone=draft_notice_tone,
    )
