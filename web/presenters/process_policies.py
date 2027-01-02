"""Display models for Process Policies extraction-run history and jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Literal
from urllib.parse import urlencode
from uuid import uuid4

from core import business_time
from core.application.dto.common import PageResult
from core.application.dto.extraction_review import (
    ExtractionReviewRead,
    ExtractionReviewRejectedCoverage,
)
from core.application.dto.extraction_runs import ExtractionRunDetail, ExtractionRunSummary
from core.application.dto.operations import ExtractionJobDetail, JobStatus
from core.application.extraction_jobs import SUPPORTED_POLICY_TYPE_OVERRIDES
from core.application.extraction_review import (
    MANUAL_ENTRY_CONFIDENCE_LEVELS,
    MANUAL_ENTRY_POLICY_TYPES,
    MANUAL_ENTRY_TEXT_FIELDS,
)
from core.application.pdf_upload import DEFAULT_MAX_PDF_PAGES
from core.application.policy_collection_edits import (
    coverage_code_options,
    eligible_vehicle_options,
    interest_type_options,
)
from core.application.policy_normalization import format_policy_type_label
from core.collection_compare import UpdateImpact
from policyextract.ontology.display import coverage_display_order
from policyextract.ontology.registry import (
    COVERAGE_REASON_DEDUCTIBLE_REQUIRED,
    COVERAGE_REASON_FAMILY_MISMATCH,
    COVERAGE_REASON_FORBIDDEN_LIMIT_KEYS,
    COVERAGE_REASON_MISSING_CODE,
    COVERAGE_REASON_NOT_ALLOWED_FOR_POLICY_TYPE,
    COVERAGE_REASON_STRUCTURE_MISMATCH,
    COVERAGE_REASON_UNKNOWN_CODE,
    COVERAGE_REGISTRY,
)
from policyextract.pipeline.canonical import VEHICLE_REQUIRED_CODES
from policyextract.pipeline.policy_types import is_unset_policy_type
from policyextract.validation import (
    SystemReviewResult,
    derive_system_review_disposition,
    system_review_from_summary,
)
from web.pdfjs import pdfjs_available
from web.presenters.process_policies_decision import (
    DEFAULT_SYSTEM_REASON_LABEL,  # noqa: F401
    SYSTEM_REASON_LABELS,  # noqa: F401
    ProcessPoliciesDecisionView,
    ProcessPoliciesReviewDiffRowView,
    format_system_reason_labels,
    present_process_policies_decision,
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
    policy_href: str | None
    detail_href: str


@dataclass(frozen=True)
class ProcessPoliciesPageLinks:
    previous: str | None
    next: str | None
    label: str


@dataclass(frozen=True)
class ProcessPoliciesPolicyTypeOption:
    value: str
    label: str
    selected: bool = False


@dataclass(frozen=True)
class ProcessPoliciesUploadView:
    enabled: bool
    idempotency_key: str
    max_bytes: int
    max_bytes_label: str
    max_files: int
    note: str
    policy_type_options: tuple[ProcessPoliciesPolicyTypeOption, ...]
    max_pages: int = DEFAULT_MAX_PDF_PAGES


@dataclass(frozen=True)
class ProcessPoliciesQueueRowView:
    job_uuid: str
    filename: str
    status: str
    status_label: str
    attempt_count: int
    created_at: str
    error_message: str
    review_href: str | None
    job_href: str
    open_href: str
    policy_href: str | None
    can_cancel: bool
    can_retry: bool
    can_discard: bool
    cancel_href: str
    retry_href: str
    retry_idempotency_key: str
    discard_href: str
    decision: ProcessPoliciesDecisionView | None = None
    system_review_disposition: str = "REVIEW"
    system_review_priority: int = 2
    system_reason_codes: tuple[str, ...] = ()
    system_reason_labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProcessPoliciesQueueView:
    rows: tuple[ProcessPoliciesQueueRowView, ...]
    active_rows: tuple[ProcessPoliciesQueueRowView, ...]
    inflight_rows: tuple[ProcessPoliciesQueueRowView, ...]
    decision_rows: tuple[ProcessPoliciesQueueRowView, ...]
    recent_rows: tuple[ProcessPoliciesQueueRowView, ...]
    waiting_count: int
    empty: bool
    poll: bool
    status_href: str
    workflow_step: Literal[1, 2, 3] = 1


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
    finished_at: str
    filename: str
    error_message: str
    action_error: str
    run_href: str | None
    review_href: str | None
    back_href: str
    poll: bool
    note: str
    can_retry: bool
    retry_unavailable_reason: str
    retry_href: str
    retry_idempotency_key: str
    can_discard: bool = False
    discard_href: str = ""
    decision_available: bool = False
    can_save_extracted: bool = False
    save_action: str = ""
    save_idempotency_key: str = ""
    draft_version: int = 0
    fast_save_state_token: str = ""
    has_existing_policy: bool = False
    requires_update_confirmation: bool = False
    is_noop_match: bool = False
    completion_message: str = ""
    completion_warning: str = ""
    unavailable_reason: str = ""
    can_remove: bool = False
    skip_action: str = ""
    skip_idempotency_key: str = ""
    diff_rows: tuple[ProcessPoliciesReviewDiffRowView, ...] = ()
    system_review_disposition: str = "REVIEW"
    system_review_priority: int = 2
    system_reason_codes: tuple[str, ...] = ()
    system_reason_labels: tuple[str, ...] = ()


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
    confidence_label: str
    evidence_page: int | None
    evidence_snippet: str
    edited: bool
    extracted_value: str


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
    vehicle_required_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProcessPoliciesReviewCustomerMatchView:
    confidence: str
    customer_id: int | None
    customer_name: str
    reason: str
    needs_confirm: bool
    confirmed_customer_id: int | None
    denied: bool
    commercial_owner_name: str
    status_label: str


@dataclass(frozen=True)
class ProcessPoliciesReviewRelatedPolicyView:
    policy_id: int
    policy_number: str
    insured_name: str
    carrier_name: str
    relationship_type: str
    relationship_label: str
    score_percent: str
    detail_href: str


@dataclass(frozen=True)
class ProcessPoliciesReviewRejectedCoverageView:
    label: str
    reason: str


@dataclass(frozen=True)
class ProcessPoliciesReviewGlClassificationView:
    class_code: str
    description: str
    premium_basis: str
    exposure: str
    location_number: str


@dataclass(frozen=True)
class ProcessPoliciesReviewGlDetailsView:
    coverage_trigger: str
    retroactive_date: str
    retroactive_date_input_type: str
    aggregate_applies_per: str
    aggregate_applies_other_text: str
    deductible_or_sir_type: str
    deductible_or_sir_amount: str
    deductible_or_sir_basis: str
    additional_insured_ongoing_ops: bool
    additional_insured_completed_ops: bool
    primary_and_noncontributory: bool
    waiver_of_subrogation: bool
    per_project_aggregate: bool
    per_location_aggregate: bool
    form_numbers: str
    classifications: tuple[ProcessPoliciesReviewGlClassificationView, ...]
    errors: dict[str, str]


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
    legacy_limit_edits: dict[str, str]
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
    notice: str
    vehicle_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    driver_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    coverage_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    interest_editor: ProcessPoliciesReviewCollectionEditorView | None = None
    draft_version: int = 0
    has_draft: bool = False
    review_state_token: str = ""
    reviewed_diff_token: str = ""
    update_mode: str | None = None
    update_lock_reason: str = ""
    update_notices: tuple[str, ...] = ()
    edited_fields: tuple[str, ...] = ()
    impact: UpdateImpact = field(default_factory=UpdateImpact)
    draft_action: str = ""
    draft_discard_action: str = ""
    draft_notice: str = ""
    draft_notice_tone: str = ""
    has_source_document: bool = False
    document_href: str | None = None
    pdfjs_available: bool = False
    is_endorsement: bool = False
    endorsement_fields: tuple[ProcessPoliciesReviewFieldView, ...] = ()
    unknown_fields: tuple[ProcessPoliciesReviewFieldView, ...] = ()
    low_confidence_count: int = 0
    medium_confidence_count: int = 0
    confidence_filter: str = ""
    confidence_filter_href: str = ""
    confidence_filter_clear_href: str = ""
    duplicate_outcome_label: str = ""
    create_new_allowed: bool = True
    is_noop_match: bool = False
    existing_policy_number: str = ""
    selected_duplicate_action: str = ""
    customer_match: ProcessPoliciesReviewCustomerMatchView | None = None
    diff_rows: tuple[ProcessPoliciesReviewDiffRowView, ...] = ()
    related_policies: tuple[ProcessPoliciesReviewRelatedPolicyView, ...] = ()
    has_existing_policy: bool = False
    system_review_disposition: str = "REVIEW"
    system_review_priority: int = 2
    system_reason_codes: tuple[str, ...] = ()
    system_reason_labels: tuple[str, ...] = ()
    rejected_coverages: tuple[ProcessPoliciesReviewRejectedCoverageView, ...] = ()
    gl_details: ProcessPoliciesReviewGlDetailsView | None = None
    hide_empty_auto_schedules: bool = False

    @property
    def requires_update_confirmation(self) -> bool:
        return self.can_save and self.has_existing_policy and self.impact.destructive

    @property
    def save_label(self) -> str:
        if not self.requires_update_confirmation:
            return "Save to the Database"
        actions = []
        count = sum(self.impact.removals.values())
        if count:
            names = {
                "vehicles": "vehicle",
                "drivers": "driver",
                "coverages": "coverage",
                "additional_interests": "additional interest",
                "general_liability.classifications": "GL classification",
            }
            noun = (
                names[next(iter(self.impact.removals))]
                if len(self.impact.removals) == 1
                else "item"
            )
            actions.append(f"remove {count} {noun}{'s' if count != 1 else ''}")
        if reductions := self.impact.reductions:
            actions.append(f"reduce {reductions} limit{'s' if reductions != 1 else ''}")
        return "Update policy & " + " and ".join(actions)


def _fmt_dt(value) -> str:
    return business_time.format_datetime(value, "%Y-%m-%d %I:%M:%S %p", empty="—")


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


def _fmt_policy_type(value) -> str:
    text = str(value or "").strip()
    if not text:
        return "—"
    if is_unset_policy_type(text):
        return format_policy_type_label(text)
    return text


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
    max_files: int,
) -> ProcessPoliciesUploadView:
    max_bytes_label = f"{max_bytes // (1024 * 1024)} MiB"
    if enabled:
        note = (
            f"Upload up to {max_files} PDFs ({max_bytes_label} max each) to enqueue "
            "durable extraction jobs — drag and drop or choose files. Track progress "
            "in Recent uploads below, then choose Save to the Database or Review "
            "before Saving for each document."
        )
    else:
        note = (
            "Durable web upload is disabled. Set WEB_EXTRACTION_JOBS_INLINE=1 "
            "(development) or WEB_EXTRACTION_JOBS_CELERY=1 to enable."
        )
    policy_type_options = (
        ProcessPoliciesPolicyTypeOption(
            value="",
            label="Auto-detect",
        ),
        *(
            ProcessPoliciesPolicyTypeOption(
                value=policy_type,
                label=policy_type.replace("_", " ").title(),
                selected=policy_type == "commercial_auto",
            )
            for policy_type in SUPPORTED_POLICY_TYPE_OVERRIDES
        ),
    )
    return ProcessPoliciesUploadView(
        enabled=enabled,
        idempotency_key=str(uuid4()),
        max_bytes=max_bytes,
        max_bytes_label=max_bytes_label,
        max_files=max_files,
        note=note,
        policy_type_options=policy_type_options,
    )


_QUEUE_STATUS_LABELS = {
    "saved": "Completed",
    "noop_acknowledged": "Completed (no changes)",
    "discarded": "Completed (skipped)",
}


def saved_policy_id(detail: ExtractionJobDetail) -> int | None:
    summary = detail.snapshot.result_summary
    if detail.snapshot.status != JobStatus.SUCCEEDED or summary.get("review_disposition") not in {
        "saved",
        "noop_acknowledged",
    }:
        return None
    value = str(summary.get("policy_id") or "")
    return int(value) if value.isdecimal() and len(value) < 19 else None


def _queue_status(detail: ExtractionJobDetail) -> tuple[str, str]:
    """Map job state to the document queue labels."""

    status = detail.snapshot.status
    if status == JobStatus.QUEUED:
        return "queued", "Queued"
    if status == JobStatus.RUNNING:
        return "processing", "Reading policy"
    if status == JobStatus.CANCELLING:
        return "processing", "Cancelling"
    if status == JobStatus.SUCCEEDED:
        disposition = str(detail.snapshot.result_summary.get("review_disposition") or "")
        if disposition in _QUEUE_STATUS_LABELS:
            return "completed", _QUEUE_STATUS_LABELS[disposition]
        return "reviewing", "Ready to review"
    if status == JobStatus.FAILED:
        return "failed", "Failed"
    if status == JobStatus.CANCELLED:
        return "cancelled", "Cancelled"
    return status.value, status.value.replace("_", " ").title()


def process_policies_workflow_step(*, saved: bool, extracting: bool) -> Literal[1, 2, 3]:
    """Upload → extract → save. Saved query wins over in-flight work."""
    if saved:
        return 3
    if extracting:
        return 2
    return 1


def present_process_policies_queue(
    details,
    *,
    reviews: dict[str, ExtractionReviewRead] | None = None,
    status_href: str = "/policies/process/queue/status",
    saved: bool = False,
) -> ProcessPoliciesQueueView:
    rows: list[ProcessPoliciesQueueRowView] = []
    active_rows: list[ProcessPoliciesQueueRowView] = []
    inflight_rows: list[ProcessPoliciesQueueRowView] = []
    decision_rows: list[ProcessPoliciesQueueRowView] = []
    recent_rows: list[ProcessPoliciesQueueRowView] = []
    waiting_count = 0
    poll = False
    reviews = reviews or {}
    for detail in details:
        snapshot = detail.snapshot
        if snapshot.status == JobStatus.CANCELLED and snapshot.error_code == "discarded_by_user":
            # Discarded failures remain durable for audit/history, but are no
            # longer actionable queue work.
            continue
        status_key, status_label = _queue_status(detail)
        if status_key in {"queued", "processing"}:
            poll = True
        if status_key == "queued":
            waiting_count += 1
        decision = None
        review = reviews.get(str(snapshot.job_id))
        if status_key == "reviewing":
            decision = present_process_policies_decision(detail, review=review)
        if review is not None:
            system_review = SystemReviewResult(
                review.system_review_disposition,
                review.system_review_priority,
                review.system_reason_codes,
            )
        else:
            system_review = system_review_from_summary(
                snapshot.result_summary
            ) or derive_system_review_disposition(None, None)
        review_href = decision.review_href if decision is not None else None
        job_href = f"/policies/process/jobs/{snapshot.job_id}"
        policy_id = saved_policy_id(detail)
        row = ProcessPoliciesQueueRowView(
            job_uuid=str(snapshot.job_id),
            filename=detail.display_filename or "document.pdf",
            status=status_key,
            status_label=status_label,
            attempt_count=snapshot.attempt_count,
            created_at=_fmt_dt(snapshot.created_at),
            error_message=snapshot.safe_error_message or "",
            review_href=review_href,
            job_href=job_href,
            open_href=review_href or job_href,
            policy_href=f"/database/policies/{policy_id}" if policy_id else None,
            can_cancel=snapshot.status in {JobStatus.QUEUED, JobStatus.RUNNING},
            can_retry=detail.can_retry,
            can_discard=snapshot.status in {JobStatus.FAILED, JobStatus.CANCELLED},
            cancel_href=f"/policies/process/jobs/{snapshot.job_id}/cancel",
            retry_href=f"/policies/process/jobs/{snapshot.job_id}/retry",
            retry_idempotency_key=str(uuid4()),
            discard_href=f"/policies/process/jobs/{snapshot.job_id}/discard",
            system_review_disposition=system_review.disposition,
            system_review_priority=system_review.priority,
            system_reason_codes=system_review.reason_codes,
            system_reason_labels=format_system_reason_labels(system_review.reason_codes),
            decision=decision,
        )
        rows.append(row)
        if status_key == "completed":
            recent_rows.append(row)
        else:
            active_rows.append(row)
            if status_key in {"queued", "processing"}:
                inflight_rows.append(row)
            elif decision is not None or status_key == "reviewing":
                decision_rows.append(row)
            else:
                # Failed/cancelled/other active rows stay visible with inflight polling
                # peers so cancel/retry remain available without a separate region.
                inflight_rows.append(row)
    # ``details`` are already newest-first.  A stable rank-only sort preserves
    # created-at/id ordering inside each disposition rank.
    inflight_rows.sort(
        key=lambda row: 0 if row.status == "processing" else 1 if row.status == "queued" else 2
    )
    decision_rows.sort(key=lambda row: -row.system_review_priority)
    extracting = bool(waiting_count or active_rows or decision_rows)
    return ProcessPoliciesQueueView(
        rows=tuple(rows),
        active_rows=tuple(active_rows),
        inflight_rows=tuple(inflight_rows),
        decision_rows=tuple(decision_rows),
        recent_rows=tuple(recent_rows),
        waiting_count=waiting_count,
        empty=not rows,
        poll=poll,
        status_href=status_href,
        workflow_step=process_policies_workflow_step(saved=saved, extracting=extracting),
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
            policy_type=_fmt_policy_type(item.resolved_policy_type),
            model=_fmt_optional(item.extraction_model),
            policy_id_label=_fmt_optional(item.policy_id),
            policy_href=f"/database/policies/{item.policy_id}" if item.policy_id else None,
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
                f"Page {result.page} of {max(1, result.total_pages)} · {result.total_items} runs"
            ),
        ),
        empty=result.total_items == 0,
        migration_note=(
            "Each completed document can be saved from the queue or opened in review. The review "
            "workspace includes the source PDF, editable policy fields, inventory collections, "
            "differences, relationships, and protected save actions."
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
        resolved_policy_type=_fmt_policy_type(detail.resolved_policy_type),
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


def present_process_policies_job(
    detail: ExtractionJobDetail,
    *,
    review=None,
    action_error: str = "",
) -> ProcessPoliciesJobView:
    snapshot = detail.snapshot
    status = snapshot.status
    run_href = (
        f"/policies/process/runs/{detail.extraction_run_id}"
        if detail.extraction_run_id is not None
        else None
    )
    decision = present_process_policies_decision(detail, review=review)
    if status == JobStatus.SUCCEEDED and decision.can_remove:
        note = (
            "The extracted snapshot is gone. Remove this item from the queue or re-upload the PDF."
        )
    elif status == JobStatus.SUCCEEDED:
        note = "This document is ready. Open review if the workbench did not open automatically."
    elif status in {JobStatus.FAILED, JobStatus.CANCELLED}:
        note = "Return to Recent uploads to choose another document or monitor other jobs."
    else:
        note = "You can leave this page. Your document will keep processing."
    return ProcessPoliciesJobView(
        job_uuid=str(snapshot.job_id),
        status=status.value,
        status_label=_queue_status(detail)[1],
        attempt_count=snapshot.attempt_count,
        finished_at=_fmt_dt(snapshot.finished_at),
        filename=detail.display_filename or "document.pdf",
        error_message=snapshot.safe_error_message or "",
        action_error=action_error,
        run_href=run_href,
        review_href=decision.review_href,
        back_href="/policies/process",
        poll=status in {JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.CANCELLING},
        note=note,
        can_retry=detail.can_retry,
        retry_unavailable_reason=detail.retry_unavailable_reason,
        retry_href=f"/policies/process/jobs/{snapshot.job_id}/retry",
        retry_idempotency_key=str(uuid4()),
        can_discard=status in {JobStatus.FAILED, JobStatus.CANCELLED},
        discard_href=f"/policies/process/jobs/{snapshot.job_id}/discard",
        decision_available=decision.decision_available,
        can_save_extracted=decision.can_save_extracted,
        save_action=decision.save_action,
        save_idempotency_key=decision.save_idempotency_key,
        draft_version=decision.draft_version,
        fast_save_state_token=decision.fast_save_state_token,
        has_existing_policy=decision.has_existing_policy,
        requires_update_confirmation=decision.requires_update_confirmation,
        is_noop_match=decision.is_noop_match,
        completion_message=decision.completion_message,
        completion_warning=decision.completion_warning,
        unavailable_reason=decision.unavailable_reason,
        can_remove=decision.can_remove,
        skip_action=decision.skip_action,
        skip_idempotency_key=decision.skip_idempotency_key,
        diff_rows=decision.diff_rows,
        system_review_disposition=decision.system_review_disposition,
        system_review_priority=decision.system_review_priority,
        system_reason_codes=decision.system_reason_codes,
        system_reason_labels=decision.system_reason_labels,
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


_CONFIDENCE_LABELS = {"high": "High", "medium": "Medium", "low": "Low"}

_REJECTED_COVERAGE_REASON_LABELS: dict[str, str] = {
    COVERAGE_REASON_NOT_ALLOWED_FOR_POLICY_TYPE: (
        "This coverage is not supported for this policy type."
    ),
    COVERAGE_REASON_MISSING_CODE: "Coverage code was missing from the extracted row.",
    COVERAGE_REASON_UNKNOWN_CODE: "Coverage code is not recognized in the coverage list.",
    COVERAGE_REASON_FAMILY_MISMATCH: "Coverage category did not match the coverage definition.",
    COVERAGE_REASON_STRUCTURE_MISMATCH: (
        "Coverage limit format did not match the expected structure."
    ),
    COVERAGE_REASON_FORBIDDEN_LIMIT_KEYS: "Coverage included an unsupported limit field.",
    COVERAGE_REASON_DEDUCTIBLE_REQUIRED: "Coverage was missing a required deductible.",
    "MALFORMED_COVERAGE_ROW": "Extracted coverage row was malformed and could not be imported.",
}
_DEFAULT_REJECTED_COVERAGE_REASON = (
    "This extracted coverage row could not be imported automatically."
)


def _rejected_coverage_view(
    item: ExtractionReviewRejectedCoverage,
) -> ProcessPoliciesReviewRejectedCoverageView:
    code = str(item.coverage_code or "").strip()
    if code and code in COVERAGE_REGISTRY:
        display_name = str(COVERAGE_REGISTRY[code].get("display_name") or "").strip()
        label = f"{display_name} ({code})" if display_name and display_name != code else code
    elif code:
        label = "Unrecognized coverage"
    else:
        label = "Unspecified coverage"
    reason_code = str(item.reason_code or "").strip()
    if reason_code == COVERAGE_REASON_NOT_ALLOWED_FOR_POLICY_TYPE and (
        not code or code not in COVERAGE_REGISTRY
    ):
        reason = _REJECTED_COVERAGE_REASON_LABELS[COVERAGE_REASON_UNKNOWN_CODE]
    else:
        reason = _REJECTED_COVERAGE_REASON_LABELS.get(
            reason_code, _DEFAULT_REJECTED_COVERAGE_REASON
        )
    return ProcessPoliciesReviewRejectedCoverageView(label=label, reason=reason)


def _confidence_label(confidence: str | None) -> str:
    if confidence is None:
        return "Not scored"
    return _CONFIDENCE_LABELS.get(confidence, "Not scored")


def _collection_editor_view(
    editor, vehicle_editor=None
) -> ProcessPoliciesReviewCollectionEditorView | None:
    if editor is None:
        return None
    rows = editor.rows
    if editor.kind == "coverages":
        rows = sorted(rows, key=lambda row: coverage_display_order(row.values))
    return ProcessPoliciesReviewCollectionEditorView(
        kind=editor.kind,
        rows=tuple(
            ProcessPoliciesReviewEditableRowView(
                index=row.index,
                values=dict(row.values),
                errors=dict(row.errors),
            )
            for row in rows
        ),
        collection_error=editor.collection_error,
        blocked_reason=editor.blocked_reason,
        enabled=editor.enabled,
        code_options=coverage_code_options() if editor.kind == "coverages" else (),
        vehicle_options=eligible_vehicle_options(
            [SimpleNamespace(**row.values) for row in vehicle_editor.rows]
        )
        if vehicle_editor
        else (),
        vehicle_required_codes=tuple(sorted(VEHICLE_REQUIRED_CODES))
        if editor.kind == "coverages"
        else (),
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
        review_back = f"/policies/process/jobs/{review.job_uuid}/review"
        duplicate_policy_href = (
            f"/database/policies/{duplicate.existing_policy_id}?back={review_back}"
        )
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
    draft_note = (
        "Edits autosave to a server draft so refresh keeps your work. "
        "Dirty-leave warns only when the form differs from the last saved draft."
        if review.can_save
        else ""
    )
    customer_view = None
    if review.customer_match is not None:
        match = review.customer_match
        if match.denied:
            status_label = "Needs customer assignment"
        elif match.confirmed_customer_id is not None:
            status_label = f"Servicing customer confirmed: {match.customer_name}"
        elif match.customer_id is not None:
            status_label = f"Suggested servicing customer: {match.customer_name}"
        else:
            status_label = "No customer match — needs assignment"
        customer_view = ProcessPoliciesReviewCustomerMatchView(
            confidence=match.confidence,
            customer_id=match.customer_id,
            customer_name=match.customer_name,
            reason=match.reason,
            needs_confirm=match.needs_confirm,
            confirmed_customer_id=match.confirmed_customer_id,
            denied=match.denied,
            commercial_owner_name=match.commercial_owner_name,
            status_label=status_label,
        )
    selected_action = review.selected_duplicate_action or (
        duplicate.action if duplicate else "create_new"
    )
    editable_policy_fields = tuple(
        ProcessPoliciesReviewEditableFieldView(
            name=field.name,
            label=field.label,
            input_type=field.input_type,
            value=field.value,
            error=field.error,
            confidence_label=_confidence_label(field.confidence),
            evidence_page=field.evidence_page,
            evidence_snippet=field.evidence_snippet,
            edited=field.edited,
            extracted_value=field.extracted_value,
        )
        for field in review.editable_policy_fields
    )
    gl_details_view = None
    if review.gl_details is not None:
        gl = review.gl_details
        gl_details_view = ProcessPoliciesReviewGlDetailsView(
            coverage_trigger=gl.coverage_trigger,
            retroactive_date=gl.retroactive_date,
            retroactive_date_input_type=gl.retroactive_date_input_type,
            aggregate_applies_per=gl.aggregate_applies_per,
            aggregate_applies_other_text=gl.aggregate_applies_other_text,
            deductible_or_sir_type=gl.deductible_or_sir_type,
            deductible_or_sir_amount=gl.deductible_or_sir_amount,
            deductible_or_sir_basis=gl.deductible_or_sir_basis,
            additional_insured_ongoing_ops=gl.additional_insured_ongoing_ops,
            additional_insured_completed_ops=gl.additional_insured_completed_ops,
            primary_and_noncontributory=gl.primary_and_noncontributory,
            waiver_of_subrogation=gl.waiver_of_subrogation,
            per_project_aggregate=gl.per_project_aggregate,
            per_location_aggregate=gl.per_location_aggregate,
            form_numbers=gl.form_numbers,
            classifications=tuple(
                ProcessPoliciesReviewGlClassificationView(
                    class_code=row.class_code,
                    description=row.description,
                    premium_basis=row.premium_basis,
                    exposure=row.exposure,
                    location_number=row.location_number,
                )
                for row in gl.classifications
            ),
            errors=dict(gl.errors),
        )
    return ProcessPoliciesReviewView(
        job_uuid=review.job_uuid,
        available=review.available,
        unavailable_reason=review.unavailable_reason or "",
        filename=review.display_filename or "document.pdf",
        extraction_run_id_label=_fmt_optional(review.extraction_run_id),
        document_type=review.document_type,
        policy_type=_fmt_policy_type(review.policy_type),
        extractable_label=extractable_label,
        classification_summary=review.classification_summary,
        system_review_disposition=review.system_review_disposition,
        system_review_priority=review.system_review_priority,
        system_reason_codes=review.system_reason_codes,
        system_reason_labels=format_system_reason_labels(review.system_reason_codes),
        rejected_coverages=tuple(
            _rejected_coverage_view(item) for item in review.rejected_coverages
        ),
        policy_fields=tuple(
            ProcessPoliciesReviewFieldView(
                label=field.label,
                value=field.value,
                confidence=field.confidence or "—",
            )
            for field in review.policy_fields
        ),
        editable_policy_fields=editable_policy_fields,
        legacy_limit_edits=review.legacy_limit_edits,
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
        duplicate_change_count=str(review.diff_count),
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
        notice=notice,
        vehicle_editor=_collection_editor_view(review.vehicle_editor),
        driver_editor=_collection_editor_view(review.driver_editor),
        coverage_editor=_collection_editor_view(review.coverage_editor, review.vehicle_editor),
        interest_editor=_collection_editor_view(review.interest_editor),
        draft_version=int(review.draft_version or 0),
        has_draft=bool(review.has_draft),
        review_state_token=review.review_state_token,
        reviewed_diff_token=review.reviewed_diff_token,
        impact=review.impact,
        update_mode=review.update_mode,
        update_lock_reason=review.update_lock_reason,
        update_notices=review.update_notices,
        edited_fields=review.edited_fields,
        draft_action=f"/policies/process/jobs/{review.job_uuid}/review/draft",
        draft_discard_action=f"/policies/process/jobs/{review.job_uuid}/review/draft/discard",
        draft_notice=draft_notice,
        draft_notice_tone=draft_notice_tone,
        has_source_document=review.has_source_document,
        document_href=review.document_href,
        pdfjs_available=pdfjs_available(),
        is_endorsement=review.is_endorsement,
        endorsement_fields=tuple(
            ProcessPoliciesReviewFieldView(
                label=field.label,
                value=field.value,
                confidence="—",
            )
            for field in review.endorsement_fields
        ),
        unknown_fields=tuple(
            ProcessPoliciesReviewFieldView(
                label=field.label,
                value=field.value,
                confidence="—",
            )
            for field in review.unknown_fields
        ),
        low_confidence_count=review.low_confidence_count,
        medium_confidence_count=review.medium_confidence_count,
        confidence_filter=review.confidence_filter,
        confidence_filter_href=f"/policies/process/jobs/{review.job_uuid}/review?confidence=low",
        confidence_filter_clear_href=f"/policies/process/jobs/{review.job_uuid}/review",
        duplicate_outcome_label=(
            duplicate.outcome_label if duplicate and duplicate.outcome_label else ""
        ),
        create_new_allowed=bool(duplicate.create_new_allowed) if duplicate else True,
        is_noop_match=bool(duplicate.is_noop) if duplicate else False,
        existing_policy_number=(duplicate.existing_policy_number if duplicate else ""),
        selected_duplicate_action=selected_action,
        customer_match=customer_view,
        diff_rows=tuple(
            ProcessPoliciesReviewDiffRowView(
                field=row.field,
                label=row.label,
                database_value=row.database_value,
                extracted_value=row.extracted_value,
                edited_value=row.edited_value,
                change_kind=row.change_kind,
            )
            for row in review.diff_rows
        ),
        related_policies=tuple(
            ProcessPoliciesReviewRelatedPolicyView(
                policy_id=item.policy_id,
                policy_number=item.policy_number,
                insured_name=item.insured_name,
                carrier_name=item.carrier_name,
                relationship_type=item.relationship_type,
                relationship_label=item.relationship_label,
                score_percent=item.score_percent,
                detail_href=f"/database/policies/{item.policy_id}",
            )
            for item in review.related_policies
        ),
        has_existing_policy=bool(duplicate.has_existing_policy) if duplicate else False,
        gl_details=gl_details_view,
        hide_empty_auto_schedules=bool(review.hide_empty_auto_schedules),
    )


@dataclass(frozen=True)
class ProcessPoliciesManualEntryFieldView:
    name: str
    label: str
    input_type: str
    value: str
    error: str


@dataclass(frozen=True)
class ProcessPoliciesManualEntryView:
    fields: tuple[ProcessPoliciesManualEntryFieldView, ...]
    policy_type: str
    policy_type_options: tuple[str, ...]
    classification_confidence: str
    confidence_options: tuple[str, ...]
    action: str
    error: str
    back_href: str = "/policies/process"


def present_process_policies_manual_entry(
    *,
    values: dict[str, str] | None = None,
    field_errors: dict[str, str] | None = None,
    error: str = "",
) -> ProcessPoliciesManualEntryView:
    submitted = values or {}
    errors = field_errors or {}
    return ProcessPoliciesManualEntryView(
        fields=tuple(
            ProcessPoliciesManualEntryFieldView(
                name=name,
                label=label,
                input_type=input_type,
                value=str(submitted.get(name) or ""),
                error=str(errors.get(name) or ""),
            )
            for name, label, input_type in MANUAL_ENTRY_TEXT_FIELDS
        ),
        policy_type=str(submitted.get("policy_type") or "commercial_auto"),
        policy_type_options=MANUAL_ENTRY_POLICY_TYPES,
        classification_confidence=str(submitted.get("classification_confidence") or "high"),
        confidence_options=MANUAL_ENTRY_CONFIDENCE_LEVELS,
        action="/policies/process/manual",
        error=error,
    )
