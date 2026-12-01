"""Compatibility re-export; the implementation lives in policyextract.products.commercial_auto.ontology.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.ontology import (
    COMMERCIAL_AUTO_ALLOWED_FAMILIES,
    COMMERCIAL_AUTO_CONSTRAINT,
)

__all__ = [
    "COMMERCIAL_AUTO_ALLOWED_FAMILIES",
    "COMMERCIAL_AUTO_CONSTRAINT",
]
