"""Compatibility re-export; the implementation lives in `policyextract.products.commercial_auto.profile`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.profile import (
    COMMERCIAL_AUTO_PROFILE,
    CommercialAutoProductProfile,
)

__all__ = [
    "COMMERCIAL_AUTO_PROFILE",
    "CommercialAutoProductProfile",
]
