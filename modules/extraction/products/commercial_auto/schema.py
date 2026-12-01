"""Compatibility re-export; the implementation lives in `policyextract.products.commercial_auto.schema`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA

__all__ = [
    "COMMERCIAL_AUTO_FULL_POLICY_SCHEMA",
]
