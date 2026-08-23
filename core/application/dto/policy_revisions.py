"""Detached read models for immutable policy revisions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any, Mapping


@dataclass(frozen=True)
class PolicyRevisionDetail:
    """Detached view of one immutable canonical policy revision."""

    id: int
    tenant_id: int
    policy_term_id: int
    revision_number: int
    previous_revision_id: int | None
    snapshot_schema_version: str
    canonical_snapshot: Mapping[str, Any]
    content_hash: str
    change_kind: str
    effective_at: datetime | None
    recorded_at: datetime
    source_kind: str
    source_system: str | None
    source_occurred_at: str | None
    actor_user_id: int | None
    source_correlation_id: str | None
    # M4 provenance (None for revisions created before this milestone or for
    # sources without durable document/run identifiers).
    source_document_id: int | None = None
    source_extraction_run_id: int | None = None
    changed_paths: tuple[str, ...] = ()
    change_summary: Mapping[str, Any] = field(
        default_factory=lambda: MappingProxyType({})
    )
