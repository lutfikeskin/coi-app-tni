import core.history_model  # noqa: F401

from core.database import Policy, PolicyEndorsement, PolicyTransaction
from core.services import PolicyService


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
