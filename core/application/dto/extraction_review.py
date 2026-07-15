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
