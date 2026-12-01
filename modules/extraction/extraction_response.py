"""Compatibility re-export; the implementation lives in `policyextract.pipeline.extraction_response`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.extraction_response import (
    clean_coverage_zeros,
    normalize_coi_result,
    normalize_endorsement_result,
    parse_json_response,
)

__all__ = [
    "clean_coverage_zeros",
    "normalize_coi_result",
    "normalize_endorsement_result",
    "parse_json_response",
]
