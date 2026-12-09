"""Compatibility re-export; the implementation lives in `policyextract.pipeline.extraction_assembly`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.extraction_assembly import (
    apply_auto_liability_rules,
    assemble_extraction_result,
    compute_summaries,
)

__all__ = [
    "apply_auto_liability_rules",
    "assemble_extraction_result",
    "compute_summaries",
]
