"""Tests for policy history change detection."""

from types import SimpleNamespace

from core.database import Coverage, Policy
from core.history_service import HistoryService
from policyextract.ontology.limits import FLAT_LIMIT_POLICY_KEYS


class _StubSession:
    pass


def test_interest_only_preview_does_not_emit_flat_limit_changes(mock_db_session):
    policy = Policy(policy_number="HIST-AI-1", insured_name="Acme")
    policy.coverages.append(
        Coverage(
            coverage_code="CARGO",
            family="cargo",
            type="Cargo",
            per_occurrence=100000,
            deductible=1000,
        )
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    changed, changes, _ = HistoryService(mock_db_session).preview_changes(
        policy,
        {
            "additional_interests": [
                {
                    "name": "4U Logistics LLC",
                    "address": "9235 SW 8th St",
                    "interest_type": "Additional Insured",
                }
            ]
        },
    )

    assert changed is True
    fields = {change["field"] for change in changes}
    assert fields == {"additional_interests"}
    assert not fields.intersection(FLAT_LIMIT_POLICY_KEYS)


def test_coverage_sig_detects_limit_descriptor_change():
    svc = HistoryService(_StubSession())
    before = {
        "coverage_code": "MED_PAY",
        "family": "medical_payments",
        "limits": {},
        "limit_descriptor": "Included",
    }
    after = {
        "coverage_code": "MED_PAY",
        "family": "medical_payments",
        "limits": {},
        "limit_descriptor": "Statutory",
    }
    assert svc._coverage_sig(before) != svc._coverage_sig(after)


def test_coverage_sig_orm_limit_descriptor():
    svc = HistoryService(_StubSession())
    cov = SimpleNamespace(
        coverage_code="MED_PAY",
        family="medical_payments",
        type="Med Pay",
        vehicle=None,
        per_person=None,
        per_accident=None,
        per_occurrence=None,
        combined_single_limit=None,
        aggregate=None,
        deductible=None,
        limit_descriptor="Included",
    )
    sig = svc._coverage_sig(cov)
    assert sig[-1] == "included"
