"""Compatibility re-export; the implementation lives in `policyextract.products.commercial_auto.prompts`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.products.commercial_auto.prompts import (
    COMMERCIAL_AUTO_COMPLIANCE_BLOCK,
    COMMERCIAL_AUTO_COMPLIANCE_NOTE,
    COMMERCIAL_AUTO_CONFIDENCE_FIELDS,
    COMMERCIAL_AUTO_NTL_GUIDANCE,
    COMMERCIAL_AUTO_OUTPUT_KEYS,
    COMMERCIAL_AUTO_SCOPE_EXTRAS,
    commercial_auto_full_policy_prompt_spec,
    commercial_auto_policy_scope_block,
)

__all__ = [
    "COMMERCIAL_AUTO_COMPLIANCE_BLOCK",
    "COMMERCIAL_AUTO_COMPLIANCE_NOTE",
    "COMMERCIAL_AUTO_CONFIDENCE_FIELDS",
    "COMMERCIAL_AUTO_NTL_GUIDANCE",
    "COMMERCIAL_AUTO_OUTPUT_KEYS",
    "COMMERCIAL_AUTO_SCOPE_EXTRAS",
    "commercial_auto_full_policy_prompt_spec",
    "commercial_auto_policy_scope_block",
]
