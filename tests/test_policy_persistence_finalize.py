"""Tests for unified new-policy finalize (manual + extraction)."""

from __future__ import annotations

from datetime import date

from core.application.policy_persistence import PolicyPersistenceService
from core.database import Document, Party, Policy, PolicyMaster, PolicyTerm, PolicyTransaction
from tests.policy_app import PolicyService


def _extraction_payload(*, policy_number: str = "FIN-EXT-1") -> dict:
    return {
        "classification": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
        "policy": {
            "policy_number": policy_number,
            "carrier_name": "Finalize Carrier",
            "insured_name": "Finalize Logistics LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }


def test_manual_save_populates_enterprise_bridge_tables(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    payload = {
        "policy_number": "FIN-MAN-1",
        "carrier_name": "Manual Carrier",
        "insured_name": "Manual Insured LLC",
        "policy_type": "commercial_auto",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
    }

    success, message = persistence.save_manual_policy_from_payload(payload)

    saved = mock_db_session.query(Policy).filter_by(policy_number="FIN-MAN-1").one()
    assert success is True
    assert message == "Saved policy manually."
    assert saved.policy_master_id is not None
    assert saved.policy_term_id is not None
    assert mock_db_session.query(Document).filter_by(policy_id=saved.id).count() == 1
    assert (
        mock_db_session.query(PolicyTransaction)
        .filter_by(policy_term_id=saved.policy_term_id, transaction_type="issuance")
        .count()
        == 1
    )
    assert mock_db_session.query(Party).count() >= 1


def test_extraction_save_populates_enterprise_bridge_tables(mock_db_session):
    svc = PolicyService(mock_db_session)
    success, message = svc.save_policy_from_extraction(_extraction_payload(policy_number="FIN-EXT-2"))

    saved = mock_db_session.query(Policy).filter_by(policy_number="FIN-EXT-2").one()
    assert success is True
    assert "Saved successfully" in message
    assert saved.policy_master_id is not None
    assert saved.policy_term_id is not None
    assert mock_db_session.query(PolicyMaster).filter_by(id=saved.policy_master_id).count() == 1
    assert mock_db_session.query(PolicyTerm).filter_by(id=saved.policy_term_id).count() == 1


def test_re_extraction_update_records_transaction_not_self_relationship(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = _extraction_payload(policy_number="FIN-REEXT-1")
    svc.save_policy_from_extraction(payload)

    updated_payload = _extraction_payload(policy_number="FIN-REEXT-1")
    updated_payload["policy"]["premium"] = "$9,999.00"
    success, _message = svc.save_policy_from_extraction(updated_payload)

    saved = mock_db_session.query(Policy).filter_by(policy_number="FIN-REEXT-1").one()
    assert success is True
    assert (
        mock_db_session.query(PolicyTransaction)
        .filter_by(policy_term_id=saved.policy_term_id, transaction_type="re_extraction")
        .count()
        >= 1
    )
    from core.database import PolicyRelationship

    self_links = (
        mock_db_session.query(PolicyRelationship)
        .filter(
            PolicyRelationship.policy_id == saved.id,
            PolicyRelationship.related_policy_id == saved.id,
        )
        .count()
    )
    assert self_links == 0


def test_manual_update_backfills_policy_master_id(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    policy = Policy(
        policy_number="MAN-EDIT-1",
        carrier_name="Edit Carrier",
        insured_name="Edit Insured LLC",
        policy_type="commercial_auto",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    assert policy.policy_master_id is None

    success, message = persistence.update_policy(
        policy,
        {
            "policy": {
                "premium": "$1,200.00",
            }
        },
    )

    mock_db_session.refresh(policy)
    assert success is True
    assert "Updated" in message
    assert policy.policy_master_id is not None
    assert policy.policy_term_id is not None
    assert (
        mock_db_session.query(PolicyTransaction)
        .filter_by(policy_term_id=policy.policy_term_id, transaction_type="manual_edit")
        .count()
        == 1
    )
