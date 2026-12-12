"""Cargo coverages. Tagged with the auto line of business, as today."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

CARGO_LEGAL_LIAB = CoverageDefinition(
    code="CARGO_LEGAL_LIAB",
    family=CoverageFamily.CARGO,
    display_name="Motor Truck Cargo",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=30,
    prompt_aliases=(
        "motor truck cargo",
        "cargo legal liability",
        "cargo",
    ),
    audit_patterns=(r"\b(motor\s+truck\s+cargo|cargo\s+legal\s+liability|cargo\s+coverage)\b",),
    requires_limit=True,
    legacy_vocabulary_index=22,
    normalization_aliases=("motor truck cargo",),
    legacy_alias_index=13,
)
CARGO_REEFER = CoverageDefinition(
    code="CARGO_REEFER",
    family=CoverageFamily.CARGO,
    display_name="Reefer Breakdown",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=31,
    prompt_aliases=(
        "reefer breakdown",
        "refrigeration breakdown",
        "reefer",
    ),
    audit_patterns=(r"\b(reefer\s+breakdown|refrigeration\s+breakdown|reefer\s+coverage)\b",),
    requires_limit=False,
    legacy_vocabulary_index=23,
    normalization_aliases=(
        "reefer breakdown",
        "refrigeration breakdown",
    ),
    legacy_alias_index=14,
)

DEFINITIONS = (
    CARGO_LEGAL_LIAB,
    CARGO_REEFER,
)
