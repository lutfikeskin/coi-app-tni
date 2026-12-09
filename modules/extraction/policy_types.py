"""Compatibility re-export; the implementation lives in `policyextract.pipeline.policy_types`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.policy_types import (
    is_unset_policy_type,
)

__all__ = [
    "is_unset_policy_type",
]
