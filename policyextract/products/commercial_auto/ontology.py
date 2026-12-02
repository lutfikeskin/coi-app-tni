"""Commercial Auto coverage-family constraint.

This module is the authority for which coverage families Commercial Auto
may emit. ``POLICY_TYPE_CONSTRAINTS['commercial_auto']`` is a compatibility
alias to ``COMMERCIAL_AUTO_CONSTRAINT``, not a copy. Both are built from the
family constraint in the Commercial Auto manifest.
"""

from .manifest import MANIFEST

COMMERCIAL_AUTO_CONSTRAINT = MANIFEST.legacy_constraint.as_legacy_dict()

COMMERCIAL_AUTO_ALLOWED_FAMILIES = COMMERCIAL_AUTO_CONSTRAINT["allowed_families"]
