"""Decision/completion display models for Process Policies queue and job status."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from core.application.dto.operations import ExtractionJobDetail, JobStatus
from modules.extraction.validation import (
    derive_system_review_disposition,
    system_review_from_summary,
)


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
    # Deterministic system review authority; never model confidence.
    system_review_disposition: str = "REVIEW"
    system_review_priority: int = 2
    system_reason_codes: tuple[str, ...] = ()


def present_process_policies_decision(
    detail: ExtractionJobDetail,
    *,
    review=None,
) -> ProcessPoliciesDecisionView:
    """Format save/review decision fields from a job detail and optional review read."""
    snapshot = detail.snapshot
    status = snapshot.status
    disposed = bool(
        snapshot.result_summary.get("review_disposition")
        or (review is not None and review.review_disposition)
    )
    review_available = bool(review is not None and review.available)
    stored_system_review = system_review_from_summary(snapshot.result_summary)
    if review is not None:
        system_review_disposition = review.system_review_disposition
        system_review_priority = review.system_review_priority
        system_reason_codes = review.system_reason_codes
    elif stored_system_review is not None:
        system_review_disposition = stored_system_review.disposition
        system_review_priority = stored_system_review.priority
        system_reason_codes = stored_system_review.reason_codes
    else:
        fallback = derive_system_review_disposition(None, None)
        system_review_disposition = fallback.disposition
        system_review_priority = fallback.priority
        system_reason_codes = fallback.reason_codes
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
    if unavailable_reason:
        completion_warning = ""
    elif system_review_disposition != "PASS":
        reason_label = ", ".join(system_reason_codes) or "SYSTEM_REVIEW_REQUIRED"
        completion_warning = (
            f"System disposition: {system_review_disposition}. "
            f"Reason codes: {reason_label}."
        )
    elif review is not None and has_existing_policy and not is_noop_match:
        completion_warning = (
            "This policy already exists in the database. "
            "Saving will update the existing record."
        )
    elif review is not None and is_noop_match:
        completion_warning = (
            "This extraction exactly matches the policy already in the database. "
            "Saving will acknowledge the match without changing policy history."
        )
    else:
        completion_warning = ""
    return ProcessPoliciesDecisionView(
        job_uuid=str(snapshot.job_id),
        review_href=review_href,
        decision_available=bool(
            review is not None and review.available and not review.review_disposition
        ),
        # Queue direct-save is deliberately PASS-only.  Review save remains
        # available on the review page for all extractable dispositions.
        can_save_extracted=bool(
            review is not None
            and review.can_save
            and system_review_disposition == "PASS"
        ),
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
            "Extraction passed deterministic checks. Save the extracted policy now or review it first."
            if review is not None
            and review.can_save
            and system_review_disposition == "PASS"
            else "Extraction requires review before saving."
        ),
        completion_warning=completion_warning,
        unavailable_reason=unavailable_reason,
        system_review_disposition=system_review_disposition,
        system_review_priority=system_review_priority,
        system_reason_codes=tuple(system_reason_codes),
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
