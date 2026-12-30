"""Build canonical policy content from a source-normalized mapping."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any

from policyextract._util.naic import normalize_naic, resolve_naic_number

from ._support import (
    _attr,
    _first_present,
    _mapping,
    _normalize_bool,
    _normalize_date,
    _normalize_int,
    _normalize_policy_number,
    _normalize_premium,
    _normalize_product_extensions,
    _normalize_text,
    _normalize_vin,
    _records,
)
from .content import (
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

_NAMESPACE_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_FIELD_TOKEN_RE = re.compile(r"^[a-z0-9_]+$")


def _has_extension_content(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_has_extension_content(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return len(value) > 0
    return True


def flatten_product_data_to_extensions(
    product_data: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Flatten nested ``product_data`` into namespaced ``product_extensions`` keys.

    Example: ``{"general_liability": {"coverage_trigger": "occurrence"}}`` ->
    ``{"general_liability.coverage_trigger": "occurrence"}``.
    """
    if not isinstance(product_data, Mapping):
        return {}
    flattened: dict[str, Any] = {}
    for raw_namespace, section in product_data.items():
        if not isinstance(raw_namespace, str):
            continue
        namespace = raw_namespace.strip().lower()
        if not _NAMESPACE_TOKEN_RE.fullmatch(namespace):
            continue
        if isinstance(section, Mapping):
            for raw_field, value in section.items():
                if not isinstance(raw_field, str):
                    continue
                field = raw_field.strip().lower()
                if not _FIELD_TOKEN_RE.fullmatch(field):
                    continue
                if not _has_extension_content(value):
                    continue
                flattened[f"{namespace}.{field}"] = (
                    value.strip() if isinstance(value, str) else copy.deepcopy(value)
                )
        elif _has_extension_content(section):
            flattened[f"{namespace}.value"] = (
                section.strip() if isinstance(section, str) else copy.deepcopy(section)
            )
    return flattened


def content_from_normalized_payload(data: Mapping[str, Any]) -> CanonicalPolicyContent:
    """Materialize full replacement content without inventing tenant/provenance."""
    policy = dict(_mapping(data.get("policy"), name="policy"))
    if "naic_number" in policy:
        policy["naic_number"] = normalize_naic(policy["naic_number"])
    elif policy.get("carrier_name"):
        policy["naic_number"] = resolve_naic_number(
            explicit_naic=policy.get("naic_number"),
            carrier_name=policy.get("carrier_name"),
            underwriter_name=policy.get("underwriter_name"),
        )
    flattened_product_data = flatten_product_data_to_extensions(data.get("product_data"))
    explicit_extensions = data.get("product_extensions")
    if explicit_extensions is None:
        merged_extensions: Any = flattened_product_data
    elif isinstance(explicit_extensions, Mapping):
        merged_extensions = {**flattened_product_data, **explicit_extensions}
    else:
        merged_extensions = explicit_extensions
    return _content_from_parts(
        policy=policy,
        vehicles=_records(data.get("vehicles"), name="vehicles"),
        drivers=_records(data.get("drivers"), name="drivers"),
        coverages=_records(data.get("coverages"), name="coverages"),
        additional_interests=_records(
            data.get("additional_interests"), name="additional_interests"
        ),
        product_extensions=merged_extensions,
        policy_number=policy.get("policy_number"),
    )


def _vehicle_from_record(record: Any) -> CanonicalVehicle:
    return CanonicalVehicle(
        year=_normalize_int(_attr(record, "year")),
        make=_normalize_text(_attr(record, "make")),
        model=_normalize_text(_attr(record, "model")),
        vin=_normalize_vin(_attr(record, "vin")),
        gvw=_normalize_int(_attr(record, "gvw")),
        vehicle_type=_normalize_text(
            _first_present(_attr(record, "vehicle_type"), _attr(record, "type"))
        ),
        chassis=_normalize_text(_attr(record, "chassis")),
        body=_normalize_text(_attr(record, "body")),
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
    display = _normalize_text(_first_present(_attr(record, "display"), _attr(record, "premium")))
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
            _coverage_from_record(item, vehicle_vin_by_id=vehicle_vin_by_id) for item in coverages
        ),
        additional_interests=tuple(_interest_from_record(item) for item in additional_interests),
        product_extensions=_normalize_product_extensions(product_extensions),
    )
