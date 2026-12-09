"""Compatibility re-export; the implementation lives in policyextract.ontology.normalization.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.ontology.normalization import (
    COVERAGE_ALIAS_MAP,
    POLICY_WIDE_AUTO_CODES,
    STATUTORY_LIMIT_WORDING,
    apply_alias_resolution,
    apply_commercial_auto_audits,
    coerce_limit_int,
    effective_stacked_um_limit,
    enrich_coverage_from_registry,
    enrich_statutory_policy_display,
    is_amountless_statutory_row,
    is_slash_limit_value,
    merge_autoliability_split_rows,
    normalize_extracted_coverages,
    parse_ingestion_amount,
    parse_slash_limits,
)

__all__ = [
    "COVERAGE_ALIAS_MAP",
    "POLICY_WIDE_AUTO_CODES",
    "STATUTORY_LIMIT_WORDING",
    "apply_alias_resolution",
    "apply_commercial_auto_audits",
    "coerce_limit_int",
    "effective_stacked_um_limit",
    "enrich_coverage_from_registry",
    "enrich_statutory_policy_display",
    "is_amountless_statutory_row",
    "is_slash_limit_value",
    "merge_autoliability_split_rows",
    "normalize_extracted_coverages",
    "parse_ingestion_amount",
    "parse_slash_limits",
]
