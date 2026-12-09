"""Compatibility re-export; the implementation lives in `policyextract.pipeline.coverage_backfill`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.coverage_backfill import (
    apply_flat_limit_edits,
    synthesize_missing_coverages,
)

__all__ = [
    "apply_flat_limit_edits",
    "synthesize_missing_coverages",
]
