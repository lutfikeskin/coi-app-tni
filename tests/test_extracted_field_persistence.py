import core.history_model  # noqa: F401

from core.application.document_provenance import DocumentProvenanceService
from core.database import Document, ExtractedField, Policy
from tests.policy_app import PolicyService


def test_extraction_save_persists_document_and_fields(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = {
        "classification": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
        "policy": {
            "policy_number": "DOC-100",
            "carrier_name": "GEICO",
            "insured_name": "Acme Logistics LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
            "field_confidences": {"insured_name": "high", "policy_number": "high"},
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [{"coverage_code": "AUTO_LIAB_CSL"}],
    }

    success, _ = svc.save_policy_from_extraction(payload)
    assert success is True

    policy = mock_db_session.query(Policy).one()
    document = mock_db_session.query(Document).one()
    fields = mock_db_session.query(ExtractedField).filter_by(document_id=document.id).all()

    assert document.policy_id == policy.id
    assert any(field.field_name == "insured_name" and field.confidence == "high" for field in fields)
    assert any(field.field_name == "coverages" for field in fields)

    confidence_map = DocumentProvenanceService(mock_db_session).field_confidence_map(policy.id)
    assert confidence_map.get("insured_name") == "high"


def test_re_save_same_payload_does_not_grow_document_count(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = {
        "classification": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
        "policy": {
            "policy_number": "DOC-RESave",
            "carrier_name": "GEICO",
            "insured_name": "Acme Logistics LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
            "field_confidences": {"insured_name": "high", "policy_number": "high"},
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [{"coverage_code": "AUTO_LIAB_CSL"}],
    }

    success, _ = svc.save_policy_from_extraction(payload)
    assert success is True

    policy = mock_db_session.query(Policy).one()
    provenance = DocumentProvenanceService(mock_db_session)
    provenance.persist_extraction_document(policy, payload)
    provenance.persist_extraction_document(policy, payload)

    assert mock_db_session.query(Document).count() == 1
