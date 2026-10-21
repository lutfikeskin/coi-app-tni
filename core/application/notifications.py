"""In-app notifications: who hears about an event, the inbox, and read state.

Notifications are written in the caller's transaction, one row per recipient,
unique per recipient and dedupe key, so an event is never lost or doubled.
Titles and bodies carry only what the recipient can already see in the app;
they are never logged.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func

from core.application.authorization import UserRole
from core.application.dto.common import PageResult
from core.application.policy_cancellations import (
    CANCELED,
    PENDING_DISMISSED,
    REASONS_BY_CODE,
    SIDE_LABELS,
)
from core.database import AppUser, Notification, Policy, PolicyCancellationEvent

KIND_POLICY_CANCELED = "policy.canceled"
KIND_POLICY_REINSTATED = "policy.reinstated"
KIND_CANCELLATION_REQUESTED = "policy.cancellation_requested"
KIND_PENDING_DISMISSED = "policy.pending_cancellation_dismissed"
KIND_BITRIX_CANCELED = "policy.bitrix_canceled"
DEFAULT_TENANT_ID = 1


@dataclass(frozen=True)
class NotificationView:
    id: int
    kind: str
    title: str
    body: str
    link_path: str
    created_at: datetime
    read: bool


def link_app_users_to_bitrix(session, emails_by_bitrix_id: dict[str, str]) -> int:
    """Record which approved app user each Bitrix user is, by exact email. Returns links made."""
    linked = 0
    for bitrix_id, email in sorted(emails_by_bitrix_id.items()):
        email = (email or "").strip().lower()
        if not bitrix_id or not email:
            continue
        user = (
            session.query(AppUser)
            .filter(func.lower(AppUser.email) == email, AppUser.status == "approved")
            .one_or_none()
        )
        if user is None or user.bitrix_user_id == str(bitrix_id):
            continue
        for holder in session.query(AppUser).filter(AppUser.bitrix_user_id == str(bitrix_id)):
            holder.bitrix_user_id = None
        session.flush()
        user.bitrix_user_id = str(bitrix_id)
        session.flush()
        linked += 1
    return linked


class NotificationService:
    def __init__(self, session):
        self.session = session

    # -- recipients ----------------------------------------------------------

    def policy_recipients(self, policy: Policy, *, exclude_user_id: int | None) -> list[int]:
        """Approved admins, plus the policy's Bitrix sales manager when they are an app user."""
        admins = self.session.query(AppUser.id).filter(
            AppUser.role == "admin", AppUser.status == "approved"
        )
        ids = {int(row.id) for row in admins}
        if policy.bitrix_sales_manager_id:
            manager = (
                self.session.query(AppUser.id)
                .filter(
                    AppUser.bitrix_user_id == str(policy.bitrix_sales_manager_id),
                    AppUser.status == "approved",
                    # Bitrix-only people cannot sign in to read notifications.
                    AppUser.role != UserRole.CHAT.value,
                )
                .one_or_none()
            )
            if manager is not None:
                ids.add(int(manager.id))
        ids.discard(exclude_user_id)
        return sorted(ids)

    # -- writes --------------------------------------------------------------

    def notify(
        self,
        *,
        recipients: Iterable[int],
        kind: str,
        title: str,
        body: str,
        link_path: str,
        dedupe_key: str,
        object_type: str | None = None,
        object_id: str | None = None,
        tenant_id: int = DEFAULT_TENANT_ID,
    ) -> int:
        """Add one notification per recipient that has none with this dedupe key."""
        wanted = sorted(set(recipients))
        if not wanted:
            return 0
        existing = {
            int(row.recipient_user_id)
            for row in self.session.query(Notification.recipient_user_id).filter(
                Notification.recipient_user_id.in_(wanted),
                Notification.dedupe_key == dedupe_key,
            )
        }
        added = 0
        for user_id in wanted:
            if user_id in existing:
                continue
            self.session.add(
                Notification(
                    tenant_id=tenant_id,
                    recipient_user_id=user_id,
                    kind=kind,
                    object_type=object_type,
                    object_id=object_id,
                    title=title[:200],
                    body=body[:500],
                    link_path=link_path,
                    dedupe_key=dedupe_key,
                )
            )
            added += 1
        self.session.flush()
        return added

    def on_cancellation_event(self, event: PolicyCancellationEvent, policy: Policy) -> None:
        """Listener for PolicyCancellationService: tell admins and the sales manager."""
        number = policy.policy_number or f"#{policy.id}"
        insured = policy.insured_name or policy.business_name or "Unknown insured"
        if event.event_type == CANCELED:
            reason = REASONS_BY_CODE.get(event.reason_code or "")
            kind = KIND_POLICY_CANCELED
            title = f"Policy {number} canceled"
            body = (
                f"{insured}. {SIDE_LABELS.get(event.canceled_by or '', '')}: "
                f"{reason.label if reason else ''}. Effective {event.effective_date:%b %d, %Y}."
            )
        elif event.event_type == PENDING_DISMISSED:
            kind = KIND_PENDING_DISMISSED
            title = f"Policy {number} is not being canceled"
            body = f"{insured}. Removed from Pending cancellations."
        else:
            kind = KIND_POLICY_REINSTATED
            title = f"Policy {number} reinstated"
            body = f"{insured}. Effective {event.effective_date:%b %d, %Y}."
        if event.source == "bitrix":
            body += " From Bitrix."
        self.notify(
            recipients=self.policy_recipients(policy, exclude_user_id=event.actor_user_id),
            kind=kind,
            title=title,
            body=body,
            link_path=f"/database/policies/{policy.id}",
            dedupe_key=f"{kind}:{event.id}",
            object_type="policy",
            object_id=str(policy.id),
            tenant_id=int(event.tenant_id),
        )

    def on_cancellation_letter(
        self, policy: Policy, *, issuance_id: int, actor_user_id: int | None
    ) -> None:
        """A cancellation request letter was generated: the policy may be canceled."""
        number = policy.policy_number or f"#{policy.id}"
        insured = policy.insured_name or policy.business_name or "Unknown insured"
        self.notify(
            recipients=self.policy_recipients(policy, exclude_user_id=actor_user_id),
            kind=KIND_CANCELLATION_REQUESTED,
            title=f"Cancellation requested for policy {number}",
            body=f"{insured}. A cancellation request letter was generated.",
            link_path="/database/pending-cancellations",
            dedupe_key=f"{KIND_CANCELLATION_REQUESTED}:{issuance_id}",
            object_type="policy",
            object_id=str(policy.id),
        )

    def on_bitrix_canceled_deal(self, policy: Policy, *, deal_id: str) -> int:
        """A Bitrix deal for this policy moved to Canceled; nothing was changed here."""
        number = policy.policy_number or f"#{policy.id}"
        insured = policy.insured_name or policy.business_name or "Unknown insured"
        return self.notify(
            recipients=self.policy_recipients(policy, exclude_user_id=None),
            kind=KIND_BITRIX_CANCELED,
            title=f"Bitrix shows policy {number} canceled",
            body=(
                f"{insured}. The Bitrix deal is in the Canceled stage. Nothing was changed "
                "here yet: cancel it on the policy page or apply it in Bitrix → Cancellations."
            ),
            link_path=f"/database/policies/{policy.id}",
            dedupe_key=f"{KIND_BITRIX_CANCELED}:{deal_id}:{policy.id}",
            object_type="policy",
            object_id=str(policy.id),
        )

    # -- inbox ---------------------------------------------------------------

    def unread_count(self, user_id: int) -> int:
        return (
            self.session.query(func.count(Notification.id))
            .filter(Notification.recipient_user_id == int(user_id), Notification.read_at.is_(None))
            .scalar()
            or 0
        )

    def inbox(
        self, user_id: int, *, page: int = 1, page_size: int = 25, unread_only: bool = False
    ) -> PageResult[NotificationView]:
        query = self.session.query(Notification).filter(
            Notification.recipient_user_id == int(user_id)
        )
        if unread_only:
            query = query.filter(Notification.read_at.is_(None))
        total = query.count()
        rows = (
            query.order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return PageResult(
            items=tuple(
                NotificationView(
                    id=int(row.id),
                    kind=row.kind,
                    title=row.title,
                    body=row.body or "",
                    link_path=row.link_path or "/notifications",
                    created_at=row.created_at,
                    read=row.read_at is not None,
                )
                for row in rows
            ),
            page=page,
            page_size=page_size,
            total_items=total,
        )

    def mark_read(self, user_id: int, notification_id: int) -> Notification | None:
        """Mark one of the user's notifications read; another user's is never found."""
        row = (
            self.session.query(Notification)
            .filter(
                Notification.id == int(notification_id),
                Notification.recipient_user_id == int(user_id),
            )
            .one_or_none()
        )
        if row is not None and row.read_at is None:
            row.read_at = datetime.utcnow()
            self.session.flush()
        return row

    def mark_all_read(self, user_id: int) -> int:
        updated = (
            self.session.query(Notification)
            .filter(Notification.recipient_user_id == int(user_id), Notification.read_at.is_(None))
            .update({Notification.read_at: datetime.utcnow()}, synchronize_session=False)
        )
        self.session.flush()
        return int(updated or 0)
