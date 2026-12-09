"""Compatibility re-export; the implementation lives in `policyextract.pipeline.gl_flat_limits`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.gl_flat_limits import (
    apply_gl_flat_repairs,
    extract_general_liability_flat_limits,
)

__all__ = [
    "apply_gl_flat_repairs",
    "extract_general_liability_flat_limits",
]
