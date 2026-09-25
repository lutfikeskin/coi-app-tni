from __future__ import annotations

from core.application.document_issuances import (
    holder_issuance_counts,
    holder_name_key,
    record_certificate_issuance,
)
from core.database import DocumentIssuance, Policy, get_session, init_db


def test_certificate_prints_are_counted_per_holder(tmp_path):
    engine = init_db(str(tmp_path / "issuances.db"))
    session = get_session(engine)
    try:
        policy = Policy(policy_number="ISSUE-1", insured_name="Acme")
        session.add(policy)
        session.flush()
        for holder, channel in (
            ("Delta Express INC", "download"),
            ("Delta Express INC", "gmail"),
            ("Beta Logistics LLC", "download"),
        ):
            record_certificate_issuance(
                session,
                policy=policy,
                holder_name=holder,
                holder_address="100 Main St",
                interest_type="Certificate Holder",
                additional_interest_id=None,
                delivery_channel=channel,
            )
        session.commit()

        assert session.query(DocumentIssuance).count() == 3
        assert holder_issuance_counts(session, policy.id) == [
            (holder_name_key("Delta Express INC"), 2),
            (holder_name_key("Beta Logistics LLC"), 1),
        ]
    finally:
        session.close()
        engine.dispose()
