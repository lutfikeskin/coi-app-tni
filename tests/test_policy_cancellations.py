"""Policy cancellation lifecycle: cancel, reinstate, dismiss, and Pending Cancellations."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

import core.history_model  # noqa: F401
from core.application.errors import StaleVersionError
from core.application.policy_cancellations import (
    CANCELED,
    REASONS,
    CancellationError,
    PolicyCancellationService,
)
from core.application.policy_lifecycle import resolve_policy_status
from core.database import (
    AuditEvent,
    DocumentIssuance,
    Policy,
    PolicyCancellationEvent,
    PolicyTerm,
    PolicyTransaction,
)
from tests.policy_app import PolicyService

EFFECTIVE = date(2026, 9, 1)


def _policy(session, number: str = "CXL-1") -> Policy:
    ok, message = PolicyService(session).save_policy_from_extraction(
        {
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": number,
                "carrier_name": "GEICO",
                "insured_name": f"{number} Trucking LLC",
                "effective_date": "2026-03-04",
                "expiration_date": "2027-03-04",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
        }
    )
    assert ok, message
    return session.query(Policy).filter_by(policy_number=number).one()


def _cancel(session, policy, *, key="cancel-1", **overrides):
    values = {
        "policy_id": policy.id,
        "tenant_id": 1,
        "reason_code": "insured_request",
        "effective_date": EFFECTIVE,
        "comment": "Insured sold the truck and asked to cancel.",
        "expected_version": policy.version,
        "idempotency_key": key,
    }
    values.update(overrides)
    return PolicyCancellationService(session).cancel(**values)


def _letter(session, policy, *, at: datetime, tenant_id: int = 1, kind="cancellation_request"):
    session.add(
        DocumentIssuance(
            tenant_id=tenant_id,
            issued_at=at,
            policy_id=policy.id,
            holder_name="Carrier",
            holder_name_key="carrier",
            document_kind=kind,
            delivery_channel="download",
        )
    )
    session.flush()


def test_reason_catalog_covers_bitrix_values_and_both_sides():
    assert {r.canceled_by for r in REASONS} == {"insured", "carrier"}
    assert {r.bitrix_enum_id for r in REASONS if r.bitrix_enum_id} == {
        "3758",
        "3760",
        "3762",
        "3764",
        "3766",
        "3768",
        "3770",
        "3772",
    }
    assert {r.code for r in REASONS if r.bitrix_enum_id is None} == {
        "other_insured",
        "other_carrier",
    }


def test_cancel_records_event_status_term_transaction_and_audit(mock_db_session):
    session = mock_db_session
    policy = _policy(session)
    version = policy.version
    seen = []

    event = PolicyCancellationService(
        session, listeners=(lambda e, p: seen.append((e.event_type, p.id)),)
    ).cancel(
        policy_id=policy.id,
        tenant_id=1,
        reason_code="non_payment",
        effective_date=EFFECTIVE,
        comment="  Carrier notice: unpaid installment.  ",
        expected_version=version,
        idempotency_key="cancel-1",
        actor_user_id=None,
    )
    session.commit()

    assert (event.event_type, event.canceled_by, event.reason_code) == (
        CANCELED,
        "carrier",
        "non_payment",
    )
    assert event.comment == "Carrier notice: unpaid installment."
    policy = session.get(Policy, policy.id)
    assert resolve_policy_status(policy) == "canceled"
    assert policy.version == version + 1
    assert session.get(PolicyTerm, policy.policy_term_id).term_status == "canceled"
    txn = (
        session.query(PolicyTransaction)
        .filter_by(policy_term_id=policy.policy_term_id, transaction_type="cancellation")
        .one()
    )
    assert txn.transaction_effective_at == datetime(2026, 9, 1)
    assert txn.raw_payload["reason_code"] == "non_payment"
    audit = session.query(AuditEvent).filter_by(action="policy.canceled").one()
    assert audit.metadata_json["reason_code"] == "non_payment"
    assert "unpaid" not in str(audit.metadata_json)
    assert seen == [("canceled", policy.id)]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"reason_code": ""}, "reason_code"),
        ({"reason_code": "made_up"}, "reason_code"),
        ({"effective_date": None}, "effective_date"),
        ({"comment": "   "}, "comment"),
        ({"comment": "x" * 2001}, "comment"),
    ],
)
def test_cancel_requires_reason_date_and_comment(mock_db_session, overrides, field):
    policy = _policy(mock_db_session)
    with pytest.raises(CancellationError) as raised:
        _cancel(mock_db_session, policy, **overrides)
    assert raised.value.field == field
    assert mock_db_session.query(PolicyCancellationEvent).count() == 0


def test_cancel_refuses_stale_versions_and_double_cancellation(mock_db_session):
    policy = _policy(mock_db_session)
    with pytest.raises(StaleVersionError):
        _cancel(mock_db_session, policy, expected_version=policy.version - 1)

    _cancel(mock_db_session, policy)
    with pytest.raises(CancellationError, match="already canceled"):
        _cancel(mock_db_session, policy, key="cancel-2")


def test_idempotent_replay_returns_the_same_event(mock_db_session):
    policy = _policy(mock_db_session)
    first = _cancel(mock_db_session, policy)
    replay = _cancel(mock_db_session, policy, expected_version=1)
    assert replay.id == first.id
    assert mock_db_session.query(PolicyCancellationEvent).count() == 1

    with pytest.raises(CancellationError, match="different change"):
        PolicyCancellationService(mock_db_session).reinstate(
            policy_id=policy.id,
            tenant_id=1,
            effective_date=EFFECTIVE,
            comment="Paid.",
            expected_version=policy.version,
            idempotency_key="cancel-1",
        )


def test_reinstate_requires_a_canceled_policy_and_a_comment(mock_db_session):
    session = mock_db_session
    policy = _policy(session)
    service = PolicyCancellationService(session)
    with pytest.raises(CancellationError, match="Only a canceled policy"):
        service.reinstate(
            policy_id=policy.id,
            tenant_id=1,
            effective_date=EFFECTIVE,
            comment="Paid.",
            expected_version=policy.version,
            idempotency_key="r-0",
        )
    _cancel(session, policy)
    with pytest.raises(CancellationError) as raised:
        service.reinstate(
            policy_id=policy.id,
            tenant_id=1,
            effective_date=EFFECTIVE,
            comment="",
            expected_version=policy.version,
            idempotency_key="r-1",
        )
    assert raised.value.field == "comment"

    service.reinstate(
        policy_id=policy.id,
        tenant_id=1,
        effective_date=EFFECTIVE + timedelta(days=3),
        comment="Insured paid the balance; carrier reinstated.",
        expected_version=policy.version,
        idempotency_key="r-2",
    )
    session.commit()
    policy = session.get(Policy, policy.id)
    assert resolve_policy_status(policy) == "active"
    assert session.get(PolicyTerm, policy.policy_term_id).term_status == "active"
    assert [e.event_type for e in service.history(policy_id=policy.id, tenant_id=1)] == [
        "reinstated",
        "canceled",
    ]
    assert session.query(PolicyTransaction).filter_by(transaction_type="reinstatement").count() == 1


def test_policy_in_another_tenant_is_refused(mock_db_session):
    policy = _policy(mock_db_session)
    with pytest.raises(CancellationError, match="tenant"):
        _cancel(mock_db_session, policy, tenant_id=2)


def test_pending_cancellations_follow_letters_and_events(mock_db_session):
    session = mock_db_session
    service = PolicyCancellationService(session)
    watched = _policy(session, "PEND-1")
    quiet = _policy(session, "PEND-2")
    other_tenant = _policy(session, "PEND-3")
    now = datetime.utcnow()
    _letter(session, watched, at=now - timedelta(days=2))
    _letter(session, watched, at=now - timedelta(days=1))
    _letter(session, quiet, at=now, kind="certificate_of_insurance")
    _letter(session, other_tenant, at=now, tenant_id=2)
    session.commit()

    def pending_ids():
        return [p.policy_id for p in service.pending_cancellations(tenant_id=1).items]

    result = service.pending_cancellations(tenant_id=1)
    assert [p.policy_id for p in result.items] == [watched.id]
    assert result.items[0].letter_count == 2
    assert service.count_pending(tenant_id=1) == 1

    service.dismiss_pending(
        policy_id=watched.id,
        tenant_id=1,
        comment="Insured kept the policy.",
        expected_version=session.get(Policy, watched.id).version,
        idempotency_key="d-1",
    )
    session.commit()
    assert pending_ids() == []

    _letter(session, watched, at=datetime.utcnow() + timedelta(seconds=1))
    session.commit()
    assert pending_ids() == [watched.id]

    _cancel(session, watched, expected_version=session.get(Policy, watched.id).version)
    session.commit()
    assert pending_ids() == []


def test_dismissal_is_refused_when_the_policy_changed_or_left_pending(mock_db_session):
    session = mock_db_session
    service = PolicyCancellationService(session)
    policy = _policy(session, "PEND-9")
    _letter(session, policy, at=datetime.utcnow() - timedelta(days=1))
    session.commit()
    shown_version = policy.version

    def dismiss(key, version):
        return service.dismiss_pending(
            policy_id=policy.id,
            tenant_id=1,
            comment="Insured kept it.",
            expected_version=version,
            idempotency_key=key,
        )

    # Someone canceled it after the list was shown: stale version.
    _cancel(session, policy, key="c-9")
    session.commit()
    with pytest.raises(StaleVersionError):
        dismiss("d-stale", shown_version)
    # Even with the current version, a canceled policy is not pending.
    with pytest.raises(StaleVersionError, match="no longer pending"):
        dismiss("d-canceled", session.get(Policy, policy.id).version)

    other = _policy(session, "PEND-10")
    _letter(session, other, at=datetime.utcnow() - timedelta(days=1))
    session.commit()
    service.dismiss_pending(
        policy_id=other.id,
        tenant_id=1,
        comment="Kept.",
        expected_version=other.version,
        idempotency_key="d-first",
    )
    session.commit()
    # A second user dismissing the same stale row is refused, not recorded twice.
    with pytest.raises(StaleVersionError, match="no longer pending"):
        service.dismiss_pending(
            policy_id=other.id,
            tenant_id=1,
            comment="Kept too.",
            expected_version=other.version,
            idempotency_key="d-second",
        )
    assert (
        session.query(PolicyCancellationEvent).filter_by(event_type="pending_dismissed").count()
        == 1
    )
