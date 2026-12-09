"""Compatibility re-export; the implementation lives in `policyextract.prompting.extraction_hints`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.prompting.extraction_hints import (
    CarrierExtractionContext,
    build_carrier_context,
)

__all__ = [
    "CarrierExtractionContext",
    "build_carrier_context",
]
