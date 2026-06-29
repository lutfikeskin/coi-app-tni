from core.extraction_compare import compare_coverage_limits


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
