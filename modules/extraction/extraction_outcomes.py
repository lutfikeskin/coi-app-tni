"""Compatibility re-export; the implementation lives in `policyextract.pipeline.extraction_outcomes`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.extraction_outcomes import (
    PipelineReturn,
    cache_hit_outcome,
    exception_outcome,
    non_extractable_outcome,
    parse_error_outcome,
    persist_extraction_event,
    record_duration,
    success_outcome,
    unknown_policy_outcome,
)

__all__ = [
    "PipelineReturn",
    "cache_hit_outcome",
    "exception_outcome",
    "non_extractable_outcome",
    "parse_error_outcome",
    "persist_extraction_event",
    "record_duration",
    "success_outcome",
    "unknown_policy_outcome",
]
