"""Compatibility re-export; the implementation lives in `policyextract.products.commercial_auto.validators`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.validators import validate_commercial_auto

__all__ = [
    "validate_commercial_auto",
]
