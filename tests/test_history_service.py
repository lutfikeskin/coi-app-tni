"""Tests for policy history change detection."""

from types import SimpleNamespace

from core.history_service import HistoryService


class _StubSession:
    pass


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
