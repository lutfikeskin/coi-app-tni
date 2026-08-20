"""Decision/completion display models for Process Policies queue and job status."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from core.application.dto.operations import ExtractionJobDetail, JobStatus


@dataclass(frozen=True)
class ProcessPoliciesReviewDiffRowView:
    field: str
    label: str
    database_value: str
    extracted_value: str
    edited_value: str
    change_kind: str


@dataclass(frozen=True)
class ProcessPoliciesDecisionView:
    """Post-extraction save/review affordances for one job (queue or job page)."""

    job_uuid: str
    review_href: str | None
    decision_available: bool = False
    can_save_extracted: bool = False
    save_action: str = ""
    save_idempotency_key: str = ""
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


def present_process_policies_decision(
    detail: ExtractionJobDetail,
    *,
    review=None,
) -> ProcessPoliciesDecisionView:
    """Format save/review decision fields from a job detail and optional review read."""
    snapshot = detail.snapshot
    status = snapshot.status
    disposed = bool(review is not None and review.review_disposition)
    review_available = bool(review is not None and review.available)
    # Dead snapshots stay on the queue until skipped. Do not send the operator
    # into a review page that can only say "re-upload".
    review_href = (
        f"/policies/process/jobs/{snapshot.job_id}/review"
        if status == JobStatus.SUCCEEDED and review_available and not disposed
        else None
    )
    duplicate = review.duplicate if review is not None else None
    has_existing_policy = bool(duplicate and duplicate.has_existing_policy)
    is_noop_match = bool(duplicate and duplicate.is_noop)
    if review is not None and review.unavailable_reason:
        unavailable_reason = review.unavailable_reason
    elif status == JobStatus.SUCCEEDED and not review_available and not disposed:
        unavailable_reason = (
            "The review snapshot could not be loaded. Re-upload the PDF to retry."
        )
    else:
        unavailable_reason = ""
    return ProcessPoliciesDecisionView(
        job_uuid=str(snapshot.job_id),
        review_href=review_href,
        decision_available=bool(
            review is not None and review.available and not review.review_disposition
        ),
        can_save_extracted=bool(review is not None and review.can_save),
        save_action=f"/policies/process/jobs/{snapshot.job_id}/save",
        save_idempotency_key=(
            (review.save_idempotency_key or str(uuid4())) if review is not None else ""
        ),
        has_existing_policy=has_existing_policy,
        requires_update_confirmation=bool(
            review is not None
            and has_existing_policy
            and not is_noop_match
            and review.can_save
        ),
        is_noop_match=is_noop_match,
        completion_message=(
            "Extraction is complete. Save the extracted policy now or review it first."
            if review is not None and review.can_save
            else "Extraction is complete, but this document cannot be saved directly."
        ),
        completion_warning=(
            "This policy already exists in the database. Saving will update the existing record."
            if review is not None and has_existing_policy and not is_noop_match
            else (
                "This extraction exactly matches the policy already in the database. Saving will acknowledge the match without changing policy history."
                if review is not None and is_noop_match
                else ""
            )
        ),
        unavailable_reason=unavailable_reason,
        can_remove=bool(
            status == JobStatus.SUCCEEDED and not review_available and not disposed
        ),
        skip_action=f"/policies/process/jobs/{snapshot.job_id}/skip",
        skip_idempotency_key=(
            (review.skip_idempotency_key or str(uuid4())) if review is not None else str(uuid4())
        ),
        diff_rows=tuple(
            ProcessPoliciesReviewDiffRowView(
                field=row.field,
                label=row.label,
                database_value=row.database_value,
                extracted_value=row.extracted_value,
                edited_value=row.edited_value,
                change_kind=row.change_kind,
            )
            for row in (review.diff_rows if review is not None else ())
            if row.change_kind != "unchanged"
        ),
    )
