"""Compatibility re-export; the implementation lives in `policyextract.pipeline.coverage_text_candidates`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.coverage_text_candidates import (
    _money_display,
    _money_value,
    _page_lines,
    apply_coverage_text_candidates,
    extract_coverage_text_candidates,
)

__all__ = [
    "_money_display",
    "_money_value",
    "_page_lines",
    "apply_coverage_text_candidates",
    "extract_coverage_text_candidates",
]
