"""Received Bitrix events, and the poller's place in Bitrix's event queue.

Bitrix acknowledges events only when the next poll passes the offset, so the
poller stores each batch's inbox rows and the new offset in one transaction:
a crash either loses neither or keeps both. Rows are then answered
separately, one at a time per Bitrix user, under a lease so a crashed
process's rows are picked up again.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from core.bitrix_bot_models import BitrixBotCard, BitrixBotInbox, BitrixBotState
from integrations.bitrix.bot_client import BotEvent

ROW_LEASE_SECONDS = 180  # longer than the assistant's 120-second reply deadline
MAX_ATTEMPTS = 3
TEXT_RETENTION = timedelta(days=1)
ROW_RETENTION = timedelta(days=7)
LINK_INVALID = "bitrix_bot.link_invalid"
MAX_STORED_TEXT = 20_000


class LeaseLostError(RuntimeError):
    """Another bot process holds the poller lease."""


@dataclass(frozen=True)
class Lease:
    held: bool
    offset: int | None = None


@dataclass(frozen=True)
class BotStatus:
    last_poll_at: datetime | None
    pending_count: int


def bot_status(session: Session, *, tenant_id: int) -> BotStatus:
    """Last successful poll time and current pending inbox count for ``tenant_id``."""

    last_poll_at = (
        session.query(BitrixBotState.last_poll_at).filter_by(tenant_id=tenant_id).scalar()
    )
    pending_count = int(
        session.query(func.count(BitrixBotInbox.id))
        .filter(BitrixBotInbox.tenant_id == tenant_id, BitrixBotInbox.status == "pending")
        .scalar()
        or 0
    )
    return BotStatus(last_poll_at=last_poll_at, pending_count=pending_count)


@dataclass(frozen=True)
class InboxItem:
    id: int
    tenant_id: int
    event_id: str
    kind: str
    message_id: str | None
    dialog_id: str
    bitrix_user_id: str
    is_private: bool
    text: str
    received_at: datetime
    attempts: int


def _item(row: BitrixBotInbox) -> InboxItem:
    return InboxItem(
        id=row.id,
        tenant_id=row.tenant_id,
        event_id=row.bitrix_event_id,
        kind=row.kind,
        message_id=row.bitrix_message_id,
        dialog_id=row.dialog_id,
        bitrix_user_id=row.bitrix_user_id,
        is_private=bool(row.is_private),
        text=row.text or "",
        received_at=row.received_at,
        attempts=row.attempts,
    )


def _state(session: Session, tenant_id: int, now: datetime) -> BitrixBotState:
    row = session.query(BitrixBotState).filter_by(tenant_id=tenant_id).with_for_update().first()
    if row is None:
        row = BitrixBotState(tenant_id=tenant_id, updated_at=now)
        session.add(row)
        session.flush()
    return row


def take_lease(
    session: Session, *, tenant_id: int, owner: str, bot_id: int, now: datetime, seconds: int
) -> Lease:
    """Take or renew the single poller's lease; returns the offset to poll from."""

    state = _state(session, tenant_id, now)
    held_by_other = (
        state.lease_owner not in (None, owner)
        and state.lease_expires_at is not None
        and state.lease_expires_at > now
    )
    if held_by_other:
        return Lease(held=False)
    if state.bot_id != bot_id:
        # Offsets belong to one bot's queue.
        state.bot_id, state.next_offset = bot_id, None
    state.lease_owner = owner
    state.lease_expires_at = now + timedelta(seconds=seconds)
    state.updated_at = now
    session.flush()
    offset = int(state.next_offset) if (state.next_offset or "").isdigit() else None
    return Lease(held=True, offset=offset)


def release_lease(session: Session, *, tenant_id: int, owner: str, now: datetime) -> None:
    state = session.query(BitrixBotState).filter_by(tenant_id=tenant_id).with_for_update().first()
    if state is not None and state.lease_owner == owner:
        state.lease_owner, state.lease_expires_at, state.updated_at = None, None, now
        session.flush()


def wanted(event: BotEvent, bot_id: int) -> bool:
    """Events the bot acts on: messages and joins from staff, one-on-one or in a group.

    In a group chat Bitrix delivers only the messages that mention the bot.
    """

    if event.kind not in {"message", "join"} or not event.dialog_id or not event.author_id:
        return False
    if event.kind == "message" and (event.is_system or event.author_id == str(bot_id)):
        return False
    return event.accepted


def store_events(
    session: Session,
    *,
    tenant_id: int,
    owner: str,
    bot_id: int,
    events: list[BotEvent],
    next_offset: int | None,
    now: datetime,
) -> int:
    """Insert the wanted events and move the offset, in the caller's transaction.

    Raises ``LeaseLostError`` if this process no longer holds the lease, so
    the caller rolls back and the events stay unacknowledged in Bitrix.
    """

    state = _state(session, tenant_id, now)
    if (
        state.lease_owner != owner
        or state.lease_expires_at is None
        or state.lease_expires_at <= now
    ):
        raise LeaseLostError("The Bitrix bot lease is held by another process.")
    keep = [event for event in events if wanted(event, bot_id)]
    ids = [event.event_id for event in keep]
    present = (
        {
            event_id
            for (event_id,) in session.query(BitrixBotInbox.bitrix_event_id).filter(
                BitrixBotInbox.tenant_id == tenant_id, BitrixBotInbox.bitrix_event_id.in_(ids)
            )
        }
        if ids
        else set()
    )
    stored = 0
    for event in keep:
        if event.event_id in present:
            continue
        present.add(event.event_id)
        session.add(
            BitrixBotInbox(
                tenant_id=tenant_id,
                bitrix_event_id=event.event_id,
                kind=event.kind,
                bitrix_message_id=event.message_id,
                dialog_id=event.dialog_id,
                bitrix_user_id=event.author_id,
                is_private=event.is_private,
                text=event.text[:MAX_STORED_TEXT] if event.kind != "join" else None,
                status="pending",
                attempts=0,
                received_at=min(event.sent_at or now, now),
            )
        )
        stored += 1
    if next_offset is not None:
        state.next_offset = str(next_offset)
    state.last_poll_at = state.updated_at = now
    session.flush()
    return stored


def claim(
    session: Session, *, tenant_id: int, now: datetime, busy_users: set[str], limit: int
) -> list[InboxItem]:
    """Claim up to ``limit`` pending rows: each Bitrix user's oldest, skipping busy users.

    A user's later rows wait until the earlier one is finished, so their
    messages are answered in order.
    """

    if limit <= 0:
        return []
    rows = (
        session.query(BitrixBotInbox)
        .filter(BitrixBotInbox.tenant_id == tenant_id, BitrixBotInbox.status == "pending")
        .order_by(BitrixBotInbox.received_at, BitrixBotInbox.id)
        .limit(200)
        .all()
    )
    processing = {
        user
        for (user,) in session.query(BitrixBotInbox.bitrix_user_id).filter(
            BitrixBotInbox.tenant_id == tenant_id, BitrixBotInbox.status == "processing"
        )
    }
    seen = set(busy_users) | processing
    claimed: list[InboxItem] = []
    for row in rows:
        if row.bitrix_user_id in seen:
            continue
        seen.add(row.bitrix_user_id)
        changed = (
            session.query(BitrixBotInbox)
            .filter(BitrixBotInbox.id == row.id, BitrixBotInbox.status == "pending")
            .update(
                {
                    "status": "processing",
                    "attempts": BitrixBotInbox.attempts + 1,
                    "lease_expires_at": now + timedelta(seconds=ROW_LEASE_SECONDS),
                },
                synchronize_session=False,
            )
        )
        if changed:
            session.refresh(row)
            claimed.append(_item(row))
        if len(claimed) >= limit:
            break
    session.flush()
    return claimed


def finish(
    session: Session,
    row_id: int,
    *,
    status: str,
    now: datetime,
    error_code: str | None = None,
    run_id: str | None = None,
) -> None:
    """Record how a row ended and erase its text."""

    session.query(BitrixBotInbox).filter(BitrixBotInbox.id == row_id).update(
        {
            "status": status,
            "error_code": error_code,
            "run_id": run_id,
            "text": None,
            "lease_expires_at": None,
            "finished_at": now,
        },
        synchronize_session=False,
    )
    session.flush()


def renew(session: Session, row_id: int, *, now: datetime) -> None:
    """Extend a row's lease while its answer is still being worked on, like a slow report."""

    session.query(BitrixBotInbox).filter(
        BitrixBotInbox.id == row_id, BitrixBotInbox.status == "processing"
    ).update(
        {"lease_expires_at": now + timedelta(seconds=ROW_LEASE_SECONDS)},
        synchronize_session=False,
    )
    session.flush()


def recover(session: Session, *, tenant_id: int, now: datetime) -> list[InboxItem]:
    """Return expired leases to pending; rows out of attempts fail and are returned."""

    expired = (
        session.query(BitrixBotInbox)
        .filter(
            BitrixBotInbox.tenant_id == tenant_id,
            BitrixBotInbox.status == "processing",
            BitrixBotInbox.lease_expires_at < now,
        )
        .all()
    )
    failed: list[InboxItem] = []
    for row in expired:
        if row.attempts >= MAX_ATTEMPTS:
            failed.append(_item(row))
            row.status, row.error_code, row.text = "failed", "bitrix_bot.attempts", None
            row.finished_at = now
        else:
            row.status = "pending"
        row.lease_expires_at = None
    session.flush()
    return failed


def recent_link_failures(
    session: Session, *, tenant_id: int, bitrix_user_id: str, now: datetime
) -> int:
    return int(
        session.query(func.count(BitrixBotInbox.id))
        .filter(
            BitrixBotInbox.tenant_id == tenant_id,
            BitrixBotInbox.bitrix_user_id == str(bitrix_user_id),
            BitrixBotInbox.error_code == LINK_INVALID,
            BitrixBotInbox.received_at > now - timedelta(hours=1),
        )
        .scalar()
        or 0
    )


def purge(session: Session, now: datetime | None = None) -> dict[str, int]:
    """Retention: erase text a day after receipt, delete finished rows after a week."""

    now = now or datetime.utcnow()
    erased = (
        session.query(BitrixBotInbox)
        .filter(BitrixBotInbox.text.is_not(None), BitrixBotInbox.received_at < now - TEXT_RETENTION)
        .update({"text": None}, synchronize_session=False)
    )
    deleted = (
        session.query(BitrixBotInbox)
        .filter(
            BitrixBotInbox.finished_at.is_not(None),
            BitrixBotInbox.finished_at < now - ROW_RETENTION,
        )
        .delete(synchronize_session=False)
    )
    cards_deleted = (
        session.query(BitrixBotCard)
        .filter(BitrixBotCard.created_at < now - ROW_RETENTION)
        .delete(synchronize_session=False)
    )
    session.flush()
    return {
        "bitrix_inbox_text_erased": int(erased or 0),
        "bitrix_inbox_deleted": int(deleted or 0),
        "bitrix_cards_deleted": int(cards_deleted or 0),
    }
