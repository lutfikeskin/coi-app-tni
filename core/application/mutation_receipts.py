"""Persistent idempotency receipts for synchronous application mutations."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any

from sqlalchemy.orm import Session

from core.application.errors import ApplicationValidationError, FieldError, IdempotencyConflictError
from core.database import ApiMutationReceipt


_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def request_fingerprint(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class MutationClaim:
    receipt: ApiMutationReceipt
    replayed: bool


class MutationReceiptService:
    def __init__(self, session: Session, *, actor_user_id: int):
        self.session = session
        self.actor_user_id = int(actor_user_id)

    def claim(self, *, scope: str, idempotency_key: str, fingerprint: str) -> MutationClaim:
        key = (idempotency_key or "").strip()
        if not _KEY_PATTERN.fullmatch(key):
            raise ApplicationValidationError(
                "A valid idempotency key is required.",
                field_errors=(FieldError("idempotency_key", "Use 8–128 safe characters."),),
            )
        existing = (
            self.session.query(ApiMutationReceipt)
            .filter_by(actor_user_id=self.actor_user_id, scope=scope, idempotency_key=key)
            .one_or_none()
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise IdempotencyConflictError(
                    "The idempotency key was already used for different mutation data."
                )
            return MutationClaim(receipt=existing, replayed=True)
        receipt = ApiMutationReceipt(
            actor_user_id=self.actor_user_id,
            scope=scope,
            idempotency_key=key,
            request_fingerprint=fingerprint,
            result_json={},
        )
        self.session.add(receipt)
        self.session.flush()
        return MutationClaim(receipt=receipt, replayed=False)

    def complete(self, receipt: ApiMutationReceipt, result: dict[str, Any]) -> None:
        receipt.result_json = dict(result)
        self.session.flush()
