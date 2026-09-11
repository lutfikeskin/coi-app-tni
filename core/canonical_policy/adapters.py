"""Adapters between canonical snapshots and operational policy payloads."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Mapping

from utils.naic_utils import resolve_naic_number

from .contract import (
    CanonicalPolicyContent,
    CanonicalPolicyDraft,
    CanonicalPolicySnapshot,
    DRAFT_VERSION,
    SNAPSHOT_VERSION,
    SUPPORTED_DRAFT_VERSIONS,
    SUPPORTED_SNAPSHOT_VERSIONS,
    SourceProvenance,
)
from .serialize import (
    _content_from_parts,
    _coverage_from_record,
    _driver_from_record,
    _interest_from_record,
    _named_insured_from_policy,
    _premium_from_record,
    _term_from_policy,
    _vehicle_from_record,
    content_to_dict,
    source_provenance,
)
from ._support import (
    CanonicalPolicyError,
    _attr,
    _mapping,
    _records,
    _require_tenant_id,
)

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
    return CanonicalPolicyDraft(
        version=version,
        tenant_id=_require_tenant_id(resolved_tenant),
        source=source_provenance(resolved_source),
        content=content_from_normalized_payload(data),
    )


def content_from_normalized_payload(data: Mapping[str, Any]) -> CanonicalPolicyContent:
    """Materialize full replacement content without inventing tenant/provenance."""
    policy = dict(_mapping(data.get("policy"), name="policy"))
    if policy.get("carrier_name"):
        policy["naic_number"] = resolve_naic_number(
            explicit_naic=policy.get("naic_number"),
            carrier_name=policy.get("carrier_name"),
            underwriter_name=policy.get("underwriter_name"),
        )
    return _content_from_parts(
        policy=policy,
        vehicles=_records(data.get("vehicles"), name="vehicles"),
        drivers=_records(data.get("drivers"), name="drivers"),
        coverages=_records(data.get("coverages"), name="coverages"),
        additional_interests=_records(data.get("additional_interests"), name="additional_interests"),
        product_extensions=data.get("product_extensions"),
        policy_number=policy.get("policy_number"),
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
    return content_to_policy_projection(snapshot.content)


def content_to_policy_projection(value: CanonicalPolicyContent) -> dict[str, Any]:
    """Use the same content mapping for review candidates and snapshot writes."""
    content = content_to_dict(value)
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
        "drivers": [asdict(driver) for driver in value.drivers],
        "coverages": content["coverages"],
        "additional_interests": content["additional_interests"],
        "product_extensions": content["product_extensions"],
    }
