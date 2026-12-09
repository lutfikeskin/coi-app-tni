"""Compatibility re-export; the implementation lives in `policyextract.products.commercial_auto.routing`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.routing import (
    COMMERCIAL_AUTO_SUPPORTED_DOCUMENT_TYPES,
    matches_commercial_auto_fallback_policy_text,
    matches_commercial_auto_policy_text,
)

__all__ = [
    "COMMERCIAL_AUTO_SUPPORTED_DOCUMENT_TYPES",
    "matches_commercial_auto_fallback_policy_text",
    "matches_commercial_auto_policy_text",
]
