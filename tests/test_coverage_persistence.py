"""Tests for coverage dict ↔ ORM persistence helpers."""

from types import SimpleNamespace

from core.coverage_persistence import append_coverage_from_dict, clone_coverage_row, coverage_to_dict
from core.database import Coverage, Policy


def test_coverage_to_dict_includes_limit_descriptor():
    cov = Coverage(
        coverage_code="MED_PAY",
        family="medical_payments",
        limit_descriptor="Included",
    )
    row = coverage_to_dict(cov)
    assert row["limit_descriptor"] == "Included"


def test_append_coverage_from_dict_persists_limit_descriptor():
    policy = Policy(policy_number="P-1")
    policy.coverages = []
    append_coverage_from_dict(
        policy,
        {
            "coverage_code": "MED_PAY",
            "family": "medical_payments",
            "limit_descriptor": "Included",
        },
        {},
    )
    assert policy.coverages[0].limit_descriptor == "Included"


def test_clone_coverage_row_preserves_limit_descriptor():
    source = Coverage(
        coverage_code="MED_PAY",
        family="medical_payments",
        limit_descriptor="Included",
    )
    cloned = clone_coverage_row(source)
    assert cloned.limit_descriptor == "Included"
    assert cloned.coverage_code == "MED_PAY"
