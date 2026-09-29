"""Opaque database-backed browser session lifecycle."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session, joinedload

from core.application.authorization import UserRole, capabilities_for_role
from core.database import WebSession


@dataclass(frozen=True)
class CreatedWebSession:
    id: int
    raw_token: str
    csrf_token: str
    absolute_expires_at: datetime


@dataclass(frozen=True)
class ResolvedWebSession:
    id: int
    app_user_id: int
    email: str
    role: UserRole
    csrf_token: str
    absolute_expires_at: datetime
    recently_authenticated_at: datetime

    @property
    def capabilities(self):
        return capabilities_for_role(self.role)


class WebSessionService:
    def __init__(
        self,
        session: Session,
        *,
        absolute_hours: int = 8,
        idle_minutes: int = 60,
    ) -> None:
        self.session = session
        self.absolute_hours = absolute_hours
        self.idle_minutes = idle_minutes

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("ascii")).hexdigest()

    def create(
        self,
        app_user_id: int,
        *,
        now: datetime | None = None,
        rotated_from_id: int | None = None,
        authenticated_at: datetime | None = None,
    ) -> CreatedWebSession:
        timestamp = now or datetime.utcnow()
        # When the identity provider reports when the person actually signed
        # in, recent-auth checks use that time instead of session creation.
        recent_auth = min(authenticated_at, timestamp) if authenticated_at else timestamp
        raw_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        row = WebSession(
            app_user_id=app_user_id,
            token_hash=self.hash_token(raw_token),
            csrf_token=csrf_token,
            created_at=timestamp,
            last_seen_at=timestamp,
            idle_expires_at=timestamp + timedelta(minutes=self.idle_minutes),
            absolute_expires_at=timestamp + timedelta(hours=self.absolute_hours),
            recently_authenticated_at=recent_auth,
            rotated_from_id=rotated_from_id,
        )
        self.session.add(row)
        self.session.flush()
        return CreatedWebSession(
            id=int(row.id),
            raw_token=raw_token,
            csrf_token=csrf_token,
            absolute_expires_at=row.absolute_expires_at,
        )

    def resolve(
        self,
        raw_token: str | None,
        *,
        now: datetime | None = None,
        touch: bool = True,
    ) -> ResolvedWebSession | None:
        """Resolve a session cookie; ``touch=False`` authenticates without extending idle time."""
        if not raw_token:
            return None
        timestamp = now or datetime.utcnow()
        row = (
            self.session.query(WebSession)
            .options(joinedload(WebSession.app_user))
            .filter(WebSession.token_hash == self.hash_token(raw_token))
            .one_or_none()
        )
        if row is None or row.revoked_at is not None:
            return None
        if row.idle_expires_at <= timestamp or row.absolute_expires_at <= timestamp:
            return None
        user = row.app_user
        if user is None or user.status != "approved":
            return None
        try:
            role = UserRole.normalize(user.role)
        except ValueError:
            return None
        if role not in {UserRole.OPERATOR, UserRole.ADMIN}:
            return None

        if touch and row.last_seen_at <= timestamp - timedelta(minutes=1):
            row.last_seen_at = timestamp
            row.idle_expires_at = min(
                timestamp + timedelta(minutes=self.idle_minutes),
                row.absolute_expires_at,
            )

        return ResolvedWebSession(
            id=int(row.id),
            app_user_id=int(user.id),
            email=str(user.email),
            role=role,
            csrf_token=str(row.csrf_token),
            absolute_expires_at=row.absolute_expires_at,
            recently_authenticated_at=row.recently_authenticated_at,
        )

    def revoke(self, row: WebSession, reason: str, *, now: datetime | None = None) -> None:
        if row.revoked_at is None:
            row.revoked_at = now or datetime.utcnow()
            row.revoked_reason = reason[:64]

    def revoke_by_id(
        self,
        session_id: int,
        reason: str,
        *,
        now: datetime | None = None,
    ) -> bool:
        row = self.session.get(WebSession, session_id)
        if row is None or row.revoked_at is not None:
            return False
        self.revoke(row, reason, now=now)
        return True

    def revoke_all_for_user(
        self,
        app_user_id: int,
        reason: str,
        *,
        now: datetime | None = None,
    ) -> int:
        timestamp = now or datetime.utcnow()
        return (
            self.session.query(WebSession)
            .filter(WebSession.app_user_id == app_user_id, WebSession.revoked_at.is_(None))
            .update(
                {WebSession.revoked_at: timestamp, WebSession.revoked_reason: reason[:64]},
                synchronize_session=False,
            )
        )

    @staticmethod
    def validate_csrf(session: ResolvedWebSession, supplied_token: str | None) -> bool:
        return bool(supplied_token) and hmac.compare_digest(session.csrf_token, supplied_token)
