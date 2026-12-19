"""Tests for policy limit resolution from coverage rows."""

from types import SimpleNamespace

from policyextract.ontology.limits import (
    apply_derived_limit_display,
    format_policy_limits,
    resolve_limits_from_coverages,
    resolve_policy_limits,
)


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


def test_ntl_summary_does_not_backfill_trucking_liability():
    from policyextract.pipeline.coverage_backfill import synthesize_missing_coverages

    rows = [
        {
            "coverage_code": "NTL",
            "family": "non_trucking_liability",
            "limits": {"per_occurrence": 1000000, "aggregate": 1000000},
        }
    ]
    formatted = format_policy_limits(resolve_limits_from_coverages(rows))
    assert formatted["has_auto_liability"] is False
    assert formatted["liability_limit"] == ""
    assert formatted["has_non_trucking_liability"] is True
    assert formatted["non_trucking_liability_limit"] == "$1,000,000 Occ"
    assert formatted["non_trucking_liability_label"] == "Non-Trucking Liability"
    assert (
        synthesize_missing_coverages(rows, {"liability_limit": "$1,000,000"}, "commercial_auto")
        == []
    )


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
    assert formatted["has_reefer"] is False
    assert formatted["reefer_limit"] == ""


def test_resolve_reefer_separate_from_cargo():
    coverages = [
        {
            "coverage_code": "CARGO_LEGAL_LIAB",
            "family": "cargo",
            "limits": {"per_occurrence": 100000},
            "deductible": 1000,
        },
        {
            "coverage_code": "CARGO_REEFER",
            "family": "cargo",
            "limits": {"per_occurrence": 100000},
            "deductible": 2500,
        },
    ]
    view = resolve_limits_from_coverages(coverages)
    formatted = format_policy_limits(view)
    assert formatted["cargo_limit"] == "$100,000"
    assert formatted["cargo_deductible"] == "$1,000"
    assert formatted["has_cargo"] is True
    assert formatted["reefer_limit"] == "$100,000"
    assert formatted["reefer_deductible"] == "$2,500"
    assert formatted["has_reefer"] is True


def test_reefer_only_does_not_set_has_cargo_or_steal_cargo_limit():
    coverages = [
        {
            "coverage_code": "CARGO_REEFER",
            "family": "cargo",
            "limits": {"per_occurrence": 150000},
            "deductible": 2500,
        },
    ]
    view = resolve_limits_from_coverages(coverages)
    formatted = format_policy_limits(view)
    assert formatted["has_cargo"] is False
    assert formatted["cargo_limit"] == ""
    assert formatted["has_reefer"] is True
    assert formatted["reefer_limit"] == "$150,000"
    assert formatted["reefer_deductible"] == "$2,500"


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


def test_resolve_um_csl_from_orm_without_persisted_limit_structure():
    policy = SimpleNamespace(
        coverages=[
            _coverage(
                coverage_code="UM_CSL",
                family="uninsured_motorist",
                combined_single_limit=1_000_000,
            )
        ],
    )

    formatted = format_policy_limits(resolve_policy_limits(policy))

    assert formatted["um_uim_limit"] == "UMOnly: 1,000,000 CSL"


def test_apply_derived_limit_display_sets_flags_and_cargo():
    policy = {}
    coverages = [
        {
            "coverage_code": "CARGO_LEGAL_LIAB",
            "family": "cargo",
            "limit_structure": "per_occurrence",
            "limits": {"per_occurrence": 100000},
            "deductible": 1000,
        }
    ]

    apply_derived_limit_display(policy, coverages)

    assert policy["cargo_limit"] == "$100,000"
    assert policy["cargo_deductible"] == "$1,000"
    assert policy["has_cargo"] is True


def test_resolve_general_liability_occurrence_formats_coi_amount_without_suffix():
    policy = SimpleNamespace(
        coverages=[
            _coverage(
                coverage_code="GL_OCCURRENCE",
                family="general_liability",
                per_occurrence=2000000,
            )
        ],
    )
    view = resolve_policy_limits(policy)
    formatted = format_policy_limits(view)
    assert formatted["general_liability_limit"] == "$2,000,000 Occ"
    assert formatted["gl_occurrence_limit"] == "$2,000,000"
    assert formatted["has_general_liability"] is True


def test_resolve_general_liability_aggregate_fields_for_review_ui():
    coverages = [
        {
            "coverage_code": "GL_OCCURRENCE",
            "family": "general_liability",
            "limits": {"per_occurrence": 500000},
            "limit_structure": "per_occurrence",
        },
        {
            "coverage_code": "GL_AGGREGATE",
            "family": "general_liability",
            "limits": {"aggregate": 1000000},
            "limit_structure": "aggregate",
        },
        {
            "coverage_code": "GL_PRODUCTS_COMP_OPS",
            "family": "general_liability",
            "limits": {"aggregate": 1000000},
            "limit_structure": "aggregate",
        },
    ]

    formatted = format_policy_limits(resolve_limits_from_coverages(coverages))

    assert formatted["general_liability_limit"] == "$500,000 Occ"
    assert formatted["gl_occurrence_limit"] == "$500,000"
    assert formatted["gl_general_aggregate"] == "$1,000,000"
    assert formatted["gl_products_completed_operations_aggregate"] == "$1,000,000"


def test_derive_coverage_flags_from_families():
    from core.policy_limits import derive_coverage_flags

    policy = SimpleNamespace(
        coverages=[
            _coverage(
                coverage_code="AUTO_LIAB_CSL",
                family="auto_liability",
                combined_single_limit=1000000,
            ),
            _coverage(
                coverage_code="COLL",
                family="physical_damage",
                deductible=1000,
            ),
        ],
        has_auto_liability=False,
        has_general_liability=True,
        has_full_collision=False,
    )
    derive_coverage_flags(policy)
    assert policy.has_auto_liability is True
    assert policy.has_general_liability is False
    assert policy.has_full_collision is True


def test_coi_payload_flags_from_coverages():
    from core.coi_payload import COIService

    policy = SimpleNamespace(
        carrier_name="Test Carrier",
        underwriter_name=None,
        naic_number=None,
        policy_number="P-FLAGS",
        effective_date=None,
        expiration_date=None,
        insured_name="Insured",
        insured_address=None,
        insured_city=None,
        insured_state_code=None,
        insured_zip=None,
        coverages=[
            _coverage(
                coverage_code="AUTO_LIAB_CSL",
                family="auto_liability",
                combined_single_limit=1000000,
            )
        ],
        has_auto_liability=False,
        has_general_liability=False,
    )
    payload = COIService.build_generation_payload(policy)
    assert payload["has_auto_liability"] is True
    assert payload["has_general_liability"] is False
