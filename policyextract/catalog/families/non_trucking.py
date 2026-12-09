"""Non-trucking, bobtail and unladen liability, kept apart from primary auto liability."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

NTL = CoverageDefinition(
    code="NTL",
    family=CoverageFamily.NON_TRUCKING_LIABILITY,
    display_name="Non-Trucking Liability",
    shape=shapes.NON_TRUCKING_OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=0,
    prompt_aliases=(
        "non-trucking liability",
        "non-truck liability",
        "ntl",
        "non-trucking auto liability",
    ),
    audit_patterns=(r"\b(non[- ]?truck(?:ing)?(?:\s+auto)?\s+liability|ntl)\b",),
    requires_limit=True,
    legacy_vocabulary_index=1,
    normalization_aliases=(
        "non-truck liability",
        "non-trucking liability",
        "non trucking liability",
        "ntl",
        "non-trucking auto liability",
        "non trucking auto liability",
    ),
    legacy_alias_index=17,
)
BOBTAIL_LIAB = CoverageDefinition(
    code="BOBTAIL_LIAB",
    family=CoverageFamily.NON_TRUCKING_LIABILITY,
    display_name="Bobtail Liability",
    shape=shapes.NON_TRUCKING_OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=1,
    prompt_aliases=(
        "bobtail liability",
        "bobtail",
        "bobtail insurance",
    ),
    audit_patterns=(r"\b(bobtail(?:\s+(?:liability|insurance))?)\b",),
    requires_limit=True,
    legacy_vocabulary_index=2,
    normalization_aliases=(
        "bobtail",
        "bobtail liability",
        "bobtail insurance",
    ),
    legacy_alias_index=18,
)
UNLADEN_LIAB = CoverageDefinition(
    code="UNLADEN_LIAB",
    family=CoverageFamily.NON_TRUCKING_LIABILITY,
    display_name="Unladen Liability",
    shape=shapes.NON_TRUCKING_OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=2,
    prompt_aliases=(
        "unladen liability",
        "unladen",
        "unladen auto liability",
        "deadhead liability",
    ),
    audit_patterns=(r"\b(unladen(?:\s+(?:auto\s+)?liability)?|deadhead(?:\s+liability)?)\b",),
    requires_limit=True,
    legacy_vocabulary_index=3,
    normalization_aliases=(
        "unladen",
        "unladen liability",
        "unladen auto liability",
        "deadhead",
        "deadhead liability",
    ),
    legacy_alias_index=19,
)

DEFINITIONS = (
    NTL,
    BOBTAIL_LIAB,
    UNLADEN_LIAB,
)
