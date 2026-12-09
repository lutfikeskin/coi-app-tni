"""Compatibility re-export; the implementation lives in `policyextract.pipeline.extraction_evidence`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.extraction_evidence import (
    TRACKED_EVIDENCE_FIELDS,
    build_field_evidence,
)

__all__ = [
    "TRACKED_EVIDENCE_FIELDS",
    "build_field_evidence",
]
