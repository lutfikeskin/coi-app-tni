"""Compatibility re-export; the implementation lives in `policyextract.pipeline.extraction_invoke`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.extraction_invoke import (
    invoke_extraction,
)

__all__ = [
    "invoke_extraction",
]
