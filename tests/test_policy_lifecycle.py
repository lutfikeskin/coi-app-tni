import core.history_model  # noqa: F401

from datetime import date

from core.application.policy_lifecycle import (
    PolicyLifecycleService,
    policy_status_display,
    resolve_policy_status,
)
from core.database import Policy, PolicyMaster, PolicyTerm
from tests.policy_app import PolicyService


def test_save_policy_creates_master_and_term(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "LIFE-100",
            "carrier_name": "GEICO",
            "insured_name": "Acme Trucking LLC",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }

    success, _ = svc.save_policy_from_extraction(payload)
    assert success is True

    policy = mock_db_session.query(Policy).one()
    master = mock_db_session.query(PolicyMaster).one()
    term = mock_db_session.query(PolicyTerm).one()

    assert policy.policy_master_id == master.id
    assert policy.policy_term_id == term.id
    assert master.policy_number_normalized == "LIFE100"
    assert term.term_sequence == 1


def test_renewal_term_reuses_master(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="GEICO",
        policy_number_raw="RN-200",
        policy_number_normalized="RN200",
        lob_code="commercial_auto",
    )
    mock_db_session.add(master)
    mock_db_session.flush()

    lifecycle = PolicyLifecycleService(mock_db_session)
    first_term_id = lifecycle.create_renewal_term(
        master.id,
        effective_date=date(2025, 1, 1),
        expiration_date=date(2026, 1, 1),
    )
    second_term_id = lifecycle.create_renewal_term(
        master.id,
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
    )

    terms = mock_db_session.query(PolicyTerm).filter_by(policy_master_id=master.id).all()
    assert len(terms) == 2
    assert first_term_id != second_term_id
    assert {term.term_sequence for term in terms} == {1, 2}


def test_resolve_policy_status_prefers_explicit_inactive_status():
    policy = Policy(
        policy_number="STATUS-CANCEL",
        policy_status="canceled",
        status="Active",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
    )

    assert resolve_policy_status(policy, today=date(2026, 7, 6)) == "canceled"


def test_resolve_policy_status_maps_legacy_cancelled_status():
    policy = Policy(
        policy_number="STATUS-LEGACY",
        policy_status="active",
        status="Cancelled",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
    )

    assert resolve_policy_status(policy, today=date(2026, 7, 6)) == "canceled"


def test_resolve_policy_status_derives_expired_future_and_active():
    today = date(2026, 7, 6)
    expired = Policy(
        policy_number="STATUS-EXPIRED",
        policy_status="active",
        status="Active",
        effective_date=date(2025, 6, 4),
        expiration_date=date(2026, 6, 4),
    )
    future = Policy(
        policy_number="STATUS-FUTURE",
        policy_status="active",
        status="Active",
        effective_date=date(2026, 8, 1),
        expiration_date=date(2027, 8, 1),
    )
    active = Policy(
        policy_number="STATUS-ACTIVE",
        policy_status="active",
        status="Active",
        effective_date=date(2026, 6, 4),
        expiration_date=date(2027, 6, 4),
    )

    assert resolve_policy_status(expired, today=today) == "expired"
    assert resolve_policy_status(future, today=today) == "future"
    assert resolve_policy_status(active, today=today) == "active"


def test_policy_status_display_returns_label_for_resolved_status():
    policy = Policy(
        policy_number="STATUS-DISPLAY",
        policy_status="active",
        expiration_date=date(2026, 6, 4),
    )

    status, display, label = policy_status_display(policy, today=date(2026, 7, 6))

    assert status == "expired"
    assert display == "⏰ Expired"
    assert label == "Expired"
