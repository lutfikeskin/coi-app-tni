"""Medical payments and personal injury protection (two family values)."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

MED_PAY = CoverageDefinition(
    code="MED_PAY",
    family=CoverageFamily.MEDICAL_PAYMENTS,
    display_name="Medical Payments",
    shape=shapes.SPLIT_PER_PERSON,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=23,
    prompt_aliases=(
        "medical payments",
        "med pay",
    ),
    audit_patterns=(r"\b(medical\s+payments?|med\s*pay)\b",),
    requires_limit=False,
    legacy_vocabulary_index=20,
    normalization_aliases=(
        "medical payments",
        "medical payments incl",
        "medical payments included",
        "med pay",
        "med pay incl",
        "med pay included",
    ),
    legacy_alias_index=12,
)
PIP = CoverageDefinition(
    code="PIP",
    family=CoverageFamily.PIP,
    display_name="Personal Injury Protection",
    shape=shapes.CSL_OR_PER_PERSON,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=24,
    prompt_aliases=(
        "personal injury protection",
        "pip",
    ),
    audit_patterns=(r"\b(personal\s+injury\s+protection|pip)\b",),
    requires_limit=False,
    legacy_vocabulary_index=21,
)

DEFINITIONS = (
    MED_PAY,
    PIP,
)
