"""Compatibility re-export; the implementation lives in `policyextract._util.policy_number`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract._util.policy_number import (
    normalize_policy_number_for_master_key,
    normalize_policy_number_for_matching,
)

__all__ = [
    "normalize_policy_number_for_master_key",
    "normalize_policy_number_for_matching",
]
