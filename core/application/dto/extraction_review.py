"""Detached read-only extraction review snapshots for web Process Policies."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from core.collection_compare import UpdateImpact


@dataclass(frozen=True)
class ExtractionReviewField:
    label: str
    value: str
    confidence: str | None = None


@dataclass(frozen=True)
class ExtractionReviewEditableField:
    name: str
    label: str
    input_type: str
    value: str
    error: str = ""
    confidence: str | None = None
    evidence_page: int | None = None
    evidence_snippet: str = ""
    edited: bool = False
    extracted_value: str = ""


@dataclass(frozen=True)
class ExtractionReviewRow:
    cells: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractionReviewDuplicateSummary:
    status: str
    action: str
    existing_policy_id: int | None
    message: str
    change_count: int | None = None
    has_existing_policy: bool = False
    outcome_label: str = ""
    create_new_allowed: bool = True
    is_noop: bool = False
    existing_policy_number: str = ""


@dataclass(frozen=True)
class ExtractionReviewDiffRow:
    field: str
    label: str
    database_value: str
    extracted_value: str
    edited_value: str
    change_kind: str  # unchanged | changed | added | removed | reduced


@dataclass(frozen=True)
class ExtractionReviewCustomerMatch:
    confidence: str  # confirmed | suggested | none
    customer_id: int | None
    customer_name: str
    reason: str
    needs_confirm: bool = False
    confirmed_customer_id: int | None = None
    denied: bool = False
    commercial_owner_name: str = ""


@dataclass(frozen=True)
class ExtractionReviewRelatedPolicy:
    policy_id: int
    policy_number: str
    insured_name: str
    carrier_name: str
    relationship_type: str
    relationship_label: str
    score_percent: str


@dataclass(frozen=True)
class ExtractionReviewEditableRow:
    index: int
    values: Mapping[str, str] = field(default_factory=dict)
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractionReviewCollectionEditor:
    kind: str
    rows: tuple[ExtractionReviewEditableRow, ...] = ()
    collection_error: str = ""
    blocked_reason: str = ""
    enabled: bool = True


@dataclass(frozen=True)
class ExtractionReviewRejectedCoverage:
    coverage_code: str
    reason_code: str


@dataclass(frozen=True)
class ExtractionReviewGlClassification:
    class_code: str
    description: str
    premium_basis: str
    exposure: str
    location_number: str


@dataclass(frozen=True)
class ExtractionReviewGlDetails:
    coverage_trigger: str = ""
    retroactive_date: str = ""
    retroactive_date_input_type: str = "date"
    aggregate_applies_per: str = ""
    aggregate_applies_other_text: str = ""
    deductible_or_sir_type: str = ""
    deductible_or_sir_amount: str = ""
    deductible_or_sir_basis: str = ""
    additional_insured_ongoing_ops: bool = False
    additional_insured_completed_ops: bool = False
    primary_and_noncontributory: bool = False
    waiver_of_subrogation: bool = False
    per_project_aggregate: bool = False
    per_location_aggregate: bool = False
    form_numbers: str = ""
    classifications: tuple[ExtractionReviewGlClassification, ...] = ()
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractionReviewRead:
    """Display-safe review snapshot; never includes raw model text or PDF bytes."""

    job_uuid: str
    available: bool
    unavailable_reason: str | None
    display_filename: str
    extraction_run_id: int | None
    document_type: str
    policy_type: str
    extractable: bool | None
    classification_summary: str
    policy_fields: tuple[ExtractionReviewField, ...] = ()
    editable_policy_fields: tuple[ExtractionReviewEditableField, ...] = ()
    coverages: tuple[ExtractionReviewRow, ...] = ()
    vehicles: tuple[ExtractionReviewRow, ...] = ()
    drivers: tuple[ExtractionReviewRow, ...] = ()
    interests: tuple[ExtractionReviewRow, ...] = ()
    evidence_fields: tuple[ExtractionReviewField, ...] = ()
    repair_notes: tuple[str, ...] = ()
    duplicate: ExtractionReviewDuplicateSummary | None = None
    coverage_truncated: bool = False
    vehicle_truncated: bool = False
    driver_truncated: bool = False
    interest_truncated: bool = False
    review_disposition: str | None = None
    review_policy_id: int | None = None
    can_save: bool = False
    can_skip: bool = False
    save_idempotency_key: str = ""
    skip_idempotency_key: str = ""
    vehicle_editor: ExtractionReviewCollectionEditor | None = None
    driver_editor: ExtractionReviewCollectionEditor | None = None
    coverage_editor: ExtractionReviewCollectionEditor | None = None
    interest_editor: ExtractionReviewCollectionEditor | None = None
    draft_version: int = 0
    has_draft: bool = False
    review_state_token: str = ""
    reviewed_diff_token: str = ""
    impact: UpdateImpact = field(default_factory=UpdateImpact)
    update_mode: Literal["merge", "replace_schedules"] | None = None
    update_lock_reason: str = ""
    update_notices: tuple[str, ...] = ()
    edited_fields: tuple[str, ...] = ()
    has_source_document: bool = False
    document_href: str | None = None
    is_endorsement: bool = False
    endorsement_fields: tuple[ExtractionReviewField, ...] = ()
    unknown_fields: tuple[ExtractionReviewField, ...] = ()
    low_confidence_count: int = 0
    medium_confidence_count: int = 0
    confidence_filter: str = ""
    customer_match: ExtractionReviewCustomerMatch | None = None
    diff_rows: tuple[ExtractionReviewDiffRow, ...] = ()
    diff_count: int = 0
    related_policies: tuple[ExtractionReviewRelatedPolicy, ...] = ()
    selected_duplicate_action: str = ""
    legacy_limit_edits: dict[str, str] = field(default_factory=dict)
    # System review authority is separate from the terminal operator action
    # above.  These values are deterministic and safe for queue presentation.
    system_review_disposition: str = "REVIEW"
    system_review_priority: int = 2
    system_reason_codes: tuple[str, ...] = ()
    rejected_coverages: tuple[ExtractionReviewRejectedCoverage, ...] = ()
    gl_details: ExtractionReviewGlDetails | None = None
    hide_empty_auto_schedules: bool = False


TERMINAL_REVIEW_DISPOSITIONS = frozenset({"saved", "noop_acknowledged", "discarded"})

DUPLICATE_OUTCOME_LABELS = {
    "no_match": "No matching database record found",
    "exact_policy_match": "Exact match found",
    "exact_number_carrier_conflict": "Duplicate policy detected",
    "possible_related_policy": "Possible match found",
    "missing_policy_number": "Possible match found",
}

RELATIONSHIP_TYPE_LABELS = {
    "renewal": "Possible Renewal",
    "canceled_replaced": "Possible Replacement",
    "rewrite": "Possible Rewrite",
    "same_customer_new_policy": "Same Customer, New Policy",
}


@dataclass(frozen=True)
class ReviewDispositionResult:
    job_uuid: str
    disposition: str
    message: str
    policy_id: int | None = None
    created: bool = True
    success: bool = True


@dataclass(frozen=True)
class ReviewCollectionOverrides:
    """Normalized collection replacements for review save; None means leave unchanged."""

    vehicles: list[dict] | None = None
    drivers: list[dict] | None = None
    coverages: list[dict] | None = None
    interests: list[dict] | None = None
    vehicle_drafts: list[dict[str, str]] = field(default_factory=list)
    driver_drafts: list[dict[str, str]] = field(default_factory=list)
    coverage_drafts: list[dict[str, str]] = field(default_factory=list)
    interest_drafts: list[dict[str, str]] = field(default_factory=list)
    vehicle_errors: dict[int, dict[str, str]] = field(default_factory=dict)
    driver_errors: dict[int, dict[str, str]] = field(default_factory=dict)
    coverage_errors: dict[int, dict[str, str]] = field(default_factory=dict)
    interest_errors: dict[int, dict[str, str]] = field(default_factory=dict)
    collection_error: str | None = None

    @property
    def has_errors(self) -> bool:
        return bool(
            self.collection_error
            or self.vehicle_errors
            or self.driver_errors
            or self.coverage_errors
            or self.interest_errors
        )
