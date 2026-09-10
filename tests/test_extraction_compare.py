from accuracy_config import CARRIER_FIELD_WEIGHTS, COLLECTION_FIELDS
from core.extraction_compare import (
    compare_coverage_limits,
    compare_extraction_details,
    normalize_policy_field,
)


def test_comparison_reuses_supported_ingestion_dates():
    assert normalize_policy_field("effective_date", "04/29/2026") == "2026-04-29"
    assert normalize_policy_field("expiration_date", "04/29/2027") == "2027-04-29"
    assert normalize_policy_field("effective_date", "not a date") == "not a date"


def test_liability_csl_display_suffix_is_canonical_equivalent():
    assert normalize_policy_field("liability_limit", "$1,000,000 CSL") == "1000000"
    assert normalize_policy_field("liability_limit", "$1,000,000") == "1000000"
    assert normalize_policy_field("cargo_limit", "$1,000,000 CSL") == "1000000 csl"


def test_compare_identity_treats_string_null_as_none_for_vin_match():
    golden = {
        "_meta": {"identity_required": ["COMP"]},
        "coverages": [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "deductible": 1000,
                "limits": {},
                "vehicle_vin": "W1Y40BHY3NT108525",
                "hnoa_basis": "null",
                "hnoa_attached_to": "null",
            }
        ],
    }
    extracted = {
        "coverages": [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "deductible": 1000,
                "limits": {},
                "vehicle_vin": "W1Y40BHY3NT108525",
            }
        ],
    }

    errors, warnings = compare_coverage_limits(extracted, golden)

    assert errors == []
    assert warnings == []


def test_compare_missing_required_coverage_is_reported_once():
    golden = {
        "_meta": {"required_coverages": ["UM_CSL"]},
        "coverages": [
            {
                "coverage_code": "UM_CSL",
                "family": "uninsured_motorist",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 100000},
            }
        ],
    }
    extracted = {"coverages": []}

    errors, warnings = compare_coverage_limits(extracted, golden)

    assert warnings == []
    assert errors == ["CRITICAL coverage UM_CSL: missing from extraction"]


def test_detailed_compare_preserves_correct_and_incorrect_field_results():
    golden = {
        "_meta": {"compare_mode": "structured"},
        "policy": {"policy_number": "ABC-123"},
        "coverages": [
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "limits": {"per_occurrence": 100000},
            }
        ],
    }
    extracted = {
        "policy": {"policy_number": "ABC-123"},
        "coverages": [
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "limits": {"per_occurrence": 50000},
            }
        ],
    }

    comparison = compare_extraction_details(
        extracted,
        golden,
        carrier_config={
            "critical": ["policy_number"],
            "variable": ["coverages"],
            "skip": [],
        },
    )

    assert comparison.mode == "structured"
    assert [check.field for check in comparison.checks] == [
        "policy.policy_number",
        "coverages.CARGO_LEGAL_LIAB.presence",
        "coverages.CARGO_LEGAL_LIAB.limits.per_occurrence",
    ]
    assert [check.status for check in comparison.checks] == [
        "correct",
        "correct",
        "critical",
    ]
    assert comparison.safe_dict()["checks"][-1] == {
        "field": "coverages.CARGO_LEGAL_LIAB.limits.per_occurrence",
        "category": "coverage_limit",
        "status": "critical",
        "critical": True,
        "coverage_code": "CARGO_LEGAL_LIAB",
    }


def test_structured_compare_reports_unexpected_coverage_for_precision_metrics():
    comparison = compare_extraction_details(
        {
            "policy": {},
            "coverages": [{"coverage_code": "MED_PAY", "limits": {}}],
        },
        {
            "_meta": {"compare_mode": "structured"},
            "policy": {},
            "coverages": [{"coverage_code": "AUTO_LIAB_CSL", "limits": {}}],
        },
        carrier_config={"critical": [], "variable": [], "skip": []},
    )

    checks = comparison.safe_dict()["checks"]
    assert checks == [
        {
            "field": "coverages.AUTO_LIAB_CSL.presence",
            "category": "coverage_presence",
            "status": "critical",
            "critical": True,
            "coverage_code": "AUTO_LIAB_CSL",
        },
        {
            "field": "coverages.MED_PAY.presence",
            "category": "coverage_presence",
            "status": "warning",
            "critical": False,
            "coverage_code": "MED_PAY",
            "unexpected": True,
        },
    ]


def test_flat_compare_does_not_treat_partial_coverage_sample_as_exhaustive():
    comparison = compare_extraction_details(
        {
            "policy": {},
            "coverages": [
                {"coverage_code": "AUTO_LIAB_CSL", "limits": {}},
                {"coverage_code": "MED_PAY", "limits": {}},
            ],
        },
        {
            "_meta": {"compare_mode": "flat"},
            "policy": {},
            "coverages": [{"coverage_code": "AUTO_LIAB_CSL", "limits": {}}],
        },
        carrier_config={"critical": [], "variable": [], "skip": []},
    )

    assert comparison.warnings == []
    assert all(check.coverage_code != "MED_PAY" for check in comparison.checks)


def test_safe_field_paths_do_not_persist_vehicle_vins():
    comparison = compare_extraction_details(
        {
            "policy": {},
            "coverages": [
                {
                    "coverage_code": "COMP",
                    "vehicle_vin": "W1Y40BHY3NT108525",
                    "deductible": 1000,
                    "limits": {},
                }
            ],
        },
        {
            "_meta": {"compare_mode": "structured", "identity_required": ["COMP"]},
            "policy": {},
            "coverages": [
                {
                    "coverage_code": "COMP",
                    "vehicle_vin": "W1Y40BHY3NT108525",
                    "deductible": 1000,
                    "limits": {},
                }
            ],
        },
        carrier_config={"critical": [], "variable": [], "skip": []},
    )

    serialized = str(comparison.safe_dict())
    assert "W1Y40BHY3NT108525" not in serialized
    assert "coverages.COMP[vehicle].presence" in serialized


def test_one_extracted_coverage_cannot_satisfy_two_golden_rows():
    comparison = compare_extraction_details(
        {
            "policy": {},
            "coverages": [{"coverage_code": "COMP", "deductible": 1000, "limits": {}}],
        },
        {
            "_meta": {"compare_mode": "structured"},
            "policy": {},
            "coverages": [
                {"coverage_code": "COMP", "deductible": 1000, "limits": {}},
                {"coverage_code": "COMP", "deductible": 1000, "limits": {}},
            ],
        },
        carrier_config={"critical": [], "variable": [], "skip": []},
    )

    presence_checks = [
        check
        for check in comparison.checks
        if check.category == "coverage_presence"
    ]
    assert [check.status for check in presence_checks] == ["correct", "critical"]


def test_default_underwriter_name_is_critical_scalar_not_collection():
    config = dict(CARRIER_FIELD_WEIGHTS["default"])
    config["variable_count_tolerance"] = 1

    comparison = compare_extraction_details(
        {
            "policy": {"underwriter_name": "GEICO Marine Insurance Company"},
            "drivers": [],
            "vehicles": [],
            "coverages": [],
        },
        {
            "_meta": {"compare_mode": "flat"},
            "policy": {"underwriter_name": "United Financial Casualty Company"},
            "drivers": [],
            "vehicles": [],
            "coverages": [],
        },
        carrier_config=config,
    )

    fields = [check.field for check in comparison.checks]
    underwriter = next(
        check for check in comparison.checks if check.field == "policy.underwriter_name"
    )

    assert "policy.underwriter_name" in fields
    assert "collections.underwriter_name.count" not in fields
    assert set(config["variable"]) <= set(COLLECTION_FIELDS)
    assert underwriter.category == "policy"
    assert underwriter.critical is True
    assert underwriter.status == "critical"
    assert "United Financial Casualty Company" not in str(comparison.safe_dict())
    assert "GEICO Marine Insurance Company" not in str(comparison.safe_dict())
