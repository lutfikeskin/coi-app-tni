"""Compatibility re-export; the implementation lives in `policyextract._util.premium_audit`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract._util.premium_audit import (
    PREMIUM_PER_VEHICLE_CEILING,
    PREMIUM_PER_VEHICLE_FLOOR,
    audit_premium_vs_fleet,
)

__all__ = [
    "PREMIUM_PER_VEHICLE_CEILING",
    "PREMIUM_PER_VEHICLE_FLOOR",
    "audit_premium_vs_fleet",
]
