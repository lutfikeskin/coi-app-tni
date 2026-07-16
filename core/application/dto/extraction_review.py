"""Detached read-only extraction review snapshots for web Process Policies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping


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


TERMINAL_REVIEW_DISPOSITIONS = frozenset({"saved", "noop_acknowledged", "discarded"})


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
