from __future__ import annotations

from datetime import datetime

from core.application.document_issuances import (
    DOCUMENT_KIND_CERTIFICATE,
    holder_issuance_counts,
    import_legacy_issuance_rows,
    issuance_values_from_legacy_row,
)
from core.database import AdditionalInterest, DocumentIssuance, Policy, get_session, init_db


def test_legacy_row_drops_missing_additional_interest_fk():
    values = issuance_values_from_legacy_row(
        {
            "id": 7,
            "issued_at": "2026-01-02T03:04:05",
            "policy_id": 1,
            "customer_id": 2,
            "additional_interest_id": 999,
            "holder_name": "Delta Express INC",
            "holder_name_key": "",
            "holder_address": "100 Main St",
            "interest_type": "Certificate Holder",
            "delivery_channel": "print",
            "policy_number": "KEEP-OUT",
            "insured_name": "KEEP-OUT",
        },
        policy_ids={1},
        customer_ids={2},
        additional_interest_ids=set(),
        actor_ids=set(),
    )
    assert values["id"] == 7
    assert values["policy_id"] == 1
    assert values["additional_interest_id"] is None
    assert values["document_kind"] == DOCUMENT_KIND_CERTIFICATE
    assert values["delivery_channel"] == "print"
    assert values["holder_name_key"]
    assert "policy_number" not in values
    assert "insured_name" not in values


def test_import_legacy_issuances_is_idempotent_and_counts_prints(tmp_path):
    engine = init_db(str(tmp_path / "issuances.db"))
    session = get_session(engine)
    try:
        policy = Policy(policy_number="ISSUE-1", insured_name="Acme")
        session.add(policy)
        session.flush()
        interest = AdditionalInterest(
            policy_id=policy.id,
            name="Delta Express INC",
            address="100 Main St",
            interest_type="Certificate Holder",
        )
        session.add(interest)
        session.flush()
        rows = [
            {
                "id": 1,
                "issued_at": datetime(2026, 1, 1, 12, 0, 0),
                "policy_id": policy.id,
                "additional_interest_id": interest.id,
                "holder_name": "Delta Express INC",
                "interest_type": "Certificate Holder",
                "delivery_channel": "download",
            },
            {
                "id": 2,
                "issued_at": datetime(2026, 2, 1, 12, 0, 0),
                "policy_id": policy.id,
                "additional_interest_id": 999,
                "holder_name": "Delta Express INC",
                "interest_type": "Certificate Holder",
                "delivery_channel": "gmail",
            },
        ]
        first = import_legacy_issuance_rows(session, rows, apply=True)
        session.commit()
        second = import_legacy_issuance_rows(session, rows, apply=True)
        session.commit()

        assert first["created"] == 2
        assert first["dropped_interest_fk"] == 1
        assert second["created"] == 0
        assert second["skipped_existing"] == 2
        assert session.query(DocumentIssuance).count() == 2
        assert holder_issuance_counts(session, policy.id) == [
            (session.query(DocumentIssuance).first().holder_name_key, 2)
        ]
    finally:
        session.close()
        engine.dispose()
