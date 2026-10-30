"""Bitrix premium preview cache keyed by web session."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from core.contact_points import ContactPointInput
from integrations.bitrix.cancellation_import import (
    BitrixCancellationPreview,
    BitrixCancellationRow,
)
from integrations.bitrix.contact_import import BitrixContactPreview, BitrixContactRow
from integrations.bitrix.premium_import import BitrixPremiumMatch, BitrixPremiumRecord

PREVIEW_TTL = timedelta(minutes=30)
PREVIEW_KEY_PREFIX = "coi:bitrix-preview:"
CONTACT_PREVIEW_KEY_PREFIX = "coi:bitrix-contact-preview:"
CANCELLATION_PREVIEW_KEY_PREFIX = "coi:bitrix-cancellation-preview:"


@dataclass(frozen=True)
class StoredBitrixPreview:
    preview_token: str
    matches: list[BitrixPremiumMatch]
    criteria: dict[str, Any]
    fetched_at: datetime


def serialize_match(match: BitrixPremiumMatch) -> dict[str, Any]:
    record = match.bitrix
    return {
        "status": match.status,
        "reason": match.reason,
        "policy_id": match.policy_id,
        "local_policy_number": match.local_policy_number,
        "local_premium": match.local_premium,
        "premium_changed": match.premium_changed,
        "premium_protected": match.premium_protected,
        "links_policy": match.links_policy,
        "policy_version": match.policy_version,
        "bitrix": {
            "deal_id": record.deal_id,
            "policy_number": record.policy_number,
            "premium": record.premium,
            "premium_amount": record.premium_amount,
            "premium_currency": record.premium_currency,
            "has_premium": record.has_premium,
            "expiration_date": record.expiration_date,
            "carrier_id": record.carrier_id,
            "carrier_name": record.carrier_name,
            "stage_id": record.stage_id,
            "stage_name": record.stage_name,
            "contact_id": record.contact_id,
            "sales_manager_id": record.sales_manager_id,
            "responsible_agent_id": record.responsible_agent_id,
            "contact_email": record.contact_email,
            "sales_manager_name": record.sales_manager_name,
            "responsible_agent_name": record.responsible_agent_name,
            "contact_lookup_ok": record.contact_lookup_ok,
            "user_lookup_ok": record.user_lookup_ok,
        },
    }


def deserialize_match(payload: dict[str, Any]) -> BitrixPremiumMatch:
    bitrix = payload["bitrix"]
    return BitrixPremiumMatch(
        status=str(payload["status"]),
        reason=str(payload["reason"]),
        bitrix=BitrixPremiumRecord(
            deal_id=str(bitrix["deal_id"]),
            policy_number=str(bitrix["policy_number"]),
            premium=str(bitrix.get("premium") or ""),
            premium_amount=str(bitrix.get("premium_amount") or ""),
            premium_currency=str(bitrix.get("premium_currency") or ""),
            has_premium=bool(bitrix.get("has_premium")),
            expiration_date=bitrix.get("expiration_date"),
            carrier_id=bitrix.get("carrier_id"),
            carrier_name=bitrix.get("carrier_name"),
            stage_id=bitrix.get("stage_id"),
            stage_name=bitrix.get("stage_name"),
            contact_id=bitrix.get("contact_id"),
            sales_manager_id=bitrix.get("sales_manager_id"),
            responsible_agent_id=bitrix.get("responsible_agent_id"),
            contact_email=bitrix.get("contact_email"),
            sales_manager_name=bitrix.get("sales_manager_name"),
            responsible_agent_name=bitrix.get("responsible_agent_name"),
            contact_lookup_ok=bool(bitrix.get("contact_lookup_ok")),
            user_lookup_ok=bool(bitrix.get("user_lookup_ok")),
        ),
        policy_id=payload.get("policy_id"),
        local_policy_number=payload.get("local_policy_number"),
        local_premium=payload.get("local_premium"),
        premium_changed=bool(payload.get("premium_changed")),
        premium_protected=bool(payload.get("premium_protected")),
        links_policy=bool(payload.get("links_policy")),
        policy_version=(
            int(payload["policy_version"]) if payload.get("policy_version") is not None else None
        ),
    )


class BitrixPreviewBackend(Protocol):
    """Minimal key/value interface; a sync ``redis.Redis`` client satisfies it."""

    def get(self, key: str) -> str | bytes | None: ...

    def set(self, key: str, value: str, ex: int | None = None) -> object: ...

    def delete(self, key: str) -> object: ...


class _MemoryBackend:
    """Process-local backend for local development and tests only."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._values.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        with self._lock:
            self._values[key] = value

    def delete(self, key: str) -> None:
        with self._lock:
            self._values.pop(key, None)


class BitrixPreviewStore:
    """Bitrix preview cache keyed by web session.

    Production passes a Redis client so every web process sees the same
    preview; without one, previews live in this process only.
    """

    def __init__(
        self,
        *,
        ttl: timedelta = PREVIEW_TTL,
        backend: BitrixPreviewBackend | None = None,
    ) -> None:
        self._ttl = ttl
        self._backend: BitrixPreviewBackend = backend if backend is not None else _MemoryBackend()

    @staticmethod
    def _key(web_session_id: int) -> str:
        return f"{PREVIEW_KEY_PREFIX}{int(web_session_id)}"

    def put(
        self,
        web_session_id: int,
        matches: list[BitrixPremiumMatch],
        *,
        criteria: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> StoredBitrixPreview:
        fetched_at = now or datetime.utcnow()
        token = str(uuid.uuid4())
        payload = {
            "preview_token": token,
            "matches": [serialize_match(match) for match in matches],
            "criteria": dict(criteria or {}),
            "fetched_at": fetched_at.isoformat(),
        }
        self._backend.set(
            self._key(web_session_id),
            json.dumps(payload),
            ex=max(1, int(self._ttl.total_seconds())),
        )
        return StoredBitrixPreview(
            preview_token=token,
            matches=list(matches),
            criteria=dict(criteria or {}),
            fetched_at=fetched_at,
        )

    def get(
        self,
        web_session_id: int,
        *,
        now: datetime | None = None,
    ) -> StoredBitrixPreview | None:
        raw = self._backend.get(self._key(web_session_id))
        if raw is None:
            return None
        payload = json.loads(raw)
        fetched_at = datetime.fromisoformat(str(payload["fetched_at"]))
        current = now or datetime.utcnow()
        if current - fetched_at > self._ttl:
            self.clear(web_session_id)
            return None
        return StoredBitrixPreview(
            preview_token=str(payload["preview_token"]),
            matches=[deserialize_match(item) for item in payload["matches"]],
            criteria=dict(payload.get("criteria") or {}),
            fetched_at=fetched_at,
        )

    def clear(self, web_session_id: int) -> None:
        self._backend.delete(self._key(web_session_id))


@dataclass(frozen=True)
class StoredBitrixContactPreview:
    preview_token: str
    preview: BitrixContactPreview


def serialize_contact_row(row: BitrixContactRow) -> dict[str, Any]:
    return {
        "policy_id": row.policy_id,
        "policy_version": row.policy_version,
        "policy_number": row.policy_number,
        "insured_name": row.insured_name,
        "deal_id": row.deal_id,
        "customer_id": row.customer_id,
        "status": row.status,
        "reason": row.reason,
        "contact_id": row.contact_id,
        "contact_name": row.contact_name,
        "first_name": row.first_name,
        "last_name": row.last_name,
        "points": [
            {
                "kind": point.kind,
                "value": point.value,
                "normalized_value": point.normalized_value,
                "label": point.label,
            }
            for point in row.points
        ],
        "name_differs": row.name_differs,
    }


def deserialize_contact_row(payload: dict[str, Any]) -> BitrixContactRow:
    return BitrixContactRow(
        policy_id=int(payload["policy_id"]),
        policy_version=int(payload["policy_version"]),
        policy_number=str(payload.get("policy_number") or ""),
        insured_name=str(payload.get("insured_name") or ""),
        deal_id=payload.get("deal_id"),
        customer_id=(
            int(payload["customer_id"]) if payload.get("customer_id") is not None else None
        ),
        status=str(payload["status"]),
        reason=payload.get("reason"),
        contact_id=payload.get("contact_id"),
        contact_name=str(payload.get("contact_name") or ""),
        first_name=str(payload.get("first_name") or ""),
        last_name=str(payload.get("last_name") or ""),
        points=tuple(
            ContactPointInput(
                kind=str(point["kind"]),
                value=str(point["value"]),
                normalized_value=str(point["normalized_value"]),
                label=point.get("label"),
            )
            for point in payload.get("points") or []
        ),
        name_differs=bool(payload.get("name_differs")),
    )


class BitrixContactPreviewStore:
    """Bitrix contact-import preview cache keyed by web session (same rules as premiums)."""

    def __init__(
        self,
        *,
        ttl: timedelta = PREVIEW_TTL,
        backend: BitrixPreviewBackend | None = None,
    ) -> None:
        self._ttl = ttl
        self._backend: BitrixPreviewBackend = backend if backend is not None else _MemoryBackend()

    @staticmethod
    def _key(web_session_id: int) -> str:
        return f"{CONTACT_PREVIEW_KEY_PREFIX}{int(web_session_id)}"

    def put(self, web_session_id: int, preview: BitrixContactPreview) -> StoredBitrixContactPreview:
        token = str(uuid.uuid4())
        payload = {
            "preview_token": token,
            "rows": [serialize_contact_row(row) for row in preview.rows],
            "complete": preview.complete,
            "created_at": preview.created_at.isoformat(),
        }
        self._backend.set(
            self._key(web_session_id),
            json.dumps(payload),
            ex=max(1, int(self._ttl.total_seconds())),
        )
        return StoredBitrixContactPreview(preview_token=token, preview=preview)

    def get(
        self, web_session_id: int, *, now: datetime | None = None
    ) -> StoredBitrixContactPreview | None:
        raw = self._backend.get(self._key(web_session_id))
        if raw is None:
            return None
        payload = json.loads(raw)
        created_at = datetime.fromisoformat(str(payload["created_at"]))
        if (now or datetime.utcnow()) - created_at > self._ttl:
            self.clear(web_session_id)
            return None
        return StoredBitrixContactPreview(
            preview_token=str(payload["preview_token"]),
            preview=BitrixContactPreview(
                rows=tuple(deserialize_contact_row(item) for item in payload["rows"]),
                complete=bool(payload.get("complete")),
                created_at=created_at,
            ),
        )

    def clear(self, web_session_id: int) -> None:
        self._backend.delete(self._key(web_session_id))


@dataclass(frozen=True)
class StoredBitrixCancellationPreview:
    preview_token: str
    preview: BitrixCancellationPreview


def serialize_cancellation_row(row: BitrixCancellationRow) -> dict[str, Any]:
    return {
        "policy_id": row.policy_id,
        "policy_version": row.policy_version,
        "policy_number": row.policy_number,
        "insured_name": row.insured_name,
        "deal_id": row.deal_id,
        "status": row.status,
        "cancel_date": row.cancel_date.isoformat() if row.cancel_date else None,
        "reason_code": row.reason_code,
        "bitrix_reason_text": row.bitrix_reason_text,
        "default_comment": row.default_comment,
        "review_reason": row.review_reason,
    }


def deserialize_cancellation_row(payload: dict[str, Any]) -> BitrixCancellationRow:
    cancel_date = payload.get("cancel_date")
    return BitrixCancellationRow(
        policy_id=int(payload["policy_id"]),
        policy_version=int(payload["policy_version"]),
        policy_number=str(payload.get("policy_number") or ""),
        insured_name=str(payload.get("insured_name") or ""),
        deal_id=str(payload["deal_id"]),
        status=str(payload["status"]),
        cancel_date=date.fromisoformat(cancel_date) if cancel_date else None,
        reason_code=payload.get("reason_code"),
        bitrix_reason_text=str(payload.get("bitrix_reason_text") or ""),
        default_comment=str(payload.get("default_comment") or ""),
        review_reason=payload.get("review_reason"),
    )


class BitrixCancellationPreviewStore:
    """Bitrix cancellation-import preview cache keyed by web session."""

    def __init__(
        self,
        *,
        ttl: timedelta = PREVIEW_TTL,
        backend: BitrixPreviewBackend | None = None,
    ) -> None:
        self._ttl = ttl
        self._backend: BitrixPreviewBackend = backend if backend is not None else _MemoryBackend()

    @staticmethod
    def _key(web_session_id: int) -> str:
        return f"{CANCELLATION_PREVIEW_KEY_PREFIX}{int(web_session_id)}"

    def put(
        self, web_session_id: int, preview: BitrixCancellationPreview
    ) -> StoredBitrixCancellationPreview:
        token = str(uuid.uuid4())
        payload = {
            "preview_token": token,
            "rows": [serialize_cancellation_row(row) for row in preview.rows],
            "canceled_deals": preview.canceled_deals,
            "unmatched_deals": preview.unmatched_deals,
            "complete": preview.complete,
            "created_at": preview.created_at.isoformat(),
        }
        self._backend.set(
            self._key(web_session_id),
            json.dumps(payload),
            ex=max(1, int(self._ttl.total_seconds())),
        )
        return StoredBitrixCancellationPreview(preview_token=token, preview=preview)

    def get(
        self, web_session_id: int, *, now: datetime | None = None
    ) -> StoredBitrixCancellationPreview | None:
        raw = self._backend.get(self._key(web_session_id))
        if raw is None:
            return None
        payload = json.loads(raw)
        created_at = datetime.fromisoformat(str(payload["created_at"]))
        if (now or datetime.utcnow()) - created_at > self._ttl:
            self.clear(web_session_id)
            return None
        return StoredBitrixCancellationPreview(
            preview_token=str(payload["preview_token"]),
            preview=BitrixCancellationPreview(
                rows=tuple(deserialize_cancellation_row(item) for item in payload["rows"]),
                canceled_deals=int(payload.get("canceled_deals") or 0),
                unmatched_deals=int(payload.get("unmatched_deals") or 0),
                complete=bool(payload.get("complete")),
                created_at=created_at,
            ),
        )

    def clear(self, web_session_id: int) -> None:
        self._backend.delete(self._key(web_session_id))
