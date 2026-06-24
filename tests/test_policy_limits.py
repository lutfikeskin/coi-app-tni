"""Tests for policy limit resolution from coverage rows."""

from types import SimpleNamespace

from core.policy_limits import format_policy_limits, resolve_policy_limits, resolve_limits_from_coverages


def _coverage(**kwargs):
    defaults = {
        "coverage_code": None,
        "family": None,
        "per_person": None,
        "per_accident": None,
        "per_occurrence": None,
        "combined_single_limit": None,
        "aggregate": None,
        "deductible": None,
        "limit_descriptor": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_resolve_auto_liability_csl():
    policy = SimpleNamespace(
        coverages=[
            _coverage(
                coverage_code="AUTO_LIAB_CSL",
                family="auto_liability",
                combined_single_limit=1000000,
            )
        ],
    )
    view = resolve_policy_limits(policy)
    formatted = format_policy_limits(view)
    assert formatted["liability_limit"] == "$1,000,000 CSL"
    assert formatted["has_auto_liability"] is True


def test_resolve_cargo_with_deductible():
    policy = SimpleNamespace(
        coverages=[
            _coverage(
                coverage_code="CARGO_LEGAL_LIAB",
                family="cargo",
                per_occurrence=750000,
                deductible=1000,
            )
        ],
    )
    view = resolve_policy_limits(policy)
    formatted = format_policy_limits(view)
    assert formatted["cargo_limit"] == "$750,000"
    assert formatted["cargo_deductible"] == "$1,000"
    assert formatted["has_cargo"] is True


def test_resolve_limits_from_synthesized_coverage_rows():
    coverages = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limits": {"combined_single_limit": 1000000},
            "limit_structure": "csl",
        },
        {
            "coverage_code": "CARGO_LEGAL_LIAB",
            "family": "cargo",
            "limits": {"per_occurrence": 250000},
            "deductible": 500,
        },
        {
            "coverage_code": "MED_PAY",
            "family": "medical_payments",
            "limits": {},
            "limit_descriptor": "Included",
        },
    ]
    view = resolve_limits_from_coverages(coverages)
    formatted = format_policy_limits(view)
    assert formatted["liability_limit"] == "$1,000,000 CSL"
    assert formatted["cargo_limit"] == "$250,000"
    assert formatted["med_pay_limit"] == "Included"


def test_resolve_med_pay_from_orm_limit_descriptor():
    policy = SimpleNamespace(
        coverages=[
            _coverage(
                coverage_code="MED_PAY",
                family="medical_payments",
                limit_descriptor="Included",
            )
        ],
    )
    view = resolve_policy_limits(policy)
    formatted = format_policy_limits(view)
    assert formatted["med_pay_limit"] == "Included"
