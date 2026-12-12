"""Presenters for the evaluation-corpus authoring admin page."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

from core.application.dto.extraction_review import ExtractionReviewRead
from core.application.dto.operations import ExtractionJobDetail, JobStatus
from core.application.evaluation_corpus import (
    CORPUS_UPLOAD_MAX_FILES,
    corpus_product_types,
    extractable_document_types,
)
from core.application.pdf_upload import DEFAULT_MAX_PDF_PAGES
from policyextract.taxonomy import DOCUMENT_TYPES


@dataclass(frozen=True)
class CorpusOption:
    value: str
    label: str
    selected: bool = False


@dataclass(frozen=True)
class CorpusQueueRow:
    job_uuid: str
    filename: str
    status: str
    status_label: str
    href: str
    document_type: str
    policy_type: str
    carrier: str
    ready: bool


@dataclass(frozen=True)
class CorpusJobView:
    job_uuid: str
    filename: str
    status: str
    status_label: str
    poll: bool
    back_href: str
    error_message: str
    policy_type: str
    document_type: str
    carrier: str
    tier: str
    compare_mode: str
    golden_version: str


@dataclass(frozen=True)
class CorpusIntakeView:
    enabled: bool
    note: str
    idempotency_key: str
    max_files: int
    max_bytes: int
    max_bytes_label: str
    poll: bool
    status_href: str
    product_options: tuple[CorpusOption, ...]
    document_options: tuple[CorpusOption, ...]
    tier_options: tuple[CorpusOption, ...]
    compare_options: tuple[CorpusOption, ...]
    scanned_options: tuple[CorpusOption, ...]
    queue: tuple[CorpusQueueRow, ...]
    max_pages: int = DEFAULT_MAX_PDF_PAGES


def _status_label(detail: ExtractionJobDetail) -> tuple[str, str]:
    status = detail.snapshot.status
    if status == JobStatus.QUEUED:
        return "queued", "Queued"
    if status in {JobStatus.RUNNING, JobStatus.CANCELLING}:
        return "processing", "Processing"
    if status == JobStatus.SUCCEEDED:
        if detail.snapshot.result_summary.get("corpus_saved"):
            return "saved", "Saved"
        return "ready", "Ready"
    if status == JobStatus.FAILED:
        return "failed", "Failed"
    if status == JobStatus.CANCELLED:
        return "cancelled", "Cancelled"
    return status.value, status.value.replace("_", " ").title()


def present_corpus_intake(
    *,
    enabled: bool,
    private_root_available: bool,
    max_bytes: int,
    jobs: list[ExtractionJobDetail] | tuple[ExtractionJobDetail, ...] = (),
    selected_policy_type: str = "commercial_auto",
    selected_document_type: str = "declarations_page",
    selected_tier: str = "private",
    selected_compare_mode: str = "structured",
    selected_scanned: str = "false",
) -> CorpusIntakeView:
    max_bytes_label = f"{max_bytes // (1024 * 1024)} MiB"
    available = enabled and private_root_available
    note = (
        "Group PDFs with the same product, document type and carrier. Saved cases stay in the private holdout folder."
        if available
        else (
            "Private corpus upload is unavailable until "
            "EXTRACTION_PRIVATE_ACCURACY_ROOT is configured."
            if enabled
            else "Durable extraction jobs are disabled on this server."
        )
    )
    queue = []
    for detail in jobs:
        status, label = _status_label(detail)
        corpus = dict(detail.corpus or {})
        queue.append(
            CorpusQueueRow(
                job_uuid=str(detail.snapshot.job_id),
                filename=detail.display_filename or "document.pdf",
                status=status,
                status_label=label,
                href=f"/admin/evaluation-corpus/jobs/{detail.snapshot.job_id}",
                document_type=str(corpus.get("document_type") or ""),
                policy_type=str(corpus.get("policy_type") or ""),
                carrier=str(corpus.get("carrier") or ""),
                ready=status == "ready",
            )
        )
    return CorpusIntakeView(
        enabled=available,
        note=note,
        idempotency_key=str(uuid4()),
        max_files=CORPUS_UPLOAD_MAX_FILES,
        max_bytes=max_bytes,
        max_bytes_label=max_bytes_label,
        poll=any(row.status in {"queued", "processing"} for row in queue),
        status_href="/admin/evaluation-corpus/queue",
        product_options=tuple(
            CorpusOption(
                value=value,
                label=value.replace("_", " ").title(),
                selected=value == selected_policy_type,
            )
            for value in corpus_product_types()
        ),
        document_options=tuple(
            CorpusOption(
                value=value,
                label=str(DOCUMENT_TYPES[value]["display"]),
                selected=value == selected_document_type,
            )
            for value in extractable_document_types()
        ),
        tier_options=(CorpusOption("private", "Private holdout", selected_tier == "private"),),
        compare_options=(
            CorpusOption(
                "structured", "Structured coverages", selected_compare_mode == "structured"
            ),
            CorpusOption("flat", "Flat / COI summary", selected_compare_mode == "flat"),
        ),
        scanned_options=(
            CorpusOption("false", "Native / searchable", selected_scanned != "true"),
            CorpusOption("true", "Scanned", selected_scanned == "true"),
        ),
        queue=tuple(queue),
    )


def present_corpus_job(detail: ExtractionJobDetail) -> CorpusJobView:
    status, label = _status_label(detail)
    corpus = dict(detail.corpus or {})
    return CorpusJobView(
        job_uuid=str(detail.snapshot.job_id),
        filename=detail.display_filename or "document.pdf",
        status=status,
        status_label=label,
        poll=status in {"queued", "processing"},
        back_href="/admin/evaluation-corpus",
        error_message=detail.snapshot.safe_error_message or "",
        policy_type=str(corpus.get("policy_type") or ""),
        document_type=str(corpus.get("document_type") or ""),
        carrier=str(corpus.get("carrier") or ""),
        tier=str(corpus.get("tier") or ""),
        compare_mode=str(corpus.get("compare_mode") or ""),
        golden_version=str(detail.snapshot.result_summary.get("corpus_golden_sha256") or ""),
    )


@dataclass(frozen=True)
class CorpusDiffRow:
    field: str
    status: str
    expected: str
    actual: str
    message: str


@dataclass(frozen=True)
class CorpusJsonPanes:
    extracted_json: str
    expected_json: str
    diff_rows: tuple[CorpusDiffRow, ...]
    mismatch_count: int
    outcome: str
    extracted_fields: tuple[tuple[str, str], ...]
    changes: tuple[tuple[str, str, str], ...]


# Form field sets have no display order. Show identifiers before limits and details.
_FIELD_ORDER = {
    name: index
    for index, name in enumerate(
        (
            "coverage_code",
            "vehicle_vin",
            "year",
            "make",
            "model",
            "vin",
            "full_name",
            "license_number",
            "name",
            "interest_type",
        )
    )
}


def _display_fields(payload):
    """Compare the fields the reviewer can edit, apart from model diagnostics."""
    from core.application.extraction_review import (
        REVIEW_POLICY_OVERRIDE_FIELDS,
        coverage_drafts_from_payload,
        driver_drafts_from_payload,
        interest_drafts_from_payload,
        vehicle_drafts_from_payload,
    )

    policy = payload.get("policy") or {}
    fields = {}
    for key, label, _ in REVIEW_POLICY_OVERRIDE_FIELDS:
        value = policy.get(key)
        if key == "naic_number" and not value:
            value = policy.get("naic")
        if value is not None and str(value).strip():
            fields[label] = str(value).strip()
    for title, rows in (
        ("Coverage", coverage_drafts_from_payload(payload.get("coverages"))),
        ("Vehicle", vehicle_drafts_from_payload(payload.get("vehicles"))),
        ("Driver", driver_drafts_from_payload(payload.get("drivers"))),
        (
            "Interest",
            interest_drafts_from_payload(
                payload.get("additional_interests") or payload.get("interests")
            ),
        ),
    ):
        for index, row in enumerate(rows, 1):
            for name in sorted(row, key=lambda key: (_FIELD_ORDER.get(key, 99), key)):
                if row[name]:
                    label = name.replace("_", " ").replace("vin", "VIN")
                    fields[f"{title} {index} · {label}"] = row[name]
    return fields


def _fmt_json_value(value) -> str:
    if value is None:
        return "—"
    text = str(value).strip()
    return text or "—"


def present_corpus_json_panes(
    *,
    extracted: Mapping[str, object],
    expected: Mapping[str, object],
    carrier: str,
) -> CorpusJsonPanes:
    import json

    from core.application.evaluation_corpus import (
        build_extracted_payload,
        compare_corpus_payloads,
    )
    from core.application.extraction_review import sanitize_extraction_payload

    extracted_payload = build_extracted_payload(sanitize_extraction_payload(extracted))
    expected_payload = dict(expected)
    comparison = compare_corpus_payloads(extracted_payload, expected_payload, carrier=carrier)
    rows = tuple(
        CorpusDiffRow(
            field=check.field,
            status=check.status,
            expected=_fmt_json_value(check.expected),
            actual=_fmt_json_value(check.actual),
            message=check.message or "",
        )
        for check in comparison.checks
    )
    before, after = _display_fields(extracted_payload), _display_fields(expected_payload)
    return CorpusJsonPanes(
        outcome=str((expected_payload.get("_meta") or {}).get("expected_disposition") or ""),
        extracted_fields=tuple(before.items()),
        changes=tuple(
            (label, before.get(label, "—"), after.get(label, "—"))
            for label in (before | after)
            if before.get(label) != after.get(label)
        ),
        extracted_json=json.dumps(extracted_payload, indent=2, default=str, sort_keys=True),
        expected_json=json.dumps(expected_payload, indent=2, default=str, sort_keys=True),
        diff_rows=rows,
        mismatch_count=sum(1 for row in rows if row.status != "correct"),
    )


def present_corpus_review(review: ExtractionReviewRead):
    from web.presenters.process_policies import present_process_policies_review

    return present_process_policies_review(review)
