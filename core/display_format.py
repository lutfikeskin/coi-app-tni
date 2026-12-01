"""Compatibility re-export; the implementation lives in policyextract.ontology.display.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.ontology.display import (
    coverage_display_order,
    format_coverage_limit,
    format_currency,
    format_deductible,
    format_liability_summary,
    format_limit_for_pdf,
    format_limit_shorthand,
    format_med_pay_display,
    format_um_uim_summary,
)

__all__ = [
    "coverage_display_order",
    "format_coverage_limit",
    "format_currency",
    "format_deductible",
    "format_liability_summary",
    "format_limit_for_pdf",
    "format_limit_shorthand",
    "format_med_pay_display",
    "format_um_uim_summary",
]
