"""Compatibility re-export; the implementation lives in policyextract.ontology.registry.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.ontology.registry import (
    COVERAGE_REGISTRY,
    NON_TRUCKING_CODES,
    POLICY_TYPE_CONSTRAINTS,
    CoverageFamily,
    LimitStructure,
    LineOfBusiness,
    format_liability_limit,
    is_coverage_allowed_for_policy_type,
    summarize_auto_liability,
    summarize_cargo,
    summarize_general_liability,
    summarize_med_pay,
    summarize_non_trucking_liability,
    summarize_physical_damage,
    summarize_pip,
    summarize_reefer,
    summarize_um_uim,
    validate_coverage,
)

# Milestone 3d Phase 3: the library ontology no longer imports the Commercial Auto
# module, so this name comes from that module and is kept for callers of this path;
# it is not in __all__, which lists the names of policyextract.ontology.registry.
from policyextract.products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT  # noqa: F401

__all__ = [
    "COVERAGE_REGISTRY",
    "NON_TRUCKING_CODES",
    "POLICY_TYPE_CONSTRAINTS",
    "CoverageFamily",
    "LimitStructure",
    "LineOfBusiness",
    "format_liability_limit",
    "is_coverage_allowed_for_policy_type",
    "summarize_auto_liability",
    "summarize_cargo",
    "summarize_general_liability",
    "summarize_med_pay",
    "summarize_non_trucking_liability",
    "summarize_physical_damage",
    "summarize_pip",
    "summarize_reefer",
    "summarize_um_uim",
    "validate_coverage",
]
