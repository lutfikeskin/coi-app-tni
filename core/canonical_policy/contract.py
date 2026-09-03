"""Versioned source-neutral canonical policy contract.

``CanonicalPolicyDraft`` and ``CanonicalPolicySnapshot`` are the source-neutral
write contract. Canonical v1 content changes persist through
``CanonicalPolicyWriter`` into immutable ``PolicyRevision`` history plus the
current operational ``Policy`` projection. Adapters perform no explicit
database queries, network calls, mutation, or raw extraction normalization.
Callers must supply already loaded or detached projection relationships;
fallback attribute access can otherwise trigger SQLAlchemy lazy loads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from ._support import (
    CanonicalPolicyError,
    _normalize_product_extensions,
    _require_tenant_id,
    _require_usable_policy_number,
)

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
            raise CanonicalPolicyError(
                f"unsupported source_kind: {self.source_kind!r}"
            )


@dataclass(frozen=True)
class CanonicalPolicyIdentity:
    policy_number: str | None
    carrier_name: str | None = None
    underwriter_name: str | None = None
    naic_number: str | None = None
    account_type: str | None = None
    state: str | None = None
    financial_responsibility_name: str | None = None


@dataclass(frozen=True)
class CanonicalPolicyTerm:
    effective_date: str | None = None
    expiration_date: str | None = None


@dataclass(frozen=True)
class CanonicalNamedInsured:
    insured_name: str | None = None
    business_name: str | None = None
    insured_address: str | None = None
    insured_city: str | None = None
    insured_state_code: str | None = None
    insured_zip: str | None = None


@dataclass(frozen=True)
class CanonicalPremium:
    amount: str | None = None
    currency: str | None = None
    display: str | None = None


@dataclass(frozen=True)
class CanonicalVehicle:
    year: int | None = None
    make: str | None = None
    model: str | None = None
    vin: str | None = None
    gvw: int | None = None
    vehicle_type: str | None = None
    chassis: str | None = None
    body: str | None = None


@dataclass(frozen=True)
class CanonicalDriver:
    full_name: str | None = None
    license_number: str | None = None
    is_excluded: bool | None = None


@dataclass(frozen=True)
class CanonicalCoverage:
    coverage_code: str | None = None
    family: str | None = None
    type: str | None = None
    per_person: int | None = None
    per_accident: int | None = None
    per_occurrence: int | None = None
    combined_single_limit: int | None = None
    aggregate: int | None = None
    deductible: int | None = None
    limit_descriptor: str | None = None
    vehicle_vin: str | None = None


@dataclass(frozen=True)
class CanonicalAdditionalInterest:
    name: str | None = None
    address: str | None = None
    interest_type: str | None = None


@dataclass(frozen=True)
class CanonicalPolicyContent:
    identity: CanonicalPolicyIdentity
    term: CanonicalPolicyTerm
    named_insured: CanonicalNamedInsured
    premium: CanonicalPremium = field(default_factory=CanonicalPremium)
    vehicles: tuple[CanonicalVehicle, ...] = ()
    drivers: tuple[CanonicalDriver, ...] = ()
    coverages: tuple[CanonicalCoverage, ...] = ()
    additional_interests: tuple[CanonicalAdditionalInterest, ...] = ()
    product_extensions: Mapping[str, Any] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "product_extensions",
            _normalize_product_extensions(self.product_extensions),
        )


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
            raise CanonicalPolicyError(
                f"unsupported snapshot version: {self.version!r}"
            )
        _require_tenant_id(self.tenant_id)
        _require_usable_policy_number(self.content.identity.policy_number)
