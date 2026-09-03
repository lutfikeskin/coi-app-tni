"""Append-only certificate/document issuance records and legacy import."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.application.identity_service import DEFAULT_TENANT_ID
from core.collection_compare import additional_interest_compare_sig
from core.database import (
    AdditionalInterest,
    AppUser,
    Customer,
    DocumentIssuance,
    Policy,
)
from modules.coi.holders import build_full_address

DOCUMENT_KIND_CERTIFICATE = "certificate_of_insurance"
DOCUMENT_KIND_NO_LOSS = "no_loss_statement"
DOCUMENT_KIND_CANCELLATION = "cancellation_request"
LEGACY_SOURCE_TABLE = "coi_issuances"
LEGACY_SOURCE_ONLY_COLUMNS = frozenset({"policy_number", "insured_name"})
SOURCE_TO_TARGET_TABLES = {LEGACY_SOURCE_TABLE: DocumentIssuance.__tablename__}
TARGET_TO_SOURCE_TABLES = {target: source for source, target in SOURCE_TO_TARGET_TABLES.items()}


def holder_name_key(name: str | None) -> str:
    return additional_interest_compare_sig(
        {"name": name or "", "address": "", "interest_type": ""}
    )[0]


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if value is None or value == "":
        return datetime.utcnow()
    text = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return datetime.utcnow()


def _present_ids(session: Session, model) -> set[int]:
    rows = session.execute(select(model.id)).scalars().all()
    return {int(row) for row in rows}


def issuance_values_from_legacy_row(
    row: dict[str, Any],
    *,
    policy_ids: set[int],
    customer_ids: set[int],
    additional_interest_ids: set[int],
    actor_ids: set[int],
) -> dict[str, Any]:
    """Map a Streamlit-era ``coi_issuances`` row onto ``document_issuances``."""
    policy_id = _as_int(row.get("policy_id"))
    customer_id = _as_int(row.get("customer_id"))
    additional_interest_id = _as_int(row.get("additional_interest_id"))
    actor_user_id = _as_int(row.get("actor_user_id"))
    holder_name = str(row.get("holder_name") or "").strip()
    channel = str(row.get("delivery_channel") or "").strip() or "single_pdf"
    return {
        "id": _as_int(row.get("id")),
        "tenant_id": DEFAULT_TENANT_ID,
        "issued_at": _as_datetime(row.get("issued_at")),
        "policy_id": policy_id if policy_id in policy_ids else None,
        "customer_id": customer_id if customer_id in customer_ids else None,
        "additional_interest_id": (
            additional_interest_id if additional_interest_id in additional_interest_ids else None
        ),
        "holder_name": holder_name,
        "holder_name_key": str(row.get("holder_name_key") or "").strip()
        or holder_name_key(holder_name),
        "holder_address": str(row.get("holder_address") or "").strip() or None,
        "interest_type": str(row.get("interest_type") or "").strip() or None,
        "document_kind": DOCUMENT_KIND_CERTIFICATE,
        "delivery_channel": channel,
        "batch_uuid": str(row.get("batch_uuid") or "").strip() or None,
        "actor_user_id": actor_user_id if actor_user_id in actor_ids else None,
        "actor_email": str(row.get("actor_email") or "").strip() or None,
        "correlation_id": str(row.get("correlation_id") or "").strip() or None,
        "source_table": LEGACY_SOURCE_TABLE,
    }


def import_legacy_issuance_rows(
    session: Session,
    rows: list[dict[str, Any]],
    *,
    apply: bool,
) -> dict[str, int]:
    """Insert missing legacy issuance rows. Idempotent on preserved source ids."""
    existing_ids = _present_ids(session, DocumentIssuance)
    policy_ids = _present_ids(session, Policy)
    customer_ids = _present_ids(session, Customer)
    additional_interest_ids = _present_ids(session, AdditionalInterest)
    actor_ids = _present_ids(session, AppUser)
    created = 0
    skipped_existing = 0
    missing_holder = 0
    dropped_interest_fk = 0
    for row in rows:
        values = issuance_values_from_legacy_row(
            row,
            policy_ids=policy_ids,
            customer_ids=customer_ids,
            additional_interest_ids=additional_interest_ids,
            actor_ids=actor_ids,
        )
        source_id = values.get("id")
        if not values["holder_name"]:
            missing_holder += 1
            continue
        if source_id is not None and int(source_id) in existing_ids:
            skipped_existing += 1
            continue
        if _as_int(row.get("additional_interest_id")) is not None and values[
            "additional_interest_id"
        ] is None:
            dropped_interest_fk += 1
        if apply:
            session.add(DocumentIssuance(**values))
            if source_id is not None:
                existing_ids.add(int(source_id))
        created += 1
    if apply:
        session.flush()
    return {
        "source_rows": len(rows),
        "created": created,
        "skipped_existing": skipped_existing,
        "missing_holder": missing_holder,
        "dropped_interest_fk": dropped_interest_fk,
    }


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
        tenant_id=DEFAULT_TENANT_ID,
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
    )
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
    )


def holder_issuance_counts(session: Session, policy_id: int) -> list[tuple[str, int]]:
    """Return (holder_name_key, print_count) for one policy, highest first."""
    rows = session.execute(
        select(DocumentIssuance.holder_name_key, func.count(DocumentIssuance.id))
        .where(
            DocumentIssuance.policy_id == policy_id,
            DocumentIssuance.document_kind == DOCUMENT_KIND_CERTIFICATE,
        )
        .group_by(DocumentIssuance.holder_name_key)
        .order_by(func.count(DocumentIssuance.id).desc())
    ).all()
    return [(str(key), int(count)) for key, count in rows]


def full_holder_address(
    address: str = "",
    city: str = "",
    state: str = "",
    zip_code: str = "",
) -> str:
    return build_full_address(address, city, state, zip_code)
