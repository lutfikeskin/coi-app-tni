"""General liability coverages (today's flat GL codes)."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

GL_OCCURRENCE = CoverageDefinition(
    code="GL_OCCURRENCE",
    family=CoverageFamily.GENERAL_LIABILITY,
    display_name="General Liability - Per Occurrence",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.GENERAL_LIABILITY,
    legacy_registry_index=27,
    prompt_aliases=(
        "general liability occurrence",
        "each occurrence",
    ),
    audit_patterns=(r"\b(each\s+occurrence|general\s+liability)\b",),
    requires_limit=True,
    legacy_vocabulary_index=24,
    normalization_aliases=("general liability per occurrence",),
    legacy_alias_index=20,
)
GL_AGGREGATE = CoverageDefinition(
    code="GL_AGGREGATE",
    family=CoverageFamily.GENERAL_LIABILITY,
    display_name="General Liability - Aggregate",
    shape=shapes.AGGREGATE,
    line_tag=LineOfBusiness.GENERAL_LIABILITY,
    legacy_registry_index=28,
    prompt_aliases=(
        "general aggregate",
        "aggregate",
    ),
    audit_patterns=(r"\b(general\s+aggregate|aggregate\s+limit)\b",),
    requires_limit=True,
    legacy_vocabulary_index=25,
    normalization_aliases=("general liability aggregate",),
    legacy_alias_index=21,
)
GL_PRODUCTS_COMP_OPS = CoverageDefinition(
    code="GL_PRODUCTS_COMP_OPS",
    family=CoverageFamily.GENERAL_LIABILITY,
    display_name="Products/Completed Operations Aggregate",
    shape=shapes.AGGREGATE,
    line_tag=LineOfBusiness.GENERAL_LIABILITY,
    legacy_registry_index=29,
    prompt_aliases=(
        "products completed operations",
        "products comp ops",
    ),
    audit_patterns=(
        r"\b(products(?:\s*/\s*completed|\s+completed)\s+operations|products\s+comp\s+ops)\b",
    ),
    requires_limit=True,
    legacy_vocabulary_index=26,
)
GL_PERSONAL_ADV_INJURY = CoverageDefinition(
    code="GL_PERSONAL_ADV_INJURY",
    family=CoverageFamily.GENERAL_LIABILITY,
    display_name="Personal & Advertising Injury",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.GENERAL_LIABILITY,
    legacy_registry_index=32,
    prompt_aliases=(
        "personal and advertising injury",
        "personal & advertising injury",
        "personal adv injury",
    ),
    audit_patterns=(r"\b(personal\s*(?:&|and)\s*adv(?:ertising)?\s*injury)\b",),
    requires_limit=True,
    legacy_vocabulary_index=27,
    normalization_aliases=(
        "personal and advertising injury",
        "personal & advertising injury",
        "personal adv injury",
    ),
    legacy_alias_index=22,
)
GL_DAMAGE_RENTED_PREMISES = CoverageDefinition(
    code="GL_DAMAGE_RENTED_PREMISES",
    family=CoverageFamily.GENERAL_LIABILITY,
    display_name="Damage to Rented Premises",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.GENERAL_LIABILITY,
    legacy_registry_index=33,
    prompt_aliases=(
        "damage to rented premises",
        "damage to premises rented to you",
        "fire damage",
        "fire legal liability",
    ),
    audit_patterns=(
        r"\b(damage\s+to\s+(?:premises\s+)?rented\s+(?:to\s+you|premises)|"
        r"fire\s+(?:damage|legal\s+liability))\b",
    ),
    requires_limit=True,
    legacy_vocabulary_index=28,
    normalization_aliases=(
        "damage to rented premises",
        "damage to premises rented to you",
        "fire damage",
        "fire legal liability",
    ),
    legacy_alias_index=23,
)

DEFINITIONS = (
    GL_OCCURRENCE,
    GL_AGGREGATE,
    GL_PRODUCTS_COMP_OPS,
    GL_PERSONAL_ADV_INJURY,
    GL_DAMAGE_RENTED_PREMISES,
)
