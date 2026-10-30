"""Notifications: recipients, cancellation events, letters, inbox, and Bitrix staff links."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import core.history_model  # noqa: F401
from core.application.notifications import (
    KIND_CANCELLATION_REQUESTED,
    KIND_POLICY_CANCELED,
    NotificationService,
    link_app_users_to_bitrix,
)
from core.application.policy_cancellations import PolicyCancellationService
from core.application.web_sessions import WebSessionService
from core.database import AppUser, Notification, Policy, WebSession
from integrations.bitrix.premium_import import (
    BitrixPremiumMatch,
    BitrixPremiumRecord,
    apply_bitrix_metadata,
)


def _users(session):
    users = {
        "admin": AppUser(email="admin@example.com", role="admin", status="approved"),
        "admin2": AppUser(email="boss@example.com", role="admin", status="approved"),
        "pending_admin": AppUser(email="new@example.com", role="admin", status="pending"),
        "manager": AppUser(
            email="Sales@Example.com", role="user", status="approved", bitrix_user_id="342"
        ),
        "operator": AppUser(email="op@example.com", role="user", status="approved"),
    }
    session.add_all(users.values())
    session.flush()
    return users


def _policy(session, *, manager_id: str | None = "342", number: str = "NTF-1") -> Policy:
    policy = Policy(
        policy_number=number,
        insured_name="Fleet LLC",
        bitrix_sales_manager_id=manager_id,
        updated_at=datetime.utcnow(),
    )
    session.add(policy)
    session.flush()
    return policy


def test_recipients_are_admins_and_the_mapped_sales_manager_minus_the_actor(mock_db_session):
    users = _users(mock_db_session)
    policy = _policy(mock_db_session)
    service = NotificationService(mock_db_session)

    recipients = service.policy_recipients(policy, exclude_user_id=users["admin"].id)

    assert recipients == sorted([users["admin2"].id, users["manager"].id])
    unmanaged = _policy(mock_db_session, manager_id="999", number="NTF-2")
    assert service.policy_recipients(unmanaged, exclude_user_id=None) == sorted(
        [users["admin"].id, users["admin2"].id]
    )


def test_a_bitrix_only_sales_manager_gets_no_notifications(mock_db_session):
    users = _users(mock_db_session)
    users["manager"].bitrix_user_id = None
    chat = AppUser(
        email="bitrix-342@bitrix.invalid", role="chat", status="approved", bitrix_user_id="342"
    )
    mock_db_session.add(chat)
    mock_db_session.flush()

    recipients = NotificationService(mock_db_session).policy_recipients(
        _policy(mock_db_session), exclude_user_id=None
    )

    assert recipients == sorted([users["admin"].id, users["admin2"].id])


def test_cancellation_notifies_once_and_never_the_actor(mock_db_session):
    users = _users(mock_db_session)
    policy = _policy(mock_db_session)
    notifications = NotificationService(mock_db_session)
    service = PolicyCancellationService(
        mock_db_session, listeners=(notifications.on_cancellation_event,)
    )
    kwargs = {
        "policy_id": policy.id,
        "tenant_id": 1,
        "reason_code": "non_payment",
        "effective_date": date(2026, 9, 1),
        "comment": "Carrier notice.",
        "expected_version": policy.version,
        "idempotency_key": "n-1",
        "actor_user_id": users["operator"].id,
    }
    service.cancel(**kwargs)
    service.cancel(**kwargs)  # replay
    mock_db_session.commit()

    rows = mock_db_session.query(Notification).order_by(Notification.recipient_user_id).all()
    assert {row.recipient_user_id for row in rows} == {
        users["admin"].id,
        users["admin2"].id,
        users["manager"].id,
    }
    assert {row.kind for row in rows} == {KIND_POLICY_CANCELED}
    assert rows[0].title == "Policy NTF-1 canceled"
    assert "Canceled by the carrier: Non-payment" in rows[0].body
    assert "Carrier notice" not in rows[0].body  # comments stay on the policy page
    assert rows[0].link_path == f"/database/policies/{policy.id}"


def test_cancellation_letter_notifies_with_a_link_to_pending(mock_db_session):
    users = _users(mock_db_session)
    policy = _policy(mock_db_session)
    service = NotificationService(mock_db_session)

    service.on_cancellation_letter(policy, issuance_id=7, actor_user_id=users["manager"].id)
    service.on_cancellation_letter(policy, issuance_id=7, actor_user_id=users["manager"].id)

    rows = mock_db_session.query(Notification).all()
    assert {row.recipient_user_id for row in rows} == {users["admin"].id, users["admin2"].id}
    assert {row.kind for row in rows} == {KIND_CANCELLATION_REQUESTED}
    assert {row.link_path for row in rows} == {"/database/pending-cancellations"}


def test_inbox_read_state_is_per_recipient(mock_db_session):
    users = _users(mock_db_session)
    service = NotificationService(mock_db_session)
    for index in range(3):
        service.notify(
            recipients=[users["admin"].id, users["operator"].id],
            kind="policy.canceled",
            title=f"Policy {index} canceled",
            body="",
            link_path="/database/policies/1",
            dedupe_key=f"k-{index}",
        )
    admin_id, operator_id = users["admin"].id, users["operator"].id
    assert service.unread_count(admin_id) == 3

    first = service.inbox(admin_id).items[0]
    assert first.title == "Policy 2 canceled"
    assert service.mark_read(operator_id, first.id) is None  # not theirs
    assert service.mark_read(admin_id, first.id).read_at is not None
    assert service.unread_count(admin_id) == 2
    assert service.inbox(admin_id, unread_only=True).total_items == 2
    assert service.mark_all_read(admin_id) == 2
    assert service.unread_count(admin_id) == 0
    assert service.unread_count(operator_id) == 3


def test_bitrix_users_link_to_approved_app_users_by_email(mock_db_session):
    users = _users(mock_db_session)
    linked = link_app_users_to_bitrix(
        mock_db_session,
        {
            "342": "op@example.com",  # moves 342 from the manager to the operator
            "500": "NEW@example.com",  # pending user: not linked
            "600": "nobody@example.com",
        },
    )
    assert linked == 1
    assert users["operator"].bitrix_user_id == "342"
    assert users["manager"].bitrix_user_id is None
    assert users["pending_admin"].bitrix_user_id is None
    assert link_app_users_to_bitrix(mock_db_session, {"342": "OP@example.com"}) == 0


def test_bitrix_sync_stores_the_deal_sales_manager(mock_db_session):
    policy = _policy(mock_db_session, manager_id=None)
    match = BitrixPremiumMatch(
        status="auto_match",
        reason="Exact policy number match.",
        bitrix=BitrixPremiumRecord(
            deal_id="101",
            policy_number="NTF-1",
            premium="",
            premium_amount="",
            premium_currency="",
            has_premium=False,
            sales_manager_id="342",
        ),
        policy_id=policy.id,
        local_policy_number="NTF-1",
        local_premium=None,
        premium_changed=False,
    )
    assert apply_bitrix_metadata(policy, match) is True
    assert policy.bitrix_sales_manager_id == "342"


def test_passive_requests_do_not_extend_the_idle_timeout(mock_db_session):
    user = AppUser(email="idle@example.com", role="user", status="approved")
    mock_db_session.add(user)
    mock_db_session.flush()
    service = WebSessionService(mock_db_session, idle_minutes=60)
    created = service.create(int(user.id))
    row = mock_db_session.query(WebSession).one()
    later = row.last_seen_at + timedelta(minutes=30)
    before = row.idle_expires_at

    assert service.resolve(created.raw_token, now=later, touch=False) is not None
    assert row.idle_expires_at == before
    assert service.resolve(created.raw_token, now=later) is not None
    assert row.idle_expires_at > before
