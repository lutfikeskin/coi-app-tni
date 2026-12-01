"""Compatibility re-export; the implementation lives in `policyextract.prompting.coverage_registry_minify`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.prompting.coverage_registry_minify import get_cached_registry_json

__all__ = [
    "get_cached_registry_json",
]
