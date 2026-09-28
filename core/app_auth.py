from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from core.database import AppUser

ROLE_ADMIN = "admin"
ROLE_USER = "user"
STATUS_APPROVED = "approved"
STATUS_PENDING = "pending"
STATUS_DENIED = "denied"


class IdentityRebindError(ValueError):
    """A verified Google identity matched an account bound to a different subject."""


@dataclass(frozen=True)
class AuthConfig:
    admin_emails: set[str]
    auto_approved_domains: set[str]


def parse_csv_config(value: str | Iterable[str] | None) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        raw_parts = value.replace(";", ",").split(",")
    else:
        raw_parts = []
        for item in value:
            raw_parts.extend(str(item).replace(";", ",").split(","))
    return {part.strip().lower() for part in raw_parts if part and part.strip()}


def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def email_domain(email: str | None) -> str:
    normalized = normalize_email(email)
    if "@" not in normalized:
        return ""
    return normalized.rsplit("@", 1)[1]


def is_admin_email(email: str | None, admin_emails: set[str]) -> bool:
    return normalize_email(email) in {normalize_email(e) for e in admin_emails}


def is_auto_approved_domain(email: str | None, domains: set[str]) -> bool:
    domain = email_domain(email)
    return bool(domain and domain in {d.lstrip("@").lower() for d in domains})


def get_or_create_login_user(
    session: Session,
    *,
    email: str,
    name: str | None = None,
    google_subject: str | None = None,
    google_issuer: str | None = None,
    config: AuthConfig,
) -> AppUser:
    normalized = normalize_email(email)
    if not normalized:
        raise ValueError("Google login did not provide an email address.")

    now = datetime.utcnow()
    subject = (google_subject or "").strip() or None
    issuer = (google_issuer or "").strip() or None
    user = None
    if subject:
        user = session.query(AppUser).filter(AppUser.google_subject == subject).one_or_none()
    if user is None:
        user = session.query(AppUser).filter(AppUser.email == normalized).one_or_none()
        if (
            user is not None
            and subject
            and (user.google_subject or "").strip()
            and user.google_subject != subject
        ):
            # An address can be reissued to a new person. Their new Google
            # identity must not inherit the old account by email match alone.
            raise IdentityRebindError(
                "This email address is already linked to a different Google identity."
            )
    if user is None:
        user = AppUser(
            email=normalized,
            name=(name or "").strip() or None,
            domain=email_domain(normalized),
            role=ROLE_USER,
            status=STATUS_PENDING,
            created_at=now,
        )
        session.add(user)

    if subject and user.email != normalized:
        collision = (
            session.query(AppUser)
            .filter(
                AppUser.email == normalized,
                AppUser.id != user.id,
            )
            .one_or_none()
        )
        if collision is not None:
            raise ValueError("Google identity email is already linked to another app user.")
        user.email = normalized

    user.name = (name or "").strip() or user.name
    if subject:
        user.google_subject = subject
        user.google_issuer = issuer
    user.domain = email_domain(normalized)
    user.last_login_at = now
    user.last_seen_at = now
    user.updated_at = now

    if is_admin_email(normalized, config.admin_emails):
        user.role = ROLE_ADMIN
        user.status = STATUS_APPROVED
        user.approved_by = "ADMIN_EMAILS"
        user.approved_at = user.approved_at or now
    else:
        user.role = ROLE_USER
        if user.status != STATUS_DENIED and is_auto_approved_domain(
            normalized, config.auto_approved_domains
        ):
            user.status = STATUS_APPROVED
            user.approved_by = "AUTO_APPROVED_DOMAINS"
            user.approved_at = user.approved_at or now
        elif not user.status:
            user.status = STATUS_PENDING

    session.commit()
    session.refresh(user)
    return user


def approve_user(session: Session, *, user_id: int, approved_by: str) -> AppUser:
    user = session.query(AppUser).filter(AppUser.id == user_id).one()
    now = datetime.utcnow()
    user.status = STATUS_APPROVED
    user.approved_by = normalize_email(approved_by) or approved_by
    user.approved_at = now
    user.updated_at = now
    session.commit()
    session.refresh(user)
    return user


def deny_user(session: Session, *, user_id: int, denied_by: str) -> AppUser:
    user = session.query(AppUser).filter(AppUser.id == user_id).one()
    user.status = STATUS_DENIED
    user.approved_by = normalize_email(denied_by) or denied_by
    user.updated_at = datetime.utcnow()
    session.commit()
    session.refresh(user)
    return user


def list_users_by_status(session: Session, status: str) -> list[AppUser]:
    return (
        session.query(AppUser)
        .filter(AppUser.status == status)
        .order_by(AppUser.created_at.asc(), AppUser.email.asc())
        .all()
    )


def list_recent_app_users(session: Session, *, limit: int = 25) -> list[AppUser]:
    return (
        session.query(AppUser)
        .order_by(AppUser.last_seen_at.desc().nullslast(), AppUser.created_at.desc())
        .limit(limit)
        .all()
    )
