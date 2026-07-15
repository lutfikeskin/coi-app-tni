"""Display models for Process Policies extraction-run history and jobs."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode
from uuid import uuid4

from core.application.dto.common import PageResult
from core.application.dto.extraction_runs import ExtractionRunDetail, ExtractionRunSummary
from core.application.dto.operations import ExtractionJobDetail, JobStatus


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
    back_href: str
    poll: bool
    note: str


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
            "Upload one PDF to enqueue a durable extraction job. Review and save "
            "remain in Streamlit until a later migration increment."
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
            "Review, duplicate decisions, and policy save still run in the Streamlit "
            "Process Policies workspace. This page shows upload jobs and ExtractionRun history."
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
    return ProcessPoliciesJobView(
        job_uuid=str(snapshot.job_id),
        status=status.value,
        status_label=status.value.replace("_", " ").title(),
        attempt_count=snapshot.attempt_count,
        filename=detail.display_filename or "document.pdf",
        error_message=snapshot.safe_error_message or "",
        run_href=run_href,
        back_href="/policies/process",
        poll=status
        in {JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.CANCELLING},
        note=(
            "Extraction runs on a durable worker. Review and save remain in Streamlit."
        ),
    )
