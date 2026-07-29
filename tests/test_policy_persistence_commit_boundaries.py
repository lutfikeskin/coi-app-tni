"""Direct callers retain commit boundaries; web UoWs opt out explicitly."""

from __future__ import annotations

from core.application.extraction_runs import ExtractionRunService
from core.application.policy_persistence import PolicyPersistenceService
from core.database import (
    AppEvent,
    AuditEvent,
    Base,
    ExtractionRun,
    Policy,
    PolicyEndorsement,
    PolicyRelationship,
    create_engine,
    get_session,
)


def _payload(policy_number: str) -> dict:
    return {
        "classification": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
        "policy": {
            "policy_number": policy_number,
            "carrier_name": "Commit Boundary Carrier",
            "insured_name": "Commit Boundary LLC",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }


def _session_for(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'commit-boundary.db'}")
    Base.metadata.create_all(engine)
    return engine, get_session(engine)


def test_direct_extraction_save_commits_for_reopened_session(tmp_path):
    engine, session = _session_for(tmp_path)
    assert PolicyPersistenceService(session).save_policy_from_extraction(_payload("COMMIT-EXT-1"))[0]
    session.close()

    reopened = get_session(engine)
    assert reopened.query(Policy).filter_by(policy_number="COMMIT-EXT-1").count() == 1
    reopened.close()


def test_direct_manual_save_commits_for_reopened_session(tmp_path):
    engine, session = _session_for(tmp_path)
    assert PolicyPersistenceService(session).save_manual_policy_from_payload(
        {
            "policy_number": "COMMIT-MAN-1",
            "carrier_name": "Commit Boundary Carrier",
            "insured_name": "Manual Commit LLC",
            "policy_type": "commercial_auto",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        }
    )[0]
    session.close()

    reopened = get_session(engine)
    assert reopened.query(Policy).filter_by(policy_number="COMMIT-MAN-1").count() == 1
    reopened.close()


def test_direct_endorsement_save_commits_for_reopened_session(tmp_path):
    engine, session = _session_for(tmp_path)
    persistence = PolicyPersistenceService(session)
    assert persistence.save_policy_from_extraction(_payload("COMMIT-END-1"))[0]
    assert persistence.save_endorsement_from_extraction(
        {
            "endorsement": {
                "parent_policy_number": "COMMIT-END-1",
                "endorsement_type": "Change",
                "effective_date": "2026-06-01",
            }
        }
    )[0]
    session.close()

    reopened = get_session(engine)
    assert reopened.query(PolicyEndorsement).filter_by(parent_policy_number="COMMIT-END-1").count() == 1
    reopened.close()


def test_direct_relationship_save_commits_for_reopened_session(tmp_path):
    engine, session = _session_for(tmp_path)
    persistence = PolicyPersistenceService(session)
    assert persistence.save_policy_from_extraction(_payload("COMMIT-REL-OLD"))[0]
    old = session.query(Policy).filter_by(policy_number="COMMIT-REL-OLD").one()
    assert persistence.save_with_relationship(_payload("COMMIT-REL-NEW"), old.id, "renewal")[0]
    session.close()

    reopened = get_session(engine)
    assert reopened.query(PolicyRelationship).count() == 1
    reopened.close()


def test_direct_noop_match_record_commits_for_reopened_session(tmp_path):
    engine, session = _session_for(tmp_path)
    persistence = PolicyPersistenceService(session)
    assert persistence.save_policy_from_extraction(_payload("COMMIT-NOOP-1"))[0]
    policy = session.query(Policy).filter_by(policy_number="COMMIT-NOOP-1").one()
    run = ExtractionRun(
        correlation_id="commit-noop-correlation",
        document_sha256="a" * 64,
        status="succeeded",
    )
    session.add(run)
    session.commit()
    run_id = run.id
    policy_id = policy.id

    assert ExtractionRunService(session).record_noop_match(run_id, policy_id=policy_id)
    session.close()

    reopened = get_session(engine)
    saved_run = reopened.get(ExtractionRun, run_id)
    assert saved_run.policy_id == policy_id
    assert reopened.query(AuditEvent).filter_by(
        action="extraction.noop_matched", correlation_id="commit-noop-correlation"
    ).count() == 1
    assert reopened.query(AppEvent).filter_by(
        event_name="extraction_noop_matched", correlation_id="commit-noop-correlation"
    ).count() == 1
    reopened.close()
