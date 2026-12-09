"""Compatibility re-export; the implementation lives in `policyextract.prompting.prompts`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.prompting.prompts import (
    AUTO_POLICY_SCOPE_BLOCK,
    CLASSIFICATION_SIGNAL_RULE,
    CLASSIFY_POLICY_PROMPT,
    GLOBAL_EXTRACTION_PRINCIPLES,
    NULL_HANDLING_RULE,
    FullPolicyPromptSpec,
    get_extract_all_prompt,
    get_extract_coi_prompt,
    get_extract_endorsement_prompt,
)

__all__ = [
    "AUTO_POLICY_SCOPE_BLOCK",
    "CLASSIFICATION_SIGNAL_RULE",
    "CLASSIFY_POLICY_PROMPT",
    "GLOBAL_EXTRACTION_PRINCIPLES",
    "NULL_HANDLING_RULE",
    "FullPolicyPromptSpec",
    "get_extract_all_prompt",
    "get_extract_coi_prompt",
    "get_extract_endorsement_prompt",
]
