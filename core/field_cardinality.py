"""Minimal field cardinality ontology for candidate resolution.

COLLECTION fields may legitimately hold multiple distinct normalized values.
SCALAR fields treat multiple distinct valid values as a conflict.
"""

from __future__ import annotations

from enum import Enum

from core.document_intelligence_contracts import FieldCandidate, FieldResolution


class FieldCardinality(str, Enum):
    SCALAR = "scalar"
    COLLECTION = "collection"


# Explicit registry only (D-M07RA-2). Unknown field_name → SCALAR.
_COLLECTION_FIELDS: frozenset[str] = frozenset(
    {
        "vehicles[].vin",
        "endorsement.endorsement_form_number",
    }
)


def cardinality_for_field(field_name: str) -> FieldCardinality:
    """Return COLLECTION for registered multi-value fields; else SCALAR."""

    if field_name in _COLLECTION_FIELDS:
        return FieldCardinality.COLLECTION
    return FieldCardinality.SCALAR


def resolve_distinct_normalized(
    field_name: str,
    by_normalized: dict[str, FieldCandidate],
) -> FieldResolution:
    """Cardinality-aware resolution over distinct normalized keys.

    0 keys → selected=None, reason_code="no_valid_candidates"
    1 key  → selected=that candidate, reason_code="single_normalized_value"
    N>1 + COLLECTION → selected=None, reason_code="resolution.multiple_expected"
    N>1 + SCALAR     → selected=None, reason_code="resolution.conflicting_scalar"

    Do not auto-pick first/last. Do not invent values.
    """

    if not by_normalized:
        return FieldResolution(
            field_name=field_name,
            selected=None,
            reason_code="no_valid_candidates",
        )
    if len(by_normalized) == 1:
        return FieldResolution(
            field_name=field_name,
            selected=next(iter(by_normalized.values())),
            reason_code="single_normalized_value",
        )
    if cardinality_for_field(field_name) is FieldCardinality.COLLECTION:
        return FieldResolution(
            field_name=field_name,
            selected=None,
            reason_code="resolution.multiple_expected",
        )
    return FieldResolution(
        field_name=field_name,
        selected=None,
        reason_code="resolution.conflicting_scalar",
    )
