"""Compatibility re-export of `policyextract.validation.personal_auto`; the implementation lives in `policyextract.products.personal_auto.validators`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.validation.personal_auto import (
    validate_personal_auto,
)

__all__ = [
    "validate_personal_auto",
]
