"""Bitrix premium preview cache keyed by web session."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from integrations.bitrix.premium_import import BitrixPremiumMatch, BitrixPremiumRecord

PREVIEW_TTL = timedelta(minutes=30)
PREVIEW_KEY_PREFIX = "coi:bitrix-preview:"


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
