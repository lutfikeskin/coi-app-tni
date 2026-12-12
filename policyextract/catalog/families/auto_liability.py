"""Auto liability coverages."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

AUTO_LIAB_CSL = CoverageDefinition(
    code="AUTO_LIAB_CSL",
    family=CoverageFamily.AUTO_LIABILITY,
    display_name="Auto Liability - Combined Single Limit - Automobile Liability",
    shape=shapes.CSL,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=3,
    prompt_aliases=(
        "auto liability",
        "combined single limit",
    ),
    audit_patterns=(r"\b(auto(?:mobile)?\s+liability|liability\s+combined\s+single\s+limit)\b",),
    requires_limit=True,
    legacy_vocabulary_index=11,
    normalization_aliases=(
        "auto liability csl",
        "automobile liability csl",
    ),
    legacy_alias_index=0,
)
AUTO_LIAB_BI = CoverageDefinition(
    code="AUTO_LIAB_BI",
    family=CoverageFamily.AUTO_LIABILITY,
    display_name="Bodily Injury Liability",
    shape=shapes.SPLIT_BI,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=4,
    prompt_aliases=(
        "bodily injury",
        "bi liability",
    ),
    audit_patterns=(r"\b(bodily\s+injury|bi\s+liability)\b",),
    requires_limit=True,
    legacy_vocabulary_index=12,
    normalization_aliases=("bodily injury",),
    legacy_alias_index=1,
)
AUTO_LIAB_PD = CoverageDefinition(
    code="AUTO_LIAB_PD",
    family=CoverageFamily.AUTO_LIABILITY,
    display_name="Property Damage Liability",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=5,
    prompt_aliases=(
        "property damage",
        "statutory pd",
        "compulsory pd",
    ),
    audit_patterns=(
        r"\b(property\s+damage|prop(?:erty)?\s+damage|pd\s+liability)\b",
        r"\b(statutory|compulsory|mandatory)\s+(?:property\s+damage|pd)\b",
    ),
    requires_limit=True,
    legacy_vocabulary_index=13,
    normalization_aliases=("property damage liability",),
    legacy_alias_index=2,
)
HIRED_AUTO = CoverageDefinition(
    code="HIRED_AUTO",
    family=CoverageFamily.AUTO_LIABILITY,
    display_name="Hired Auto Liability",
    shape=shapes.CSL_OR_OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=25,
    normalization_aliases=("hired auto liability",),
    legacy_alias_index=15,
)
NON_OWNED_AUTO = CoverageDefinition(
    code="NON_OWNED_AUTO",
    family=CoverageFamily.AUTO_LIABILITY,
    display_name="Non-Owned Auto Liability",
    shape=shapes.CSL_OR_OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=26,
    normalization_aliases=("non-owned auto liability",),
    legacy_alias_index=16,
)

DEFINITIONS = (
    AUTO_LIAB_CSL,
    AUTO_LIAB_BI,
    AUTO_LIAB_PD,
    HIRED_AUTO,
    NON_OWNED_AUTO,
)
