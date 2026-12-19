"""Uninsured and underinsured motorist coverages (two family values)."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

UM_BI = CoverageDefinition(
    code="UM_BI",
    family=CoverageFamily.UNINSURED_MOTORIST,
    display_name="Uninsured Motorist BI",
    shape=shapes.SPLIT_BI,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=7,
    normalization_aliases=("uninsured motorist bi",),
    legacy_alias_index=3,
)
UM_CSL = CoverageDefinition(
    code="UM_CSL",
    family=CoverageFamily.UNINSURED_MOTORIST,
    display_name="Uninsured Motorist CSL",
    shape=shapes.CSL,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=8,
    prompt_aliases=(
        "uninsured motorist",
        "um",
    ),
    audit_patterns=(
        r"\buninsured\s+motorists?(?:\s+bodily\s+injury)?\b",
        r"\bu\s*/\s*m\b|\bum\b",
    ),
    candidate_patterns=(
        (
            "csl_line",
            r"\buninsured\s+motorists?(?:\s+bodily\s+injury)?\b.*\bcombined\s+single\s+limit\b",
        ),
    ),
    requires_limit=True,
    legacy_vocabulary_index=14,
)
UM_PD = CoverageDefinition(
    code="UM_PD",
    family=CoverageFamily.UNINSURED_MOTORIST,
    display_name="Uninsured Motorist PD",
    shape=shapes.OCCURRENCE_OR_ACCIDENT,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=9,
    normalization_aliases=(
        "uninsured motorist pd",
        "uninsured motorist property damage",
        "um pd",
    ),
    legacy_alias_index=4,
)
UIM_BI = CoverageDefinition(
    code="UIM_BI",
    family=CoverageFamily.UNDERINSURED_MOTORIST,
    display_name="Underinsured Motorist BI",
    shape=shapes.SPLIT_BI,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=10,
    normalization_aliases=("underinsured motorist bi",),
    legacy_alias_index=5,
)
UIM_CSL = CoverageDefinition(
    code="UIM_CSL",
    family=CoverageFamily.UNDERINSURED_MOTORIST,
    display_name="Underinsured Motorist CSL",
    shape=shapes.CSL,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=11,
    prompt_aliases=(
        "underinsured motorist",
        "uim",
    ),
    audit_patterns=(
        r"\bunderinsured\s+motorists?(?:\s+bodily\s+injury)?\b",
        r"\bu\s*/\s*im\b|\buim\b",
    ),
    candidate_patterns=(
        (
            "csl_line",
            r"\bunderinsured\s+motorists?(?:\s+bodily\s+injury)?\b.*\bcombined\s+single\s+limit\b",
        ),
    ),
    requires_limit=True,
    legacy_vocabulary_index=15,
)
UIM_PD = CoverageDefinition(
    code="UIM_PD",
    family=CoverageFamily.UNDERINSURED_MOTORIST,
    display_name="Underinsured Motorist PD",
    shape=shapes.OCCURRENCE_OR_ACCIDENT,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=12,
    prompt_aliases=(
        "underinsured motorist pd",
        "uim pd",
    ),
    audit_patterns=(r"\bunderinsured\s+motorists?\s+(?:property\s+damage|pd)\b|\buim\s*pd\b",),
    requires_limit=True,
    legacy_vocabulary_index=5,
    normalization_aliases=(
        "underinsured motorist pd",
        "underinsured motorist property damage",
        "underinsured motorists property damage",
        "uim pd",
        "uim property damage",
    ),
    legacy_alias_index=6,
)

DEFINITIONS = (
    UM_BI,
    UM_CSL,
    UM_PD,
    UIM_BI,
    UIM_CSL,
    UIM_PD,
)
