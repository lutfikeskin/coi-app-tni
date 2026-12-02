"""Personal Auto validators.

The validator itself stays in ``policyextract.validation.personal_auto``, where
the cache identity hashes it; this module is the product's reference to it.
"""

from policyextract.validation.personal_auto import validate_personal_auto

__all__ = ["validate_personal_auto"]
