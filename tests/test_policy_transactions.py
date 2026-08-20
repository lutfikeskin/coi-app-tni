import core.history_model  # noqa: F401

import pytest

from core.database import Policy, PolicyEndorsement, PolicyLink, PolicyRelationship, PolicyTransaction
from tests.policy_app import PolicyService


def test_endorsement_save_creates_transaction(mock_db_session):
    parent = Policy(
        policy_number="END-PARENT",
        carrier_name="GEICO",
        insured_name="Acme LLC",
        policy_type="commercial_auto",
    )
    mock_db_session.add(parent)
    mock_db_session.commit()

    svc = PolicyService(mock_db_session)
    payload = {
        "policy_data_source": "endorsement_summary",
        "endorsement": {
            "parent_policy_number": "END-PARENT",
            "endorsement_type": "vehicle_add",
            "changes_summary": "Added unit 3",
            "file_hash": "abc123",
        },
    }

    success, message = svc.save_policy_from_extraction(payload)
    assert success is True, message

    txn = mock_db_session.query(PolicyTransaction).one()
    endorsement = mock_db_session.query(PolicyEndorsement).one()
    assert txn.transaction_type == "endorsement"
    assert txn.policy_term_id == parent.policy_term_id
    assert endorsement.parent_policy_id == parent.id


def test_save_with_relationship_creates_policy_link(mock_db_session):
    svc = PolicyService(mock_db_session)
    old_payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "REL-OLD-1",
            "carrier_name": "GEICO",
            "insured_name": "Rel Insured LLC",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }
    new_payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "REL-NEW-1",
            "carrier_name": "GEICO",
            "insured_name": "Rel Insured LLC",
            "effective_date": "2027-01-01",
            "expiration_date": "2028-01-01",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }

    svc.save_policy_from_extraction(old_payload)
    old_policy = mock_db_session.query(Policy).filter_by(policy_number="REL-OLD-1").one()
    svc.save_with_relationship(new_payload, old_policy.id, "renewal")

    link = mock_db_session.query(PolicyLink).one()
    new_policy = mock_db_session.query(Policy).filter_by(policy_number="REL-NEW-1").one()
    assert link.from_master_id == new_policy.policy_master_id
    assert link.to_master_id == old_policy.policy_master_id
    assert link.link_type == "renewal"
    assert mock_db_session.query(PolicyRelationship).count() == 1


def test_relationship_save_rolls_back_policy_and_relationship_on_late_failure(
    mock_db_session, monkeypatch
):
    svc = PolicyService(mock_db_session)
    old_policy = Policy(
        policy_number="REL-ROLLBACK-OLD",
        carrier_name="GEICO",
        insured_name="Rel Insured LLC",
        policy_type="commercial_auto",
    )
    mock_db_session.add(old_policy)
    mock_db_session.commit()
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "REL-ROLLBACK-NEW",
            "carrier_name": "GEICO",
            "insured_name": "Rel Insured LLC",
            "effective_date": "2027-01-01",
            "expiration_date": "2028-01-01",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }

    def _raise_after_link(*args, **kwargs):
        raise RuntimeError("injected relationship failure")

    monkeypatch.setattr(svc._persistence._transactions, "record_relationship_link", _raise_after_link)
    with pytest.raises(RuntimeError, match="injected relationship failure"):
        svc.save_with_relationship(payload, old_policy.id, "renewal")
    mock_db_session.rollback()

    assert mock_db_session.query(Policy).filter_by(policy_number="REL-ROLLBACK-NEW").count() == 0
    assert mock_db_session.query(PolicyRelationship).count() == 0
