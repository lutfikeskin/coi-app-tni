"""Source-neutral canonical policy content.

The content types carry no tenant, provenance or revision data; a host wraps them
in its own drafts and snapshots.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from ._support import _normalize_product_extensions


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
    product_extensions: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "product_extensions",
            _normalize_product_extensions(self.product_extensions),
        )
