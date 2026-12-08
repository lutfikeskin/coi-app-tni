"""Versioned source-neutral canonical policy contract.

``CanonicalPolicyDraft`` and ``CanonicalPolicySnapshot`` are the source-neutral
write contract. Canonical v1 content changes persist through
``CanonicalPolicyWriter`` into immutable ``PolicyRevision`` history plus the
current operational ``Policy`` projection. Adapters perform no explicit
database queries, network calls, mutation, or raw extraction normalization.
Callers must supply already loaded or detached projection relationships;
fallback attribute access can otherwise trigger SQLAlchemy lazy loads.

The content types live in policyextract.model.content and are re-exported here
for compatibility. Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

from dataclasses import dataclass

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

from ._support import (
    CanonicalPolicyError,
    _require_tenant_id,
    _require_usable_policy_number,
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
    "CanonicalPolicyIdentity",
    "CanonicalPolicySnapshot",
    "CanonicalPolicyTerm",
    "CanonicalPremium",
    "CanonicalVehicle",
    "SourceProvenance",
]

DRAFT_VERSION = "canonical-policy-draft/v1"
SNAPSHOT_VERSION = "canonical-policy-snapshot/v1"
SUPPORTED_DRAFT_VERSIONS = frozenset({DRAFT_VERSION})
SUPPORTED_SNAPSHOT_VERSIONS = frozenset({SNAPSHOT_VERSION})

SOURCE_KIND_DOCUMENT = "document"
SOURCE_KIND_API = "api"
SOURCE_KIND_IMPORT = "import"
SOURCE_KIND_MANUAL = "manual"
SUPPORTED_SOURCE_KINDS = frozenset(
    {
        SOURCE_KIND_DOCUMENT,
        SOURCE_KIND_API,
        SOURCE_KIND_IMPORT,
        SOURCE_KIND_MANUAL,
    }
)


@dataclass(frozen=True)
class SourceProvenance:
    source_kind: str
    source_system: str | None = None
    occurred_at: str | None = None
    actor_user_id: int | None = None
    correlation_id: str | None = None
    document_id: int | None = None
    document_type: str | None = None
    extraction_run_id: int | None = None
    source_document_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.source_kind not in SUPPORTED_SOURCE_KINDS:
            raise CanonicalPolicyError(f"unsupported source_kind: {self.source_kind!r}")


@dataclass(frozen=True)
class CanonicalPolicyDraft:
    version: str
    tenant_id: int
    source: SourceProvenance
    content: CanonicalPolicyContent

    def __post_init__(self) -> None:
        if self.version not in SUPPORTED_DRAFT_VERSIONS:
            raise CanonicalPolicyError(f"unsupported draft version: {self.version!r}")
        _require_tenant_id(self.tenant_id)


@dataclass(frozen=True)
class CanonicalPolicySnapshot:
    version: str
    tenant_id: int
    source: SourceProvenance
    content: CanonicalPolicyContent

    def __post_init__(self) -> None:
        if self.version not in SUPPORTED_SNAPSHOT_VERSIONS:
            raise CanonicalPolicyError(f"unsupported snapshot version: {self.version!r}")
        _require_tenant_id(self.tenant_id)
        _require_usable_policy_number(self.content.identity.policy_number)
