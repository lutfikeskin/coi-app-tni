"""Canonical snapshot/draft serialization, hashing, and no-op equality.

The record builders behind content_from_normalized_payload live in
policyextract.model.from_payload and are re-exported here for compatibility.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from policyextract.model.from_payload import (
    _content_from_parts,
    _coverage_from_record,
    _coverage_limits,
    _driver_from_record,
    _identity_from_policy,
    _interest_from_record,
    _named_insured_from_policy,
    _premium_from_record,
    _term_from_policy,
    _vehicle_from_record,
)

from ._support import (
    CanonicalPolicyError,
    _canonical_value,
    _dataclass_dict,
    _json_text,
    _mapping,
    _normalize_date,
    _normalize_policy_number,
    _normalize_product_extensions,
    _normalize_sha256,
    _normalize_text,
    _optional_id,
    _records,
    _require_tenant_id,
    _sorted_collection,
    parse_canonical_json,
)
from .contract import (
    DRAFT_VERSION,
    SNAPSHOT_VERSION,
    SUPPORTED_DRAFT_VERSIONS,
    SUPPORTED_SNAPSHOT_VERSIONS,
    CanonicalNamedInsured,
    CanonicalPolicyContent,
    CanonicalPolicyDraft,
    CanonicalPolicyIdentity,
    CanonicalPolicySnapshot,
    CanonicalPolicyTerm,
    SourceProvenance,
)

__all__ = [
    "_content_from_parts",
    "_coverage_from_record",
    "_coverage_limits",
    "_driver_from_record",
    "_identity_from_policy",
    "_interest_from_record",
    "_named_insured_from_policy",
    "_premium_from_record",
    "_term_from_policy",
    "_vehicle_from_record",
    "canonical_snapshot_bytes",
    "canonical_snapshot_hash",
    "canonical_snapshot_json",
    "content_to_dict",
    "draft_from_dict",
    "draft_to_dict",
    "is_canonical_noop",
    "provenance_to_dict",
    "snapshot_from_dict",
    "snapshot_from_json",
    "snapshot_to_dict",
    "source_provenance",
    "stored_snapshot_is_canonical_noop",
]


def source_provenance(
    value: SourceProvenance | Mapping[str, Any] | None,
) -> SourceProvenance:
    if isinstance(value, SourceProvenance):
        return value
    data = _mapping(value, name="source")
    if not data:
        raise CanonicalPolicyError("source provenance is required")
    occurred_at = data.get("occurred_at")
    if isinstance(occurred_at, (datetime, date)):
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
        extraction_run_id=_optional_id(data.get("extraction_run_id"), name="extraction_run_id"),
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
        financial_responsibility_name=_normalize_text(data.get("financial_responsibility_name")),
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
            _vehicle_from_record(item) for item in _records(data.get("vehicles"), name="vehicles")
        ),
        drivers=tuple(
            _driver_from_record(item) for item in _records(data.get("drivers"), name="drivers")
        ),
        coverages=tuple(
            _coverage_from_record(item)
            for item in _records(data.get("coverages"), name="coverages")
        ),
        additional_interests=tuple(
            _interest_from_record(item)
            for item in _records(data.get("additional_interests"), name="additional_interests")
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
        raise CanonicalPolicyError(f"unsupported snapshot version: {candidate.version!r}")
    if existing.version != candidate.version:
        return False
    if existing.tenant_id != candidate.tenant_id:
        return False
    if canonical_snapshot_hash(existing) != canonical_snapshot_hash(candidate):
        return False
    return canonical_snapshot_bytes(existing) == canonical_snapshot_bytes(candidate)


def stored_snapshot_is_canonical_noop(stored: Any, candidate: CanonicalPolicySnapshot) -> bool:
    """Return True when persisted snapshot content matches candidate content bytes.

    ``PolicyRevision.canonical_snapshot`` stores content-only JSON (the same
    bytes as ``canonical_snapshot_bytes``), not a full snapshot envelope.
    """

    if not isinstance(stored, Mapping):
        return False
    try:
        stored_bytes = json.dumps(
            dict(stored),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return False
    if candidate.version not in SUPPORTED_SNAPSHOT_VERSIONS:
        raise CanonicalPolicyError(f"unsupported snapshot version: {candidate.version!r}")
    return stored_bytes == canonical_snapshot_bytes(candidate)
