"""Link a Bitrix user to a TNI Ops user with a one-time code.

A signed-in user gets a short code in TNI Ops and sends it to the bot from
Bitrix, which proves one person controls both accounts. Emails are never
matched: the email on a Bitrix profile can be changed by its owner or by a
Bitrix administrator.

Codes are 8 characters from an alphabet without look-alikes, valid for ten
minutes, stored only as a hash, and used once. A Bitrix user can be linked to
one TNI Ops user at a time.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import or_
from sqlalchemy.orm import Session

from core.application.audit_telemetry_support import record_audit
from core.application.authorization import (
    Capability,
    UserRole,
    capabilities_for_role,
    require_capability,
)
from core.application.context import RequestContext
from core.audit import AuditActor
from core.bitrix_bot_models import BitrixBotConversation, BitrixBotLink, BitrixBotState
from core.database import AppUser

CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 8
CODE_TTL = timedelta(minutes=10)

LinkOutcome = Literal["linked", "invalid", "taken", "not_allowed"]
# Anything shaped like a code: 8 characters from CODE_ALPHABET with optional
# spaces or hyphens anywhere between them ("ABCD-2345", "ABCD  2345", "AB-CD-23-45").
# Shared by normalize_code and codes_in so every spelling that could link (or be
# read in a group and retyped) is cancelled at once.
_CODE_PATTERN = rf"[{CODE_ALPHABET}](?:[- ]*[{CODE_ALPHABET}]){{{CODE_LENGTH - 1}}}"
_CODE_SHAPE = re.compile(rf"(?<![0-9A-Z])(?=({_CODE_PATTERN})(?![0-9A-Z]))", re.IGNORECASE)
_CODE_EXACT = re.compile(rf"^{_CODE_PATTERN}$", re.IGNORECASE)


@dataclass(frozen=True)
class LinkStatus:
    linked: bool
    linked_at: datetime | None
    code_expires_at: datetime | None


def normalize_code(value: str) -> str | None:
    """``abcd-2345``, ``ABCD 2345`` and ``AB-CD-23-45`` become ``ABCD2345``; anything else is None."""

    stripped = value.strip().upper()
    if _CODE_EXACT.fullmatch(stripped) is None:
        return None
    return stripped.replace("-", "").replace(" ", "")


def codes_in(text: str) -> frozenset[str]:
    """Every possible link code written anywhere in ``text``, normalized."""

    found = (normalize_code(match.group(1)) for match in _CODE_SHAPE.finditer(text))
    return frozenset(code for code in found if code)


def cancel_codes(
    session: Session, *, tenant_id: int, codes: frozenset[str], now: datetime | None = None
) -> int:
    """Cancel pending codes that other people have seen. Returns how many were cancelled."""

    if not codes:
        return 0
    rows = (
        session.query(BitrixBotLink)
        .filter(
            BitrixBotLink.tenant_id == tenant_id,
            BitrixBotLink.code_hash.in_([_hash(code) for code in codes]),
        )
        .with_for_update()
        .all()
    )
    for row in rows:
        row.code_hash = row.code_expires_at = None
        row.updated_at = now or datetime.utcnow()
    session.flush()
    return len(rows)


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def _hash(code: str) -> str:
    return hashlib.sha256(f"bitrix-link:{code}".encode()).hexdigest()


def _tenant(context: RequestContext) -> int:
    return int(context.tenant_id or 1)


def _own_row(session: Session, context: RequestContext, *, lock: bool = False):
    query = session.query(BitrixBotLink).filter_by(
        tenant_id=_tenant(context), user_id=int(context.user_id)
    )
    if lock:
        query = query.with_for_update()
    return query.one_or_none()


def forget_conversations(session: Session, link_id: int) -> None:
    """Start fresh in every Bitrix chat: the old conversations stay in the assistant."""

    session.query(BitrixBotConversation).filter_by(link_id=link_id).delete(
        synchronize_session=False
    )


def _audit(session: Session, action: str, actor: AuditActor | None, user_id: int, correlation):
    record_audit(
        session,
        action,
        category="agent",
        outcome="success",
        actor=actor,
        correlation_id=correlation,
        object_type="app_user",
        object_id=user_id,
        metadata={"source": "bitrix"},
        commit=False,
    )


def link_status(session: Session, context: RequestContext, now: datetime | None = None):
    now = now or datetime.utcnow()
    row = _own_row(session, context)
    if row is None:
        return LinkStatus(linked=False, linked_at=None, code_expires_at=None)
    pending = row.code_expires_at if row.code_expires_at and row.code_expires_at > now else None
    return LinkStatus(
        linked=row.bitrix_user_id is not None, linked_at=row.linked_at, code_expires_at=pending
    )


def create_link_code(
    session: Session, context: RequestContext, now: datetime | None = None
) -> tuple[str, datetime]:
    """A new code for the caller, replacing any earlier one. Returns the code and its expiry."""

    require_capability(context, Capability.AGENT_USE)
    now = now or datetime.utcnow()
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    row = _own_row(session, context, lock=True)
    if row is None:
        row = BitrixBotLink(
            tenant_id=_tenant(context), user_id=int(context.user_id), created_at=now
        )
        session.add(row)
    row.code_hash, row.code_expires_at = _hash(code), now + CODE_TTL
    row.updated_at = now
    session.flush()
    _audit(
        session, "agent.bitrix_link_code", context.actor, context.user_id, context.correlation_id
    )
    return format_code(code), row.code_expires_at


def link_by_code(
    session: Session,
    *,
    tenant_id: int,
    bitrix_user_id: str,
    code_text: str,
    now: datetime | None = None,
) -> LinkOutcome:
    """Link ``bitrix_user_id`` to whoever created this code. The code is used up either way."""

    now = now or datetime.utcnow()
    code = normalize_code(code_text)
    if code is None:
        return "invalid"
    row = (
        session.query(BitrixBotLink)
        .filter_by(tenant_id=tenant_id, code_hash=_hash(code))
        .with_for_update()
        .one_or_none()
    )
    if row is None or row.code_expires_at is None or row.code_expires_at <= now:
        return "invalid"
    row.code_hash = row.code_expires_at = None
    row.updated_at = now
    user = session.get(AppUser, row.user_id)
    allowed = (
        user is not None
        and user.status == "approved"
        and Capability.AGENT_USE in capabilities_for_role(user.role)
    )
    if not allowed:
        session.flush()
        return "not_allowed"
    holder = (
        session.query(BitrixBotLink.id)
        .filter(
            BitrixBotLink.tenant_id == tenant_id,
            BitrixBotLink.bitrix_user_id == str(bitrix_user_id),
            BitrixBotLink.id != row.id,
        )
        .first()
    )
    if holder is not None:
        session.flush()
        return "taken"
    if row.bitrix_user_id != str(bitrix_user_id):
        # A different Bitrix account starts fresh conversations.
        forget_conversations(session, row.id)
        _forget_bitrix_user(user, row.bitrix_user_id)
    row.bitrix_user_id = str(bitrix_user_id)
    row.linked_at = now
    _record_bitrix_user(session, user, str(bitrix_user_id))
    session.flush()
    actor = AuditActor(user_id=user.id, email=user.email or "", role=user.role or "user")
    _audit(session, "agent.bitrix_linked", actor, user.id, None)
    return "linked"


def unlink(session: Session, context: RequestContext, now: datetime | None = None) -> bool:
    """Remove the caller's link and any pending code. True if a Bitrix account was linked."""

    row = _own_row(session, context, lock=True)
    if row is None:
        return False
    was_linked = row.bitrix_user_id is not None
    user = session.get(AppUser, row.user_id)
    if user is not None:
        _forget_bitrix_user(user, row.bitrix_user_id)
    row.bitrix_user_id = row.code_hash = row.code_expires_at = None
    row.linked_at = None
    forget_conversations(session, row.id)
    row.updated_at = now or datetime.utcnow()
    session.flush()
    if was_linked:
        _audit(
            session, "agent.bitrix_unlinked", context.actor, context.user_id, context.correlation_id
        )
    return was_linked


def _record_bitrix_user(session: Session, user: AppUser, bitrix_user_id: str) -> None:
    """Note the linked Bitrix account on the user, so tools that take "me" can find them.

    The Bitrix sync's email match stays authoritative: a user it already matched, or
    an id it gave someone else, is left alone.
    """

    if user.bitrix_user_id:
        return
    held = session.query(AppUser.id).filter(AppUser.bitrix_user_id == bitrix_user_id).first()
    if held is None:
        user.bitrix_user_id = bitrix_user_id


def _forget_bitrix_user(user: AppUser, bitrix_user_id: str | None) -> None:
    """Drop the Bitrix account a link is leaving, so the next link can be recorded.

    If the Bitrix sync had matched the same account, its next run records it again.
    """

    if bitrix_user_id and user.bitrix_user_id == bitrix_user_id:
        user.bitrix_user_id = None


def active_link(session: Session, *, tenant_id: int, bitrix_user_id: str):
    """The link for this Bitrix user, or None."""

    return (
        session.query(BitrixBotLink)
        .filter_by(tenant_id=tenant_id, bitrix_user_id=str(bitrix_user_id))
        .one_or_none()
    )


# Bitrix-only people ----------------------------------------------------------
#
# An admin adds a Bitrix user by id. That creates an approved TNI Ops user with
# the ``chat`` role and a reserved address no sign-in can match (".invalid" is
# reserved, RFC 2606), linked to the Bitrix user without a code. Web sessions
# refuse the ``chat`` role, so these people reach the assistant only in Bitrix.

CHAT_EMAIL_DOMAIN = "bitrix.invalid"
MemberOutcome = Literal["added", "exists", "taken", "invalid"]


@dataclass(frozen=True)
class ChatMember:
    user_id: int
    bitrix_user_id: str
    name: str
    added_at: datetime | None


def chat_email(bitrix_user_id: str) -> str:
    return f"bitrix-{bitrix_user_id}@{CHAT_EMAIL_DOMAIN}"


def valid_bitrix_user_id(value: str) -> str | None:
    cleaned = value.strip()
    if not cleaned.isdigit() or len(cleaned) > 12 or int(cleaned) <= 0:
        return None
    return str(int(cleaned))


def chat_members(session: Session, context: RequestContext) -> list[ChatMember]:
    require_capability(context, Capability.ADMIN_USERS)
    rows = (
        session.query(AppUser, BitrixBotLink)
        .join(BitrixBotLink, BitrixBotLink.user_id == AppUser.id)
        .filter(
            BitrixBotLink.tenant_id == _tenant(context),
            BitrixBotLink.bitrix_user_id.isnot(None),
            AppUser.role == UserRole.CHAT.value,
            AppUser.status == "approved",
        )
        .order_by(AppUser.name, AppUser.id)
        .all()
    )
    return [
        ChatMember(
            user_id=user.id,
            bitrix_user_id=str(link.bitrix_user_id),
            name=user.name or f"Bitrix user {link.bitrix_user_id}",
            added_at=link.linked_at,
        )
        for user, link in rows
    ]


def add_chat_member(
    session: Session,
    context: RequestContext,
    *,
    bitrix_user_id: str,
    name: str,
    now: datetime | None = None,
) -> MemberOutcome:
    """Let a Bitrix user use the bot without a TNI Ops sign-in."""

    require_capability(context, Capability.ADMIN_USERS)
    now = now or datetime.utcnow()
    bitrix_id = valid_bitrix_user_id(bitrix_user_id)
    if bitrix_id is None:
        return "invalid"
    tenant = _tenant(context)
    holder = active_link(session, tenant_id=tenant, bitrix_user_id=bitrix_id)
    if holder is not None:
        owner = session.get(AppUser, holder.user_id)
        if owner is not None and owner.role == UserRole.CHAT.value and owner.status == "approved":
            return "exists"
        # Linked to someone who signs in to TNI Ops: they unlink first.
        return "taken"
    email = chat_email(bitrix_id)
    user = session.query(AppUser).filter(AppUser.email == email).one_or_none()
    if user is None:
        user = AppUser(email=email, created_at=now)
        session.add(user)
    user.name = name.strip()[:120] or f"Bitrix user {bitrix_id}"
    user.domain = CHAT_EMAIL_DOMAIN
    user.role = UserRole.CHAT.value
    user.status = "approved"
    user.approved_by = context.actor.email if context.actor else None
    user.approved_at = now
    user.updated_at = now
    session.flush()
    link = (
        session.query(BitrixBotLink)
        .filter_by(tenant_id=tenant, user_id=user.id)
        .with_for_update()
        .one_or_none()
    )
    if link is None:
        link = BitrixBotLink(tenant_id=tenant, user_id=user.id, created_at=now)
        session.add(link)
    link.bitrix_user_id = bitrix_id
    link.code_hash = link.code_expires_at = None
    link.linked_at = link.updated_at = now
    _record_bitrix_user(session, user, bitrix_id)
    session.flush()
    forget_conversations(session, link.id)
    _audit(
        session,
        "agent.bitrix_chat_member_added",
        context.actor,
        user.id,
        context.correlation_id,
    )
    return "added"


def remove_chat_member(
    session: Session, context: RequestContext, user_id: int, now: datetime | None = None
) -> bool:
    """Stop a Bitrix-only person using the bot; a reply in progress stops too."""

    require_capability(context, Capability.ADMIN_USERS)
    now = now or datetime.utcnow()
    user = session.get(AppUser, user_id)
    if user is None or user.role != UserRole.CHAT.value:
        return False
    user.status = "denied"
    # Only the bot gave a chat user its Bitrix id (its address never matches the sync).
    user.bitrix_user_id = None
    user.updated_at = now
    link = (
        session.query(BitrixBotLink)
        .filter_by(tenant_id=_tenant(context), user_id=user.id)
        .with_for_update()
        .one_or_none()
    )
    if link is not None:
        link.bitrix_user_id = link.linked_at = None
        link.updated_at = now
        forget_conversations(session, link.id)
    session.flush()
    _audit(
        session,
        "agent.bitrix_chat_member_removed",
        context.actor,
        user.id,
        context.correlation_id,
    )
    return True


# Daily summary profiles ----------------------------------------------------
#
# An admin chooses, per linked person, which daily summary they get (see
# core/application/agent/daily_summary/profiles.py). The bot posts it on weekday
# mornings to everyone whose profile is set to agent_manager or full; nobody gets
# the post by default, admins included.

SUMMARY_PROFILES = ("none", "agent_manager", "full")
POSTED_PROFILES = ("agent_manager", "full")


@dataclass(frozen=True)
class SummaryPerson:
    user_id: int
    name: str
    bitrix_user_id: str
    role: str
    # None keeps the default: full for admins, none for everyone else.
    profile: str | None


def summary_people(session: Session, context: RequestContext) -> list[SummaryPerson]:
    """Everyone the bot answers: TNI Ops users who linked Bitrix and Bitrix-only people."""

    require_capability(context, Capability.ADMIN_USERS)
    rows = (
        session.query(AppUser, BitrixBotLink)
        .join(BitrixBotLink, BitrixBotLink.user_id == AppUser.id)
        .filter(
            BitrixBotLink.tenant_id == _tenant(context),
            BitrixBotLink.bitrix_user_id.isnot(None),
            AppUser.status == "approved",
        )
        .order_by(AppUser.name, AppUser.email, AppUser.id)
        .all()
    )
    return [
        SummaryPerson(
            user_id=user.id,
            name=user.name
            or (
                f"Bitrix user {link.bitrix_user_id}"
                if user.role == UserRole.CHAT.value
                else user.email or f"User {user.id}"
            ),
            bitrix_user_id=str(link.bitrix_user_id),
            role=user.role or "",
            profile=link.summary_profile,
        )
        for user, link in rows
    ]


def set_summary_profile(
    session: Session,
    context: RequestContext,
    user_id: int,
    profile: str | None,
    now: datetime | None = None,
) -> bool:
    """Set the person's summary profile; None returns them to the default."""

    require_capability(context, Capability.ADMIN_USERS)
    if profile is not None and profile not in SUMMARY_PROFILES:
        return False
    link = (
        session.query(BitrixBotLink)
        .filter_by(tenant_id=_tenant(context), user_id=user_id)
        .with_for_update()
        .one_or_none()
    )
    if link is None or link.bitrix_user_id is None:
        return False
    link.summary_profile = profile
    link.updated_at = now or datetime.utcnow()
    session.flush()
    record_audit(
        session,
        "agent.bitrix_summary_profile_set",
        category="agent",
        outcome="success",
        actor=context.actor,
        correlation_id=context.correlation_id,
        object_type="app_user",
        object_id=user_id,
        metadata={"source": "bitrix", "profile": profile or "default"},
        commit=False,
    )
    return True


@dataclass(frozen=True)
class SummaryRecipient:
    link_id: int
    user_id: int
    email: str
    role: str
    approved: bool
    bitrix_user_id: str
    posted_on: date | None


def summary_recipients(session: Session, *, tenant_id: int, day: date) -> list[SummaryRecipient]:
    """People due the morning summary for ``day``: a profile set, not yet sent today."""

    rows = (
        session.query(AppUser, BitrixBotLink)
        .join(BitrixBotLink, BitrixBotLink.user_id == AppUser.id)
        .filter(
            BitrixBotLink.tenant_id == tenant_id,
            BitrixBotLink.bitrix_user_id.isnot(None),
            BitrixBotLink.summary_profile.in_(POSTED_PROFILES),
            or_(
                BitrixBotLink.summary_posted_on.is_(None),
                BitrixBotLink.summary_posted_on < day,
            ),
            AppUser.status == "approved",
        )
        .order_by(BitrixBotLink.id)
        .all()
    )
    return [
        SummaryRecipient(
            link_id=link.id,
            user_id=user.id,
            email=user.email or "",
            role=user.role or "",
            approved=True,
            bitrix_user_id=str(link.bitrix_user_id),
            posted_on=link.summary_posted_on,
        )
        for user, link in rows
    ]


def claim_summary_post(session: Session, *, link_id: int, day: date) -> bool:
    """Mark ``day``'s post as this person's before sending it: only one claim wins."""

    claimed = (
        session.query(BitrixBotLink)
        .filter(
            BitrixBotLink.id == link_id,
            or_(
                BitrixBotLink.summary_posted_on.is_(None),
                BitrixBotLink.summary_posted_on < day,
            ),
        )
        .update({BitrixBotLink.summary_posted_on: day}, synchronize_session=False)
    )
    return claimed == 1


def release_summary_post(
    session: Session, *, link_id: int, day: date, previous: date | None
) -> None:
    """A post that could not be sent: free ``day`` again so the next try sends it."""

    session.query(BitrixBotLink).filter_by(id=link_id, summary_posted_on=day).update(
        {BitrixBotLink.summary_posted_on: previous}, synchronize_session=False
    )


def summary_post_enabled(session: Session, *, tenant_id: int) -> bool:
    """Whether the weekday morning summary goes out: the admins' switch, on until turned off."""

    row = (
        session.query(BitrixBotState.summary_post_enabled)
        .filter_by(tenant_id=tenant_id)
        .one_or_none()
    )
    return True if row is None else bool(row[0])


def set_summary_post(
    session: Session, context: RequestContext, enabled: bool, now: datetime | None = None
) -> None:
    """Turn the weekday morning summary on or off for everyone; /summary still works."""

    require_capability(context, Capability.ADMIN_USERS)
    now = now or datetime.utcnow()
    tenant_id = _tenant(context)
    state = session.query(BitrixBotState).filter_by(tenant_id=tenant_id).with_for_update().first()
    if state is None:
        # The bot creates this row on its first poll; the switch may come first.
        state = BitrixBotState(tenant_id=tenant_id)
        session.add(state)
    state.summary_post_enabled = enabled
    state.updated_at = now
    session.flush()
    record_audit(
        session,
        "agent.bitrix_summary_post_set",
        category="agent",
        outcome="success",
        actor=context.actor,
        correlation_id=context.correlation_id,
        object_type="bitrix_bot",
        object_id=tenant_id,
        metadata={"source": "bitrix", "enabled": enabled},
        commit=False,
    )
