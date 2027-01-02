"""Decision/completion display models for Process Policies queue and job status."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import uuid4

from core.application.dto.operations import ExtractionJobDetail, JobStatus
from core.application.extraction_jobs import compute_review_state_token
from policyextract.validation import derive_system_review_disposition, system_review_from_summary

DEFAULT_SYSTEM_REASON_LABEL = "Review the extracted details against the source PDF."

# Static, display-safe operator copy for every system and validation reason code.
# Never interpolate document values, identifiers, or raw provider text here.
SYSTEM_REASON_LABELS: dict[str, str] = {
    # System reason codes
    "NON_EXTRACTABLE": "No usable policy information could be extracted from this document.",
    "VALIDATION_METADATA_UNAVAILABLE": (
        "Automatic validation details are unavailable; review the extracted fields against the PDF."
    ),
    "VALIDATION_METADATA_MALFORMED": (
        "Automatic validation details could not be verified; review the extracted fields against the PDF."
    ),
    # Core validation codes
    "MISSING_POLICY_NUMBER": "Policy number is missing.",
    "INVALID_DATE_RANGE": "Effective date must be earlier than expiration date.",
    "INVALID_VIN": "One or more vehicle VINs are invalid.",
    "INVALID_NAIC": "NAIC number must be a valid 5-digit code.",
    "INVALID_COVERAGE_CODE": "An extracted coverage code is missing or unrecognized.",
    "DISALLOWED_COVERAGE_CODE": "An extracted coverage is not supported for this policy type.",
    "COVERAGE_FAMILY_MISMATCH": (
        "An extracted coverage category does not match the coverage definition."
    ),
    "LIMIT_STRUCTURE_MISMATCH": (
        "An extracted coverage limit format does not match the coverage definition."
    ),
    "DISALLOWED_LIMIT_KEY": "An extracted coverage includes an unsupported limit field.",
    "INVALID_LIMIT": "One or more coverage limits are invalid.",
    "INVALID_DEDUCTIBLE": "One or more coverage deductibles are missing or invalid.",
    "BROKEN_VEHICLE_REFERENCE": (
        "A coverage references a vehicle VIN not found in the vehicle list."
    ),
    "DUPLICATE_VIN": "A vehicle VIN appears more than once.",
    "DUPLICATE_COVERAGE_IDENTITY": "Duplicate coverage rows were extracted.",
    "PRODUCT_MISMATCH": "Selected policy type disagrees with the detected document type.",
    # Shared extended validation codes & Phase 2 shared reason-code contract
    "VEHICLE_ASSIGNMENT_REQUIRED": "Assign each vehicle-specific coverage to a vehicle.",
    "MISSING_CARRIER_NAME": "Insurance carrier name is missing.",
    "MISSING_EFFECTIVE_DATE": "Policy effective date is missing.",
    "MISSING_EXPIRATION_DATE": "Policy expiration date is missing.",
    "MISSING_INSURED_NAME": "Named insured is missing.",
    "INVALID_DATE_FORMAT": (
        "One or more policy dates could not be parsed as valid calendar dates."
    ),
    "AMBIGUOUS_DOCUMENT_TYPE": (
        "Document type could not be confirmed as a bound policy; verify before saving."
    ),
    "OUTPUT_TRUNCATED": (
        "Extraction output was cut off before completion; verify all policy details."
    ),
    "PROVIDER_REFUSED": "The extraction provider could not process this document.",
    "PROVIDER_FINISH_REASON_UNEXPECTED": (
        "Extraction finished with an unexpected status; verify all policy details."
    ),
    "VERIFICATION_INCOMPLETE": (
        "Secondary verification checks did not complete; review coverages and limits carefully."
    ),
    "MALFORMED_EXTRACTION_ROW": (
        "One or more malformed extracted rows were skipped; verify vehicles, drivers, and coverages."
    ),
    "CONFLICTING_LIABILITY_LIMITS": (
        "Conflicting liability limits were extracted; verify the liability limit against the PDF."
    ),
    "CLASSIFIER_DISAGREEMENT": (
        "Document classification conflicted with document signals; verify the document type."
    ),
    "MULTIPLE_POLICIES_DETECTED": (
        "Evidence of multiple policies was found in this document; verify which policy is being saved."
    ),
    "UNMAPPED_REJECTION_REASON": (
        "An extracted coverage row was dropped for an unrecognized reason; verify coverages against the PDF."
    ),
    "EMPTY_COVERAGES": (
        "No coverages were extracted from the declarations document; verify coverages against the PDF."
    ),
    "VIN_CHECK_DIGIT_MISMATCH": (
        "One or more 17-character vehicle VINs failed the ISO 3779 check-digit check; verify against the PDF."
    ),
    "SYNTHETIC_VIN": (
        "One or more vehicle VINs appear to be synthetic placeholder values; verify against the PDF."
    ),
    "INVALID_LIMIT_ORDER": (
        "Extracted coverage limits are inverted (e.g., per-person exceeds per-accident or aggregate is below occurrence); verify against the PDF."
    ),
    "UNGROUNDED_CRITICAL_FIELD": (
        "One or more critical policy fields could not be matched in the PDF text; verify against the PDF."
    ),
    "COVERAGE_SIGNAL_OMISSION": (
        "Document text mentions a coverage or limit that was not captured in the extracted coverages; verify against the PDF."
    ),
    "PREMIUM_ANOMALY": (
        "Extracted policy premium is outside the expected per-vehicle range; verify against the PDF."
    ),
    "SCANNED_DOCUMENT_UNGROUNDED": (
        "Document has no usable native text layer for automatic grounding; review all extracted fields against the PDF."
    ),
    "TRUNCATED_PACKET_REVIEW": (
        "This PDF exceeded the automatic page budget; omitted pages were excluded and must be reviewed against the full PDF."
    ),
    # General Liability product validation codes
    "MISSING_GL_OCCURRENCE": (
        "General Liability coverages are missing an Each Occurrence limit; verify against the PDF."
    ),
    "MISSING_GL_AGGREGATE": (
        "General Liability coverages are missing a General Aggregate limit; verify against the PDF."
    ),
    "CLAIMS_MADE_MISSING_RETRO_DATE": (
        "Claims-made General Liability policy is missing a retroactive date; verify against the PDF."
    ),
    "INVALID_GL_SUBLIMIT_ORDER": (
        "General Liability sub-limits conflict with the Each Occurrence limit; verify against the PDF."
    ),
    "UNEXPECTED_VEHICLE_SCHEDULE": (
        "Standalone General Liability extraction includes vehicles; verify whether this is a package or auto policy."
    ),
    "AMBIGUOUS_GL_TRIGGER": (
        "General Liability coverage trigger (Occurrence vs Claims-Made) is missing or unclear; verify against the PDF."
    ),
}


def format_system_reason_labels(reason_codes: Iterable[str]) -> tuple[str, ...]:
    """Map deterministic reason codes to static, human-readable operator labels."""
    labels: list[str] = []
    seen: set[str] = set()
    for code in reason_codes:
        label = SYSTEM_REASON_LABELS.get(str(code), DEFAULT_SYSTEM_REASON_LABEL)
        if label not in seen:
            seen.add(label)
            labels.append(label)
    return tuple(labels)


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
    # Deterministic system review authority; never model confidence.
    system_review_disposition: str = "REVIEW"
    system_review_priority: int = 2
    system_reason_codes: tuple[str, ...] = ()
    system_reason_labels: tuple[str, ...] = ()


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
    destructive = bool(review and has_existing_policy and review.impact.destructive)
    if review is not None and review.unavailable_reason:
        unavailable_reason = review.unavailable_reason
    elif status == JobStatus.SUCCEEDED and not review_available and not disposed:
        unavailable_reason = "The review snapshot could not be loaded. Re-upload the PDF to retry."
    else:
        unavailable_reason = ""
    system_reason_labels = format_system_reason_labels(system_reason_codes)
    if unavailable_reason:
        completion_warning = ""
    elif system_review_disposition != "PASS":
        completion_warning = " ".join(system_reason_labels) or DEFAULT_SYSTEM_REASON_LABEL
    elif destructive:
        completion_warning = "Review removals or lower coverage limits before updating this policy."
    elif review is not None and has_existing_policy and review.update_lock_reason:
        completion_warning = review.update_lock_reason
    elif review is not None and has_existing_policy and not is_noop_match:
        completion_warning = (
            "This policy already exists in the database. Saving will update the existing record."
        )
    elif review is not None and is_noop_match:
        completion_warning = (
            "This extraction exactly matches the policy already in the database. "
            "Saving will acknowledge the match without changing policy history."
        )
    else:
        completion_warning = ""
    if review is not None:
        draft_version = max(0, int(review.draft_version or 0))
    else:
        try:
            draft_version = max(0, int(snapshot.result_summary.get("review_draft_version") or 0))
        except (TypeError, ValueError):
            draft_version = 0
    fast_save_state_token = (
        review.review_state_token
        if review is not None and review.review_state_token
        else compute_review_state_token(snapshot.result_summary)
    )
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
            and not review.has_draft
            and not destructive
            and system_review_disposition == "PASS"
            and not review.rejected_coverages
        ),
        save_action=f"/policies/process/jobs/{snapshot.job_id}/save",
        save_idempotency_key=(
            (review.save_idempotency_key or str(uuid4())) if review is not None else ""
        ),
        draft_version=draft_version,
        fast_save_state_token=fast_save_state_token,
        has_existing_policy=has_existing_policy,
        requires_update_confirmation=bool(destructive and review.can_save),
        is_noop_match=is_noop_match,
        completion_message=(
            "Extraction passed deterministic checks. Save the extracted policy now or review it first."
            if review is not None
            and review.can_save
            and not review.has_draft
            and not destructive
            and system_review_disposition == "PASS"
            else "Continue reviewing your saved draft."
            if review is not None and review.has_draft
            else "Extraction requires review before saving."
        ),
        completion_warning=completion_warning,
        unavailable_reason=unavailable_reason,
        system_review_disposition=system_review_disposition,
        system_review_priority=system_review_priority,
        system_reason_codes=tuple(system_reason_codes),
        system_reason_labels=system_reason_labels,
        can_remove=bool(status == JobStatus.SUCCEEDED and not review_available and not disposed),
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
