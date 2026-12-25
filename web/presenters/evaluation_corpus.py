"""Presenters for the evaluation-corpus authoring admin page."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

from core.application.dto.extraction_review import ExtractionReviewRead
from core.application.dto.operations import ExtractionJobDetail, JobStatus
from core.application.evaluation_corpus import (
    CORPUS_UPLOAD_MAX_FILES,
    GOLDEN_POLICY_FIELDS,
    compare_corpus_payloads,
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
        golden_version=str(detail.snapshot.result_summary.get("corpus_golden_sha256") or ""),
    )


@dataclass(frozen=True)
class CorpusDifference:
    field: str
    label: str
    pipeline: str
    critical: bool


@dataclass(frozen=True)
class CorpusComparison:
    outcome: str
    expected_outcome: str
    reasons: tuple[str, ...]
    differences: tuple[CorpusDifference, ...]
    matched_count: int
    pipeline_fields: tuple[tuple[str, str], ...]
    pipeline_json: str
    label_json: str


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
    """The pipeline's answer in reading order, apart from model diagnostics."""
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


def _check_label(field: str) -> str:
    """Turn a score field such as ``coverages.COMP.limits.per_person`` into words."""
    parts = [part for part in field.split(".") if part not in {"policy", "coverages", "limits"}]
    words = [part if part.isupper() else part.replace("_", " ") for part in parts]
    return " · ".join(words).replace("vin", "VIN")


def present_corpus_comparison(
    *, extracted: Mapping[str, object], label: Mapping[str, object], carrier: str
) -> CorpusComparison:
    from core.application.extraction_review import sanitize_extraction_payload
    from policyextract.validation import derive_system_review_from_payload

    payload = sanitize_extraction_payload(extracted)
    checks = compare_corpus_payloads(payload, label, carrier=carrier).checks
    review = derive_system_review_from_payload(extracted)
    return CorpusComparison(
        outcome=review.disposition,
        expected_outcome=str(label["_meta"]["expected_disposition"]),
        reasons=tuple(code.replace("_", " ").capitalize() for code in review.reason_codes),
        differences=tuple(
            CorpusDifference(
                field=_check_label(check.field),
                label=_fmt_json_value(check.expected),
                pipeline=_fmt_json_value(check.actual),
                critical=check.critical,
            )
            for check in checks
            if not check.matched
        ),
        matched_count=sum(check.matched for check in checks),
        pipeline_fields=tuple(_display_fields(payload).items()),
        pipeline_json=json.dumps(payload, indent=2, default=str, sort_keys=True),
        label_json=json.dumps(label, indent=2, default=str, sort_keys=True),
    )


@dataclass(frozen=True)
class CorpusReviewView:
    review: object
    policy_fields: tuple
    sections: Mapping[str, str]
    outcome: str
    labelled: bool


def present_corpus_review(review: ExtractionReviewRead, label: Mapping | None) -> CorpusReviewView:
    from web.presenters.process_policies import present_process_policies_review

    view = present_process_policies_review(review)
    fields = {field.name: field for field in view.editable_policy_fields}
    return CorpusReviewView(
        review=view,
        policy_fields=tuple(
            fields[name] for name, _label, _type in GOLDEN_POLICY_FIELDS if name in fields
        ),
        sections=dict((label or {}).get("sections") or {}),
        outcome=str((label or {}).get("expected_disposition") or ""),
        labelled=label is not None,
    )
