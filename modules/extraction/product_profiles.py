"""Compatibility re-export; the implementation lives in `policyextract.products.product_profiles`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.product_profiles import (
    _PROFILES,
    COMMERCIAL_AUTO_PROFILE,
    POLICY_LINE_HINTS,
    AutoProductProfile,
    ExtractionProductProfile,
    get_product_profile,
    match_policy_text_hint,
    match_registered_fallback_policy_text,
    match_registered_policy_text,
    policy_text_hints_json,
    registered_product_types,
)

__all__ = [
    "COMMERCIAL_AUTO_PROFILE",
    "POLICY_LINE_HINTS",
    "_PROFILES",
    "AutoProductProfile",
    "ExtractionProductProfile",
    "get_product_profile",
    "match_policy_text_hint",
    "match_registered_fallback_policy_text",
    "match_registered_policy_text",
    "policy_text_hints_json",
    "registered_product_types",
]
