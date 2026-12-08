"""Compatibility re-export; the implementation lives in policyextract.taxonomy.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.taxonomy import DOCUMENT_TYPES, EXTRACTION_GOAL_GROUPS

__all__ = ["DOCUMENT_TYPES", "EXTRACTION_GOAL_GROUPS"]
