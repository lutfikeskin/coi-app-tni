"""Coverages in the legacy ``other`` family."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

MI_PPI = CoverageDefinition(
    code="MI_PPI",
    family=CoverageFamily.OTHER,
    display_name="Michigan Property Protection Insurance (PPI)",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=6,
    prompt_aliases=(
        "michigan ppi",
        "property protection",
    ),
    audit_patterns=(r"\b(property\s+protection(?:\s+insurance)?|mi\s*ppi)\b",),
    requires_limit=True,
    legacy_vocabulary_index=4,
    normalization_aliases=(
        "michigan ppi",
        "mi ppi",
        "property protection",
        "property protection insurance",
        "ppi",
    ),
    legacy_alias_index=7,
)

DEFINITIONS = (MI_PPI,)
