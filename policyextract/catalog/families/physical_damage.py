"""Auto physical damage coverages."""

from __future__ import annotations

from policyextract.catalog import shapes
from policyextract.catalog.types import CoverageDefinition, CoverageFamily, LineOfBusiness

APD = CoverageDefinition(
    code="APD",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Auto Physical Damage",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=13,
    prompt_aliases=("auto physical damage",),
    legacy_vocabulary_index=0,
)
COMP = CoverageDefinition(
    code="COMP",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Comprehensive / OTC",
    shape=shapes.DEDUCTIBLE_ONLY,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=14,
    prompt_aliases=(
        "comprehensive",
        "comp/glass",
    ),
    audit_patterns=(r"\b(comprehensive|comp\s*/\s*glass)\b",),
    candidate_patterns=(("schedule_line", r"(?:\bcomp\s*/\s*glass\b|^(?:comp|comprehensive)$)"),),
    requires_limit=False,
    legacy_vocabulary_index=17,
    normalization_aliases=("comprehensive",),
    legacy_alias_index=8,
)
COLL = CoverageDefinition(
    code="COLL",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Collision",
    shape=shapes.DEDUCTIBLE_ONLY,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=15,
    prompt_aliases=("collision",),
    audit_patterns=(r"\b(collision|coll\s+waiver)\b",),
    candidate_patterns=(("schedule_line", r"(?:\bcoll\s+waiver\b|^collision$)"),),
    requires_limit=False,
    legacy_vocabulary_index=18,
    normalization_aliases=("collision",),
    legacy_alias_index=9,
)
GAP = CoverageDefinition(
    code="GAP",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="GAP Coverage",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=16,
    prompt_aliases=("gap coverage",),
    legacy_vocabulary_index=6,
)
TRAILER_INTERCHANGE_COMP = CoverageDefinition(
    code="TRAILER_INTERCHANGE_COMP",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Trailer Interchange — Comprehensive",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=17,
    prompt_aliases=("trailer interchange comp",),
    legacy_vocabulary_index=7,
    normalization_aliases=(
        "trailer interchange comp",
        "trailer interchange comprehensive",
    ),
    legacy_alias_index=10,
)
TRAILER_INTERCHANGE_COLL = CoverageDefinition(
    code="TRAILER_INTERCHANGE_COLL",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Trailer Interchange — Collision",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=18,
    prompt_aliases=("trailer interchange collision",),
    legacy_vocabulary_index=8,
    normalization_aliases=(
        "trailer interchange coll",
        "trailer interchange collision",
    ),
    legacy_alias_index=11,
)
COLL_WAIVER = CoverageDefinition(
    code="COLL_WAIVER",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Collision Deductible Waiver",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=19,
    prompt_aliases=("collision deductible waiver",),
    legacy_vocabulary_index=9,
)
TOWING_STORAGE = CoverageDefinition(
    code="TOWING_STORAGE",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Towing and Storage",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=20,
    prompt_aliases=("towing and storage",),
    legacy_vocabulary_index=10,
)
RENTAL = CoverageDefinition(
    code="RENTAL",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Rental Reimbursement",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=21,
    prompt_aliases=(
        "rental reimbursement",
        "transportation expense",
        "rr",
    ),
    audit_patterns=(
        r"\b(rental\s+reimbursement|transportation\s+expense)\b",
        r"\brr\b",
    ),
    candidate_patterns=(
        ("per_day_limit", r"\$?\s*([0-9][0-9,]*)\s*(?:per\s+day|/day|daily)\b"),
        ("max_amount", r"\bmax(?:imum)?\s*\$?\s*([0-9][0-9,]*)"),
    ),
    requires_limit=True,
    legacy_vocabulary_index=16,
)
TOWING = CoverageDefinition(
    code="TOWING",
    family=CoverageFamily.PHYSICAL_DAMAGE,
    display_name="Towing & Labor",
    shape=shapes.OCCURRENCE,
    line_tag=LineOfBusiness.AUTO,
    legacy_registry_index=22,
    prompt_aliases=(
        "roadside assistance",
        "towing labor",
    ),
    audit_patterns=(r"\b(towing|towing\s+(?:and\s+)?labor)\b",),
    requires_limit=True,
    legacy_vocabulary_index=19,
)

DEFINITIONS = (
    APD,
    COMP,
    COLL,
    GAP,
    TRAILER_INTERCHANGE_COMP,
    TRAILER_INTERCHANGE_COLL,
    COLL_WAIVER,
    TOWING_STORAGE,
    RENTAL,
    TOWING,
)
