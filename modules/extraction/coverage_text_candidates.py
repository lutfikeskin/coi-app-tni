"""Compatibility re-export; the implementation lives in `policyextract.pipeline.coverage_text_candidates`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.coverage_text_candidates import (
    apply_coverage_text_candidates,
    extract_coverage_text_candidates,
)

__all__ = [
    "apply_coverage_text_candidates",
    "extract_coverage_text_candidates",
]
