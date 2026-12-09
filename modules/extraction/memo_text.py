"""Compatibility re-export; the implementation lives in `policyextract.pipeline.memo_text`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.memo_text import (
    normalize_memo_collapsed_text,
)

__all__ = [
    "normalize_memo_collapsed_text",
]
