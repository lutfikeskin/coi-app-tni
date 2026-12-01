"""Compatibility re-export; the implementation lives in `policyextract.products.commercial_auto.prompts`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.prompts import (
    COMMERCIAL_AUTO_SCOPE_EXTRAS,
    commercial_auto_policy_scope_block,
)

__all__ = [
    "COMMERCIAL_AUTO_SCOPE_EXTRAS",
    "commercial_auto_policy_scope_block",
]
