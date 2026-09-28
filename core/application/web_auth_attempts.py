"""One-time, browser-bound Google OIDC authorization attempts."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from core.database import WebAuthAttempt


@dataclass(frozen=True)
class CreatedAuthAttempt:
    state: str
    browser_binding: str
    code_verifier: str
    code_challenge: str
    nonce: str
    return_to: str


@dataclass(frozen=True)
class ConsumedAuthAttempt:
    code_verifier: str
    nonce: str
    return_to: str


class WebAuthAttemptService:
    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    def create(
        self,
        *,
        return_to: str,
        now: datetime | None = None,
        ttl_minutes: int = 10,
    ) -> CreatedAuthAttempt:
        timestamp = now or datetime.utcnow()
        state = secrets.token_urlsafe(32)
        binding = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        nonce = secrets.token_urlsafe(32)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        self.session.add(
            WebAuthAttempt(
                state_hash=self._hash(state),
                binding_hash=self._hash(binding),
                code_verifier=verifier,
                nonce=nonce,
                return_to=return_to,
                created_at=timestamp,
                expires_at=timestamp + timedelta(minutes=ttl_minutes),
            )
        )
        self.session.flush()
        return CreatedAuthAttempt(
            state=state,
            browser_binding=binding,
            code_verifier=verifier,
            code_challenge=challenge,
            nonce=nonce,
            return_to=return_to,
        )

    def purge_expired(
        self,
        *,
        now: datetime | None = None,
        grace: timedelta = timedelta(hours=1),
    ) -> int:
        """Delete attempts whose expiry passed more than ``grace`` ago.

        Both consumed and abandoned attempts carry ``expires_at``, so one
        sweep bounds the table regardless of whether sign-in completed.
        """
        timestamp = now or datetime.utcnow()
        deleted = (
            self.session.query(WebAuthAttempt)
            .filter(WebAuthAttempt.expires_at < timestamp - grace)
            .delete(synchronize_session=False)
        )
        return int(deleted or 0)

    def consume(
        self,
        *,
        state: str | None,
        browser_binding: str | None,
        now: datetime | None = None,
    ) -> ConsumedAuthAttempt | None:
        if not state or not browser_binding:
            return None
        timestamp = now or datetime.utcnow()
        row = (
            self.session.query(WebAuthAttempt)
            .filter(WebAuthAttempt.state_hash == self._hash(state))
            .one_or_none()
        )
        if row is None or row.consumed_at is not None or row.expires_at <= timestamp:
            return None
        if not secrets.compare_digest(row.binding_hash, self._hash(browser_binding)):
            return None
        row.consumed_at = timestamp
        return ConsumedAuthAttempt(
            code_verifier=str(row.code_verifier),
            nonce=str(row.nonce),
            return_to=str(row.return_to),
        )
