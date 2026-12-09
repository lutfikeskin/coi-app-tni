"""Compatibility re-export; the implementation lives in `policyextract.pipeline.memo_physical_damage`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.memo_physical_damage import (
    apply_memo_physical_damage_repairs,
    extract_memo_physical_damage_schedule,
)

__all__ = [
    "apply_memo_physical_damage_repairs",
    "extract_memo_physical_damage_schedule",
]
