"""Unit tests for Process Policies review coverage editor helpers."""

import pandas as pd

from views.process_policies_review_form import (
    _coverage_editor_rows,
    _coverages_from_editor_rows,
    _merge_flat_has_flags,
)


def test_coverage_editor_rows_fallback_to_registry_display_name():
    rows = _coverage_editor_rows(
        [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "deductible": 1000,
                "vehicle_vin": "1FDBF6P86NKA63293",
                "limits": {},
            },
            {
                "coverage_code": "COLL",
                "family": "physical_damage",
                "deductible": 2500,
                "vehicle_vin": "3ALACWDT7FDGT3539",
                "limits": {},
            },
        ]
    )
    assert rows[0]["type"] == "Comprehensive / OTC"
    assert rows[1]["type"] == "Collision"
    assert rows[0]["deductible"] == 1000
    assert rows[1]["deductible"] == 2500


def test_coverages_from_editor_rows_keeps_code_when_type_empty():
    c_data = [
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limits": {},
            "vehicle_vin": "1FDBF6P86NKA63293",
        }
    ]
    edited = pd.DataFrame(
        [
            {
                "type": None,
                "coverage_code": "COMP",
                "vehicle_vin": "1FDBF6P86NKA63293",
                "per_occurrence": None,
                "aggregate": None,
                "combined_single_limit": None,
                "deductible": 1000,
            }
        ]
    )
    out = _coverages_from_editor_rows(c_data, edited)
    assert len(out) == 1
    assert out[0]["coverage_code"] == "COMP"
    assert out[0]["display_name"] == "Comprehensive / OTC"
    assert out[0]["type"] == "Comprehensive / OTC"
    assert out[0]["deductible"] == 1000


def test_coverages_from_editor_rows_removes_nullish_values_and_honors_clear():
    c_data = [
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limits": {"per_occurrence": 100000, "aggregate": None},
            "vehicle_vin": "1FDBF6P86NKA63293",
            "deductible": 1000,
        },
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limits": {"combined_single_limit": 1000000},
        },
    ]
    edited = pd.DataFrame(
        [
            {
                "type": "Comprehensive / OTC",
                "coverage_code": "COMP",
                "vehicle_vin": "<NA>",
                "per_occurrence": float("nan"),
                "aggregate": "nan",
                "combined_single_limit": None,
                "deductible": None,
            },
            {
                "type": "Auto Liability - Combined Single Limit",
                "coverage_code": "AUTO_LIAB_CSL",
                "vehicle_vin": float("nan"),
                "per_occurrence": None,
                "aggregate": None,
                "combined_single_limit": 1000000,
                "deductible": "null",
            },
        ]
    )

    rebuilt = _coverages_from_editor_rows(c_data, edited)

    assert "vehicle_vin" not in rebuilt[0]
    assert "deductible" not in rebuilt[0]
    assert "per_occurrence" not in rebuilt[0]["limits"]
    assert "vehicle_vin" not in rebuilt[1]
    assert rebuilt[1]["limits"]["combined_single_limit"] == 1000000
    assert "nan" not in str(rebuilt).lower()


def test_merge_flat_has_flags_ors_when_coverages_already_present():
    limit_display = {
        "has_general_liability": False,
        "has_auto_liability": False,
        "has_cargo": False,
        "has_reefer": False,
    }
    policy = {
        "liability_limit": "$1,000,000",
        "cargo_limit": "$100,000",
        "reefer_limit": "$100,000",
        "gl_occurrence_limit": "$1,000,000",
    }
    merged = _merge_flat_has_flags(limit_display, policy, {"policy_type": "commercial_auto"})
    assert merged["has_auto_liability"] is True
    assert merged["has_cargo"] is True
    assert merged["has_reefer"] is True
    assert merged["has_general_liability"] is True


def test_vin_physical_damage_deductibles_vary():
    from views.process_policies_review_form import _vin_physical_damage_deductibles_vary

    assert not _vin_physical_damage_deductibles_vary(
        [
            {
                "coverage_code": "COMP",
                "vehicle_vin": "1FDBF6P86NKA63293",
                "deductible": 1000,
            },
            {
                "coverage_code": "COMP",
                "vehicle_vin": "1FDBF9ZM6HKB18843",
                "deductible": 1000,
            },
        ]
    )
    assert _vin_physical_damage_deductibles_vary(
        [
            {
                "coverage_code": "COMP",
                "vehicle_vin": "1FDBF6P86NKA63293",
                "deductible": 1000,
            },
            {
                "coverage_code": "COMP",
                "vehicle_vin": "3ALACWDT7FDGT3539",
                "deductible": 2500,
            },
        ]
    )


def test_extraction_repair_audit_summary_lists_known_keys():
    from views.process_policies_review_form import _extraction_repair_audit_summary

    lines = _extraction_repair_audit_summary(
        {
            "general_liability_text_limits": [
                {"field": "gl_occurrence_limit"},
                {"field": "gl_general_aggregate"},
            ],
            "memo_cargo_reefer": [{"field": "cargo_limit"}],
            "memo_physical_damage": [
                {"vehicle_vin": "1FDBF6P86NKA63293"},
                {"vehicle_vin": "3ALACWDT7FDGT3539"},
            ],
            "backfilled_coverages": [
                {"coverage_code": "CARGO_REEFER"},
                {"coverage_code": "AUTO_LIAB_CSL"},
            ],
        }
    )
    assert any("GL text repair" in line for line in lines)
    assert any("cargo/reefer" in line for line in lines)
    assert any("Comp/Coll" in line for line in lines)
    assert any("CARGO_REEFER" in line for line in lines)
