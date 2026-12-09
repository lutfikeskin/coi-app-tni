"""Compatibility re-export; the implementation lives in `policyextract.pipeline.extraction_postprocess`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.extraction_postprocess import (
    apply_parsed_extraction,
    is_unset_policy_type,
)

__all__ = [
    "apply_parsed_extraction",
    "is_unset_policy_type",
]
