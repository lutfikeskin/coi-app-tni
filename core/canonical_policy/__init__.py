"""Versioned source-neutral canonical policy contract (Milestone 2).

``CanonicalPolicyDraft`` and ``CanonicalPolicySnapshot`` are the source-neutral
write contract. Canonical v1 content changes persist through
``CanonicalPolicyWriter`` into immutable ``PolicyRevision`` history plus the
current operational ``Policy`` projection. Adapters in this package perform no
explicit database queries, network calls, mutation, or raw extraction
normalization. Callers must supply already loaded or detached projection
relationships; fallback attribute access can otherwise trigger SQLAlchemy lazy
loads.

Hashing is an accelerator for equality checks. It is not identity,
authorization, or a cross-tenant lookup key. Full canonical bytes remain
the equality authority. Provenance is excluded from the policy-content hash.
"""

from policyextract.model._support import CanonicalPolicyError
from policyextract.model.content import (
    CanonicalAdditionalInterest,
    CanonicalCoverage,
    CanonicalDriver,
    CanonicalNamedInsured,
    CanonicalPolicyContent,
    CanonicalPolicyIdentity,
    CanonicalPolicyTerm,
    CanonicalPremium,
    CanonicalVehicle,
)

from ._support import _canonical_value, parse_canonical_json
from .adapters import (
    draft_from_normalized_payload,
    snapshot_from_draft,
    snapshot_from_policy_projection,
    snapshot_to_policy_projection,
)
from .contract import (
    DRAFT_VERSION,
    SNAPSHOT_VERSION,
    SOURCE_KIND_API,
    SOURCE_KIND_DOCUMENT,
    SOURCE_KIND_IMPORT,
    SOURCE_KIND_MANUAL,
    SUPPORTED_DRAFT_VERSIONS,
    SUPPORTED_SNAPSHOT_VERSIONS,
    SUPPORTED_SOURCE_KINDS,
    CanonicalPolicyDraft,
    CanonicalPolicySnapshot,
    SourceProvenance,
)
from .serialize import (
    canonical_snapshot_bytes,
    canonical_snapshot_hash,
    canonical_snapshot_json,
    content_to_dict,
    draft_from_dict,
    draft_to_dict,
    is_canonical_noop,
    snapshot_from_dict,
    snapshot_from_json,
    snapshot_to_dict,
    stored_snapshot_is_canonical_noop,
)

__all__ = [
    "DRAFT_VERSION",
    "SNAPSHOT_VERSION",
    "SOURCE_KIND_API",
    "SOURCE_KIND_DOCUMENT",
    "SOURCE_KIND_IMPORT",
    "SOURCE_KIND_MANUAL",
    "SUPPORTED_DRAFT_VERSIONS",
    "SUPPORTED_SNAPSHOT_VERSIONS",
    "SUPPORTED_SOURCE_KINDS",
    "CanonicalAdditionalInterest",
    "CanonicalCoverage",
    "CanonicalDriver",
    "CanonicalNamedInsured",
    "CanonicalPolicyContent",
    "CanonicalPolicyDraft",
    "CanonicalPolicyError",
    "CanonicalPolicyIdentity",
    "CanonicalPolicySnapshot",
    "CanonicalPolicyTerm",
    "CanonicalPremium",
    "CanonicalVehicle",
    "SourceProvenance",
    "canonical_snapshot_bytes",
    "canonical_snapshot_hash",
    "canonical_snapshot_json",
    "content_to_dict",
    "draft_from_dict",
    "draft_from_normalized_payload",
    "draft_to_dict",
    "is_canonical_noop",
    "parse_canonical_json",
    "snapshot_from_dict",
    "snapshot_from_draft",
    "snapshot_from_json",
    "snapshot_from_policy_projection",
    "snapshot_to_dict",
    "snapshot_to_policy_projection",
    "stored_snapshot_is_canonical_noop",
]
