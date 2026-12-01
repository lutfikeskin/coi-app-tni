"""Compatibility re-export; the implementation lives in policyextract.ontology.vocabulary.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.ontology.vocabulary import (
    AUTO_POLICY_TYPES,
    COVERAGE_EXTRACTION_VOCABULARY,
    candidate_patterns_for_code,
    get_coverage_vocabulary_for_policy_type,
    prompt_aliases_for_code,
)

__all__ = [
    "AUTO_POLICY_TYPES",
    "COVERAGE_EXTRACTION_VOCABULARY",
    "candidate_patterns_for_code",
    "get_coverage_vocabulary_for_policy_type",
    "prompt_aliases_for_code",
]
