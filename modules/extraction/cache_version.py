"""Compatibility re-export; the implementation lives in `policyextract.pipeline.cache_version`.

The private names stay importable here because tests read the hashed file lists and
recompute the version through this path.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.pipeline.cache_version import (
    _ASSEMBLY_HASH_FILES,
    _VERIFICATION_HASH_FILES,
    CACHE_VERSION,
    POLICY_TYPE_ENUM,
    PRODUCED_BY_KEY,
    PRODUCT_MODULE_KEY,
    _assembly_content_hash,
    _compute_cache_version,
    _content_hash,
    _verification_content_hash,
    product_module_identity,
)

__all__ = [
    "CACHE_VERSION",
    "POLICY_TYPE_ENUM",
    "PRODUCED_BY_KEY",
    "PRODUCT_MODULE_KEY",
    "_ASSEMBLY_HASH_FILES",
    "_VERIFICATION_HASH_FILES",
    "_assembly_content_hash",
    "_compute_cache_version",
    "_content_hash",
    "_verification_content_hash",
    "product_module_identity",
]
