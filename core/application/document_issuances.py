"""Append-only certificate and document issuance records."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from core.application.coi_snapshots import PrintedPolicy
from core.application.identity_service import DEFAULT_TENANT_ID
from core.collection_compare import additional_interest_compare_sig
from core.database import (
    CoiIssuancePolicy,
    DocumentIssuance,
    Policy,
)
from modules.coi.holders import build_full_address
from policyextract._util.policy_number import normalize_policy_number_for_matching

DOCUMENT_KIND_CERTIFICATE = "certificate_of_insurance"
DOCUMENT_KIND_NO_LOSS = "no_loss_statement"
DOCUMENT_KIND_CANCELLATION = "cancellation_request"


def holder_name_key(name: str | None) -> str:
    return additional_interest_compare_sig(
        {"name": name or "", "address": "", "interest_type": ""}
    )[0]


def record_document_issuance(
    session: Session,
    *,
    policy: Policy,
    document_kind: str,
    holder_name: str,
    holder_address: str | None = None,
    interest_type: str | None = None,
    additional_interest_id: int | None = None,
    delivery_channel: str,
    batch_uuid: str | None = None,
    actor_user_id: int | None = None,
    actor_email: str | None = None,
    correlation_id: str | None = None,
    issued_at: datetime | None = None,
    content_sha256: str | None = None,
    tenant_id: int = DEFAULT_TENANT_ID,
    policies: tuple[PrintedPolicy, ...] = (),
) -> DocumentIssuance:
    """Record one delivered/printed document of any kind."""
    name = str(holder_name or "").strip()
    if not name:
        raise ValueError("Holder name is required.")
    kind = str(document_kind or "").strip()
    if not kind:
        raise ValueError("Document kind is required.")
    channel = str(delivery_channel or "").strip()
    if not channel:
        raise ValueError("Delivery channel is required.")
    row = DocumentIssuance(
        tenant_id=tenant_id,
        issued_at=issued_at or datetime.utcnow(),
        policy_id=policy.id,
        customer_id=policy.customer_id,
        additional_interest_id=additional_interest_id,
        holder_name=name,
        holder_name_key=holder_name_key(name),
        holder_address=(str(holder_address or "").strip() or None),
        interest_type=(str(interest_type or "").strip() or None),
        document_kind=kind,
        delivery_channel=channel,
        batch_uuid=batch_uuid,
        actor_user_id=actor_user_id,
        actor_email=actor_email,
        correlation_id=correlation_id,
        source_table=None,
        content_sha256=content_sha256,
    )
    if kind == DOCUMENT_KIND_CERTIFICATE:
        row.coi_policies = [
            CoiIssuancePolicy(tenant_id=tenant_id, **asdict(line)) for line in policies
        ] or [
            # Legacy jobs and direct historical imports only identify the anchor.
            CoiIssuancePolicy(
                tenant_id=tenant_id,
                policy_id=policy.id,
                policy_number=policy.policy_number,
                policy_number_key=normalize_policy_number_for_matching(policy.policy_number),
            )
        ]
    session.add(row)
    session.flush()
    return row


def record_certificate_issuance(
    session: Session,
    *,
    policy: Policy,
    holder_name: str,
    holder_address: str | None,
    interest_type: str | None,
    additional_interest_id: int | None,
    delivery_channel: str,
    batch_uuid: str | None = None,
    actor_user_id: int | None = None,
    actor_email: str | None = None,
    correlation_id: str | None = None,
    issued_at: datetime | None = None,
    content_sha256: str | None = None,
    tenant_id: int = DEFAULT_TENANT_ID,
    policies: tuple[PrintedPolicy, ...] = (),
) -> DocumentIssuance:
    """Record one delivered certificate. Duplicates are intentional (count prints)."""
    return record_document_issuance(
        session,
        policy=policy,
        document_kind=DOCUMENT_KIND_CERTIFICATE,
        holder_name=holder_name,
        holder_address=holder_address,
        interest_type=interest_type,
        additional_interest_id=additional_interest_id,
        delivery_channel=delivery_channel,
        batch_uuid=batch_uuid,
        actor_user_id=actor_user_id,
        actor_email=actor_email,
        correlation_id=correlation_id,
        issued_at=issued_at,
        content_sha256=content_sha256,
        tenant_id=tenant_id,
        policies=policies,
    )


def issuance_history(session, *, tenant_id, policy_ids=None, certificates_only=True):
    """One result per delivery. Fall back to the anchor only for unsnapshotted rows."""
    doc = DocumentIssuance
    query = (
        session.query(doc)
        .filter(doc.tenant_id == tenant_id)
        .options(
            selectinload(doc.coi_policies),
            joinedload(doc.policy).load_only(Policy.policy_number, Policy.insured_name),
        )
    )
    if certificates_only:
        query = query.filter(doc.document_kind == DOCUMENT_KIND_CERTIFICATE)
    if policy_ids is not None:
        query = query.filter(
            or_(
                doc.coi_policies.any(CoiIssuancePolicy.policy_id.in_(policy_ids)),
                ~doc.coi_policies.any() & doc.policy_id.in_(policy_ids),
            )
        )
    return query


def issuance_policies(row):
    """Distinct contributors in ACORD order, including deleted policies."""
    if row.coi_policies:
        return tuple(
            dict.fromkeys((line.policy_id, line.policy_number) for line in row.coi_policies)
        )
    return ((row.policy_id, row.policy.policy_number),) if row.policy else ()


def issuance_numbers(row):
    return ", ".join(number for _, number in issuance_policies(row))


def holder_issuance_counts(session: Session, policy_id: int) -> list[tuple[str, int]]:
    """Return (holder_name_key, print_count) for one policy, highest first."""
    rows = (
        issuance_history(session, tenant_id=DEFAULT_TENANT_ID, policy_ids=[policy_id])
        .with_entities(DocumentIssuance.holder_name_key, func.count(DocumentIssuance.id))
        .group_by(DocumentIssuance.holder_name_key)
        .order_by(func.count(DocumentIssuance.id).desc())
        .all()
    )
    return [(str(key), int(count)) for key, count in rows]


def full_holder_address(
    address: str = "",
    city: str = "",
    state: str = "",
    zip_code: str = "",
) -> str:
    return build_full_address(address, city, state, zip_code)
