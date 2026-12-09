"""Compatibility re-export; the implementation lives in `policyextract.pipeline.legacy_repairs`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.legacy_repairs import (
    apply_legacy_repairs,
    resolve_coi_summary_target_rows,
)

__all__ = [
    "apply_legacy_repairs",
    "resolve_coi_summary_target_rows",
]
