"""Compatibility re-export; the implementation lives in policyextract.ontology.registry.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.ontology.registry import (
    COMMERCIAL_AUTO_CONSTRAINT,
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

__all__ = [
    "COMMERCIAL_AUTO_CONSTRAINT",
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
