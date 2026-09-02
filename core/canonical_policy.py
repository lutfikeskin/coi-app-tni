"""Versioned source-neutral canonical policy contract (Milestone 2).

``CanonicalPolicyDraft`` and ``CanonicalPolicySnapshot`` are pure in-memory
write shapes. They are not production write authority: current persistence
remains mutable ``Policy`` plus ``PolicyHistory``. Adapters in this module
perform no explicit database queries, network calls, mutation, or raw
extraction normalization. Callers must supply already loaded or detached
projection relationships; fallback attribute access can otherwise trigger
SQLAlchemy lazy loads.

Hashing is an accelerator for equality checks. It is not identity,
authorization, or a cross-tenant lookup key. Full canonical bytes remain
the equality authority. Provenance is excluded from the policy-content hash.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field, fields
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from core.collection_compare import normalize_nullish_value
from core.coverage_normalization import coerce_limit_int
from core.premium_metadata import parse_premium_parts
from utils.naic_utils import resolve_naic_number
from utils.policy_number_utils import normalize_policy_number_for_matching
from utils.vehicle_utils import normalize_vin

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

_PRODUCT_EXTENSION_KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
_TRUE_TEXTS = frozenset({"true", "1", "yes"})
_FALSE_TEXTS = frozenset({"false", "0", "no"})

__all__ = [
    "DRAFT_VERSION",
    "SNAPSHOT_VERSION",
    "SUPPORTED_DRAFT_VERSIONS",
    "SUPPORTED_SNAPSHOT_VERSIONS",
    "SOURCE_KIND_DOCUMENT",
    "SOURCE_KIND_API",
    "SOURCE_KIND_IMPORT",
    "SOURCE_KIND_MANUAL",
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
    "canonical_snapshot_bytes",
    "canonical_snapshot_hash",
    "canonical_snapshot_json",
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
]


class CanonicalPolicyError(ValueError):
    """Invalid canonical policy contract input."""


def _reject_constant(name: str) -> None:
    raise CanonicalPolicyError(f"non-JSON-safe constant in canonical JSON: {name}")


def parse_canonical_json(text: str) -> Any:
    """Parse JSON, rejecting NaN/Infinity and invalid documents."""
    if not isinstance(text, str):
        raise CanonicalPolicyError("canonical JSON must be a string")
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise CanonicalPolicyError(f"invalid canonical JSON: {exc.msg}") from exc


def _json_text(value: Any) -> str:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise CanonicalPolicyError(f"value is not JSON-safe: {exc}") from exc


def _canonical_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CanonicalPolicyError("non-finite float is not JSON-safe")
        return value
    if isinstance(value, Decimal):
        text = _decimal_text(value)
        if text is None:
            raise CanonicalPolicyError("non-finite decimal is not JSON-safe")
        return text
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        encoded: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalPolicyError(
                    "canonical mapping keys must be strings"
                )
            normalized_key = key.strip()
            if not normalized_key:
                raise CanonicalPolicyError(
                    "canonical mapping keys must be non-empty strings"
                )
            if normalized_key in encoded:
                raise CanonicalPolicyError(
                    "canonical mapping keys collide after normalization"
                )
            encoded[normalized_key] = _canonical_value(item)
        return encoded
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    raise CanonicalPolicyError(
        f"unsupported type for canonical serialization: {type(value).__name__}"
    )


def _sorted_collection(items: Sequence[Any]) -> list[Any]:
    encoded = [_canonical_value(item) for item in items]
    return sorted(encoded, key=_json_text)


def _dataclass_dict(obj: Any) -> dict[str, Any]:
    return {item.name: getattr(obj, item.name) for item in fields(obj)}


def _decimal_text(value: Any) -> str | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite():
        return None
    return format(amount.normalize(), "f")


def _normalize_text(value: Any) -> str | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_date(value: Any) -> str | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return text


def _normalize_bool(value: Any) -> bool | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return bool(value)
    text = str(value).strip().lower()
    if text in _TRUE_TEXTS:
        return True
    if text in _FALSE_TEXTS:
        return False
    return None


def _normalize_int(value: Any) -> int | None:
    return coerce_limit_int(normalize_nullish_value(value))


def _normalize_policy_number(value: Any) -> str | None:
    return normalize_policy_number_for_matching(value)


def _normalize_vin(value: Any) -> str | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    return normalize_vin(text) or text


def _normalize_premium(
    *,
    amount: Any = None,
    currency: Any = None,
    display: Any = None,
) -> tuple[str | None, str | None]:
    amount = normalize_nullish_value(amount)
    currency = normalize_nullish_value(currency)
    display = normalize_nullish_value(display)
    if amount is not None or currency is not None:
        amount_text = None
        if amount is not None:
            amount_text = _decimal_text(amount)
            if amount_text is None:
                amount_text = _normalize_text(amount)
        currency_text = _normalize_text(currency)
        if currency_text is not None:
            currency_text = currency_text.upper()
        return amount_text, currency_text
    if display is None:
        return None, None
    parsed_amount, parsed_currency = parse_premium_parts(str(display))
    if not parsed_amount:
        return None, None
    return _decimal_text(parsed_amount) or parsed_amount, (parsed_currency or None)


def _require_tenant_id(tenant_id: Any) -> int:
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) or tenant_id <= 0:
        raise CanonicalPolicyError(
            "tenant_id must be a positive integer supplied by a trusted caller; "
            "it is never inferred from Policy.id and never defaults to 1"
        )
    return tenant_id


def _require_usable_policy_number(value: Any) -> str:
    normalized = _normalize_policy_number(value)
    if not normalized:
        raise CanonicalPolicyError("snapshot requires a usable policy number")
    return normalized


def _optional_id(value: Any, *, name: str) -> int | None:
    value = normalize_nullish_value(value)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CanonicalPolicyError(f"{name} must be a positive integer when present")
    return value


def _normalize_sha256(value: Any) -> str | None:
    text = _normalize_text(value)
    if text is None:
        return None
    digest = text.lower()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise CanonicalPolicyError(
            "source_document_sha256 must be a 64-character hex SHA-256 digest"
        )
    return digest


def _mapping(value: Any, *, name: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return value
    raise CanonicalPolicyError(f"{name} must be a mapping")


def _records(value: Any, *, name: str) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)):
        raise CanonicalPolicyError(f"{name} must be a collection of records")
    try:
        return list(value)
    except TypeError as exc:
        raise CanonicalPolicyError(f"{name} must be a collection of records") from exc


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    return default


def _first_present(*values: Any) -> Any:
    for value in values:
        if normalize_nullish_value(value) is not None:
            return value
    return None


def _freeze_extension_value(value: Any, *, name: str) -> Any:
    """Deep-copy and freeze a JSON-safe extension value."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CanonicalPolicyError("non-finite float is not JSON-safe")
        return value
    if isinstance(value, Decimal):
        text = _decimal_text(value)
        if text is None:
            raise CanonicalPolicyError("non-finite decimal is not JSON-safe")
        return text
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalPolicyError(
                    f"{name} nested mapping keys must be strings"
                )
            normalized_key = key.strip()
            if not normalized_key:
                raise CanonicalPolicyError(
                    f"{name} nested mapping keys must be non-empty strings"
                )
            if normalized_key in frozen:
                raise CanonicalPolicyError(
                    f"{name} has colliding nested mapping keys after normalization"
                )
            frozen[normalized_key] = _freeze_extension_value(item, name=name)
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_extension_value(item, name=name) for item in value)
    raise CanonicalPolicyError(
        f"unsupported type for canonical serialization: {type(value).__name__}"
    )


def _normalize_product_extensions(value: Any) -> Mapping[str, Any]:
    if value is None:
        return MappingProxyType({})
    mapping = _mapping(value, name="product_extensions")
    normalized: dict[str, Any] = {}
    for key, item in mapping.items():
        if not isinstance(key, str) or not _PRODUCT_EXTENSION_KEY.fullmatch(key.strip()):
            raise CanonicalPolicyError(
                "product extension keys must be explicitly namespaced "
                "(example: commercial_auto.fleet_rating)"
            )
        normalized_key = key.strip()
        if normalized_key in normalized:
            raise CanonicalPolicyError(
                "product extension keys collide after normalization"
            )
        normalized[normalized_key] = _freeze_extension_value(
            item, name="product_extensions"
        )
    return MappingProxyType(normalized)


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


def source_provenance(
    value: SourceProvenance | Mapping[str, Any] | None,
) -> SourceProvenance:
    if isinstance(value, SourceProvenance):
        return value
    data = _mapping(value, name="source")
    if not data:
        raise CanonicalPolicyError("source provenance is required")
    occurred_at = data.get("occurred_at")
    if isinstance(occurred_at, datetime):
        occurred_at_text = occurred_at.isoformat()
    elif isinstance(occurred_at, date):
        occurred_at_text = occurred_at.isoformat()
    else:
        occurred_at_text = _normalize_text(occurred_at)
    return SourceProvenance(
        source_kind=str(data.get("source_kind") or "").strip(),
        source_system=_normalize_text(data.get("source_system")),
        occurred_at=occurred_at_text,
        actor_user_id=_optional_id(data.get("actor_user_id"), name="actor_user_id"),
        correlation_id=_normalize_text(data.get("correlation_id")),
        document_id=_optional_id(data.get("document_id"), name="document_id"),
        document_type=_normalize_text(data.get("document_type")),
        extraction_run_id=_optional_id(
            data.get("extraction_run_id"), name="extraction_run_id"
        ),
        source_document_sha256=_normalize_sha256(data.get("source_document_sha256")),
    )


def provenance_to_dict(source: SourceProvenance) -> dict[str, Any]:
    return {
        "source_kind": source.source_kind,
        "source_system": source.source_system,
        "occurred_at": source.occurred_at,
        "actor_user_id": source.actor_user_id,
        "correlation_id": source.correlation_id,
        "document_id": source.document_id,
        "document_type": source.document_type,
        "extraction_run_id": source.extraction_run_id,
        "source_document_sha256": source.source_document_sha256,
    }


def _vehicle_from_record(record: Any) -> CanonicalVehicle:
    data = record if isinstance(record, CanonicalVehicle) else record
    return CanonicalVehicle(
        year=_normalize_int(_attr(data, "year")),
        make=_normalize_text(_attr(data, "make")),
        model=_normalize_text(_attr(data, "model")),
        vin=_normalize_vin(_attr(data, "vin")),
        gvw=_normalize_int(_attr(data, "gvw")),
        vehicle_type=_normalize_text(_attr(data, "vehicle_type")),
        chassis=_normalize_text(_attr(data, "chassis")),
        body=_normalize_text(_attr(data, "body")),
    )


def _driver_from_record(record: Any) -> CanonicalDriver:
    return CanonicalDriver(
        full_name=_normalize_text(_attr(record, "full_name")),
        license_number=_normalize_text(_attr(record, "license_number")),
        is_excluded=_normalize_bool(_attr(record, "is_excluded")),
    )


def _coverage_limits(record: Any) -> Mapping[str, Any]:
    limits = _attr(record, "limits")
    return limits if isinstance(limits, Mapping) else {}


def _coverage_from_record(
    record: Any,
    *,
    vehicle_vin_by_id: Mapping[Any, str | None] | None = None,
) -> CanonicalCoverage:
    limits = _coverage_limits(record)
    vehicle_vin = _normalize_vin(_attr(record, "vehicle_vin"))
    if vehicle_vin is None and vehicle_vin_by_id:
        vehicle_vin = vehicle_vin_by_id.get(_attr(record, "vehicle_id"))
    return CanonicalCoverage(
        coverage_code=_normalize_text(_attr(record, "coverage_code")),
        family=_normalize_text(_attr(record, "family")),
        type=_normalize_text(_attr(record, "type", "display_name")),
        per_person=_normalize_int(
            _first_present(
                _attr(record, "per_person"),
                limits.get("per_person"),
                _attr(record, "limit_per_person"),
            )
        ),
        per_accident=_normalize_int(
            _first_present(
                _attr(record, "per_accident"),
                limits.get("per_accident"),
                _attr(record, "limit_per_accident"),
            )
        ),
        per_occurrence=_normalize_int(
            _first_present(
                _attr(record, "per_occurrence"),
                limits.get("per_occurrence"),
                _attr(record, "limit_property_damage"),
            )
        ),
        combined_single_limit=_normalize_int(
            _first_present(
                _attr(record, "combined_single_limit"),
                limits.get("combined_single_limit"),
            )
        ),
        aggregate=_normalize_int(
            _first_present(_attr(record, "aggregate"), limits.get("aggregate"))
        ),
        deductible=_normalize_int(
            _first_present(_attr(record, "deductible"), limits.get("deductible"))
        ),
        limit_descriptor=_normalize_text(_attr(record, "limit_descriptor")),
        vehicle_vin=vehicle_vin,
    )


def _interest_from_record(record: Any) -> CanonicalAdditionalInterest:
    return CanonicalAdditionalInterest(
        name=_normalize_text(_attr(record, "name")),
        address=_normalize_text(_attr(record, "address")),
        interest_type=_normalize_text(_attr(record, "interest_type")),
    )


def _identity_from_policy(policy: Any, *, policy_number: Any) -> CanonicalPolicyIdentity:
    return CanonicalPolicyIdentity(
        policy_number=_normalize_policy_number(policy_number),
        carrier_name=_normalize_text(_attr(policy, "carrier_name")),
        underwriter_name=_normalize_text(_attr(policy, "underwriter_name")),
        naic_number=_normalize_text(_attr(policy, "naic_number")),
        account_type=_normalize_text(_attr(policy, "account_type")),
        state=_normalize_text(_attr(policy, "state")),
        financial_responsibility_name=_normalize_text(
            _attr(policy, "financial_responsibility_name")
        ),
    )


def _term_from_policy(policy: Any) -> CanonicalPolicyTerm:
    return CanonicalPolicyTerm(
        effective_date=_normalize_date(_attr(policy, "effective_date")),
        expiration_date=_normalize_date(_attr(policy, "expiration_date")),
    )


def _named_insured_from_policy(policy: Any) -> CanonicalNamedInsured:
    return CanonicalNamedInsured(
        insured_name=_normalize_text(_attr(policy, "insured_name")),
        business_name=_normalize_text(_attr(policy, "business_name")),
        insured_address=_normalize_text(_attr(policy, "insured_address")),
        insured_city=_normalize_text(_attr(policy, "insured_city")),
        insured_state_code=_normalize_text(_attr(policy, "insured_state_code")),
        insured_zip=_normalize_text(_attr(policy, "insured_zip")),
    )


def _premium_from_record(record: Any) -> CanonicalPremium:
    display = _normalize_text(
        _first_present(_attr(record, "display"), _attr(record, "premium"))
    )
    amount, currency = _normalize_premium(
        amount=_attr(record, "amount", "premium_amount"),
        currency=_attr(record, "currency", "premium_currency"),
        display=display,
    )
    return CanonicalPremium(amount=amount, currency=currency, display=display)


def _content_from_parts(
    *,
    policy: Any,
    vehicles: Sequence[Any],
    drivers: Sequence[Any],
    coverages: Sequence[Any],
    additional_interests: Sequence[Any],
    product_extensions: Any,
    policy_number: Any,
) -> CanonicalPolicyContent:
    vehicle_records = tuple(_vehicle_from_record(item) for item in vehicles)
    vehicle_vin_by_id: dict[Any, str | None] = {}
    for raw, canonical in zip(vehicles, vehicle_records):
        ident = _attr(raw, "id")
        if ident is not None:
            vehicle_vin_by_id[ident] = canonical.vin
    return CanonicalPolicyContent(
        identity=_identity_from_policy(policy, policy_number=policy_number),
        term=_term_from_policy(policy),
        named_insured=_named_insured_from_policy(policy),
        premium=_premium_from_record(policy),
        vehicles=vehicle_records,
        drivers=tuple(_driver_from_record(item) for item in drivers),
        coverages=tuple(
            _coverage_from_record(item, vehicle_vin_by_id=vehicle_vin_by_id)
            for item in coverages
        ),
        additional_interests=tuple(
            _interest_from_record(item) for item in additional_interests
        ),
        product_extensions=_normalize_product_extensions(product_extensions),
    )


def content_to_dict(content: CanonicalPolicyContent) -> dict[str, Any]:
    """Full-replacement content dict. None means missing; [] means empty."""
    return {
        "identity": _canonical_value(_dataclass_dict(content.identity)),
        "term": _canonical_value(_dataclass_dict(content.term)),
        "named_insured": _canonical_value(_dataclass_dict(content.named_insured)),
        "premium": _canonical_value(_dataclass_dict(content.premium)),
        "vehicles": _sorted_collection(
            _canonical_value(_dataclass_dict(item)) for item in content.vehicles
        ),
        "drivers": _sorted_collection(
            _canonical_value(_dataclass_dict(item)) for item in content.drivers
        ),
        "coverages": _sorted_collection(
            _canonical_value(_dataclass_dict(item)) for item in content.coverages
        ),
        "additional_interests": _sorted_collection(
            _canonical_value(_dataclass_dict(item)) for item in content.additional_interests
        ),
        "product_extensions": _canonical_value(dict(content.product_extensions)),
    }


def _identity_from_dict(data: Mapping[str, Any]) -> CanonicalPolicyIdentity:
    return CanonicalPolicyIdentity(
        policy_number=_normalize_policy_number(data.get("policy_number")),
        carrier_name=_normalize_text(data.get("carrier_name")),
        underwriter_name=_normalize_text(data.get("underwriter_name")),
        naic_number=_normalize_text(data.get("naic_number")),
        account_type=_normalize_text(data.get("account_type")),
        state=_normalize_text(data.get("state")),
        financial_responsibility_name=_normalize_text(
            data.get("financial_responsibility_name")
        ),
    )


def _content_from_dict(data: Mapping[str, Any]) -> CanonicalPolicyContent:
    identity = _mapping(data.get("identity"), name="content.identity")
    term = _mapping(data.get("term"), name="content.term")
    named_insured = _mapping(data.get("named_insured"), name="content.named_insured")
    premium = _mapping(data.get("premium"), name="content.premium")
    return CanonicalPolicyContent(
        identity=_identity_from_dict(identity),
        term=CanonicalPolicyTerm(
            effective_date=_normalize_date(term.get("effective_date")),
            expiration_date=_normalize_date(term.get("expiration_date")),
        ),
        named_insured=CanonicalNamedInsured(
            insured_name=_normalize_text(named_insured.get("insured_name")),
            business_name=_normalize_text(named_insured.get("business_name")),
            insured_address=_normalize_text(named_insured.get("insured_address")),
            insured_city=_normalize_text(named_insured.get("insured_city")),
            insured_state_code=_normalize_text(named_insured.get("insured_state_code")),
            insured_zip=_normalize_text(named_insured.get("insured_zip")),
        ),
        premium=_premium_from_record(premium),
        vehicles=tuple(
            _vehicle_from_record(item)
            for item in _records(data.get("vehicles"), name="vehicles")
        ),
        drivers=tuple(
            _driver_from_record(item)
            for item in _records(data.get("drivers"), name="drivers")
        ),
        coverages=tuple(
            _coverage_from_record(item)
            for item in _records(data.get("coverages"), name="coverages")
        ),
        additional_interests=tuple(
            _interest_from_record(item)
            for item in _records(
                data.get("additional_interests"), name="additional_interests"
            )
        ),
        product_extensions=_normalize_product_extensions(data.get("product_extensions")),
    )


def draft_to_dict(draft: CanonicalPolicyDraft) -> dict[str, Any]:
    return {
        "version": draft.version,
        "tenant_id": draft.tenant_id,
        "source": provenance_to_dict(draft.source),
        "content": content_to_dict(draft.content),
    }


def snapshot_to_dict(snapshot: CanonicalPolicySnapshot) -> dict[str, Any]:
    return {
        "version": snapshot.version,
        "tenant_id": snapshot.tenant_id,
        "source": provenance_to_dict(snapshot.source),
        "content": content_to_dict(snapshot.content),
    }


def canonical_snapshot_json(snapshot: CanonicalPolicySnapshot) -> str:
    """Compact sorted-key UTF-8 JSON of policy content only."""
    if snapshot.version not in SUPPORTED_SNAPSHOT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported snapshot version: {snapshot.version!r}")
    return _json_text(content_to_dict(snapshot.content))


def canonical_snapshot_bytes(snapshot: CanonicalPolicySnapshot) -> bytes:
    return canonical_snapshot_json(snapshot).encode("utf-8")


def canonical_snapshot_hash(snapshot: CanonicalPolicySnapshot) -> str:
    """Lowercase SHA-256 of canonical content bytes. Accelerator only."""
    return hashlib.sha256(canonical_snapshot_bytes(snapshot)).hexdigest()


def draft_from_dict(data: Mapping[str, Any]) -> CanonicalPolicyDraft:
    payload = _mapping(data, name="draft")
    version = payload.get("version", DRAFT_VERSION)
    if version not in SUPPORTED_DRAFT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported draft version: {version!r}")
    return CanonicalPolicyDraft(
        version=version,
        tenant_id=_require_tenant_id(payload.get("tenant_id")),
        source=source_provenance(payload.get("source")),
        content=_content_from_dict(_mapping(payload.get("content"), name="content")),
    )


def snapshot_from_dict(data: Mapping[str, Any]) -> CanonicalPolicySnapshot:
    payload = _mapping(data, name="snapshot")
    version = payload.get("version", SNAPSHOT_VERSION)
    if version not in SUPPORTED_SNAPSHOT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported snapshot version: {version!r}")
    return CanonicalPolicySnapshot(
        version=version,
        tenant_id=_require_tenant_id(payload.get("tenant_id")),
        source=source_provenance(payload.get("source")),
        content=_content_from_dict(_mapping(payload.get("content"), name="content")),
    )


def snapshot_from_json(text: str) -> CanonicalPolicySnapshot:
    parsed = parse_canonical_json(text)
    if not isinstance(parsed, Mapping):
        raise CanonicalPolicyError("canonical snapshot JSON must be an object")
    return snapshot_from_dict(parsed)


def draft_from_normalized_payload(
    payload: Mapping[str, Any],
    *,
    source: SourceProvenance | Mapping[str, Any] | None = None,
    tenant_id: int | None = None,
) -> CanonicalPolicyDraft:
    """Build a draft from a source-normalized mapping.

    Expected payload shape (full replacement; omitted collections are empty)::

        {
          "version": "canonical-policy-draft/v1",  # optional
          "tenant_id": 7,
          "source": {...},  # optional when ``source=`` is passed
          "policy": {...},
          "vehicles": [...],
          "drivers": [...],
          "coverages": [...],
          "additional_interests": [...],
          "product_extensions": {"product.field": ...},
        }

    The adapter does not query a database, call a network service, mutate
    ``payload``, or run raw extraction normalization.
    """
    data = _mapping(payload, name="payload")
    version = data.get("version", DRAFT_VERSION)
    if version not in SUPPORTED_DRAFT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported draft version: {version!r}")
    resolved_tenant = data.get("tenant_id") if tenant_id is None else tenant_id
    resolved_source = source if source is not None else data.get("source")
    policy = _mapping(data.get("policy"), name="policy")

    if policy.get("carrier_name"):
        policy["naic_number"] = resolve_naic_number(
            explicit_naic=policy.get("naic_number"),
            carrier_name=policy.get("carrier_name"),
            underwriter_name=policy.get("underwriter_name"),
        )

    return CanonicalPolicyDraft(
        version=version,
        tenant_id=_require_tenant_id(resolved_tenant),
        source=source_provenance(resolved_source),
        content=_content_from_parts(
            policy=policy,
            vehicles=_records(data.get("vehicles"), name="vehicles"),
            drivers=_records(data.get("drivers"), name="drivers"),
            coverages=_records(data.get("coverages"), name="coverages"),
            additional_interests=_records(
                data.get("additional_interests"), name="additional_interests"
            ),
            product_extensions=data.get("product_extensions"),
            policy_number=policy.get("policy_number"),
        ),
    )


def snapshot_from_draft(draft: CanonicalPolicyDraft) -> CanonicalPolicySnapshot:
    if not isinstance(draft, CanonicalPolicyDraft):
        raise CanonicalPolicyError("snapshot_from_draft requires a CanonicalPolicyDraft")
    if draft.version not in SUPPORTED_DRAFT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported draft version: {draft.version!r}")
    return CanonicalPolicySnapshot(
        version=SNAPSHOT_VERSION,
        tenant_id=draft.tenant_id,
        source=draft.source,
        content=draft.content,
    )


def snapshot_from_policy_projection(
    policy: Any,
    tenant_id: int,
    provenance: SourceProvenance | Mapping[str, Any],
    *,
    vehicles: Sequence[Any] | None = None,
    drivers: Sequence[Any] | None = None,
    coverages: Sequence[Any] | None = None,
    additional_interests: Sequence[Any] | None = None,
    product_extensions: Any = None,
) -> CanonicalPolicySnapshot:
    """Map a loaded Policy-like projection into a snapshot.

    Pure projection input shape: ``policy`` is an object or mapping with scalar
    policy attributes. Child collections are taken from the explicit keyword
    arguments when provided; otherwise the adapter reads already-present
    ``policy.vehicles`` / ``drivers`` / ``coverages`` / ``additional_interests``
    attributes. The adapter performs no explicit database query and never
    infers ``tenant_id`` from ``Policy.id`` or any other policy field.
    Callers must pass already loaded or detached relationships (or explicit
    child collections). Accessing unloaded SQLAlchemy relationships can
    trigger implicit lazy loads.
    """
    if policy is None:
        raise CanonicalPolicyError("policy projection is required")
    resolved_vehicles = (
        _records(vehicles, name="vehicles")
        if vehicles is not None
        else _records(_attr(policy, "vehicles", default=()), name="vehicles")
    )
    resolved_drivers = (
        _records(drivers, name="drivers")
        if drivers is not None
        else _records(_attr(policy, "drivers", default=()), name="drivers")
    )
    resolved_coverages = (
        _records(coverages, name="coverages")
        if coverages is not None
        else _records(_attr(policy, "coverages", default=()), name="coverages")
    )
    resolved_interests = (
        _records(additional_interests, name="additional_interests")
        if additional_interests is not None
        else _records(
            _attr(policy, "additional_interests", default=()),
            name="additional_interests",
        )
    )
    return CanonicalPolicySnapshot(
        version=SNAPSHOT_VERSION,
        tenant_id=_require_tenant_id(tenant_id),
        source=source_provenance(provenance),
        content=_content_from_parts(
            policy=policy,
            vehicles=resolved_vehicles,
            drivers=resolved_drivers,
            coverages=resolved_coverages,
            additional_interests=resolved_interests,
            product_extensions=product_extensions,
            policy_number=_attr(policy, "policy_number"),
        ),
    )


def snapshot_to_policy_projection(snapshot: CanonicalPolicySnapshot) -> dict[str, Any]:
    """Return a pure dict compatible with the current Policy projection.

    Excludes customer/account/Party IDs, servicing assignments, derived display
    flags, classification metadata, confidence, audits, extraction extras,
    operational IDs, and provenance. Callers assign those explicitly outside
    this contract.
    """
    if not isinstance(snapshot, CanonicalPolicySnapshot):
        raise CanonicalPolicyError(
            "snapshot_to_policy_projection requires a CanonicalPolicySnapshot"
        )
    if snapshot.version not in SUPPORTED_SNAPSHOT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported snapshot version: {snapshot.version!r}")
    content = content_to_dict(snapshot.content)
    identity = content["identity"]
    term = content["term"]
    insured = content["named_insured"]
    premium = content["premium"]
    return {
        "policy": {
            "policy_number": identity["policy_number"],
            "carrier_name": identity["carrier_name"],
            "underwriter_name": identity["underwriter_name"],
            "naic_number": identity["naic_number"],
            "account_type": identity["account_type"],
            "state": identity["state"],
            "financial_responsibility_name": identity["financial_responsibility_name"],
            "effective_date": term["effective_date"],
            "expiration_date": term["expiration_date"],
            "insured_name": insured["insured_name"],
            "business_name": insured["business_name"],
            "insured_address": insured["insured_address"],
            "insured_city": insured["insured_city"],
            "insured_state_code": insured["insured_state_code"],
            "insured_zip": insured["insured_zip"],
            "premium": premium["display"],
            "premium_amount": premium["amount"],
            "premium_currency": premium["currency"],
        },
        "vehicles": content["vehicles"],
        "drivers": content["drivers"],
        "coverages": content["coverages"],
        "additional_interests": content["additional_interests"],
        "product_extensions": content["product_extensions"],
    }


def is_canonical_noop(
    existing: CanonicalPolicySnapshot,
    candidate: CanonicalPolicySnapshot,
) -> bool:
    """Return True when candidate is a canonical no-op against existing.

    Requires the same supported snapshot version, the same trusted tenant, and
    equal canonical content bytes. Hash is checked first as an accelerator;
    byte equality remains authoritative.
    """
    if not isinstance(existing, CanonicalPolicySnapshot) or not isinstance(
        candidate, CanonicalPolicySnapshot
    ):
        raise CanonicalPolicyError("is_canonical_noop requires two snapshots")
    if existing.version not in SUPPORTED_SNAPSHOT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported snapshot version: {existing.version!r}")
    if candidate.version not in SUPPORTED_SNAPSHOT_VERSIONS:
        raise CanonicalPolicyError(
            f"unsupported snapshot version: {candidate.version!r}"
        )
    if existing.version != candidate.version:
        return False
    if existing.tenant_id != candidate.tenant_id:
        return False
    if canonical_snapshot_hash(existing) != canonical_snapshot_hash(candidate):
        return False
    return canonical_snapshot_bytes(existing) == canonical_snapshot_bytes(candidate)
