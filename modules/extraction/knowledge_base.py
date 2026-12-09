"""Compatibility re-export; the implementation lives in `policyextract.prompting.knowledge_base`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.prompting.knowledge_base import (
    DEFAULT_HINTS,
    CarrierKnowledgeBase,
)

__all__ = [
    "DEFAULT_HINTS",
    "CarrierKnowledgeBase",
]
