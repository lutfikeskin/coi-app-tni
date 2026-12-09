"""Compatibility re-export; the implementation lives in `policyextract.validation.personal_auto`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.validation.personal_auto import (
    validate_personal_auto,
)

__all__ = [
    "validate_personal_auto",
]
