from __future__ import annotations

from modules.extraction.evaluation.normalization_v2 import normalize, prepare_pair
from modules.extraction.evaluation.objective import compare_paired, evaluate_case
from scripts.run_objective_comparison import PROTOCOL_ID, protocol_manifest


def _reference(expected):
    return {
        "case_id": "case-v2",
        "expected": expected,
        "review": {"status": "ai_source_checked", "human_reviewed": False},
        "evidence": [{"path": "page-1", "page": 1, "quote": "source"}],
    }


def _full_vehicle_pair(
    *,
    actual_vehicle_order=("VIN-C", "VIN-A", "VIN-B"),
    source_vehicle_order=("VIN-A", "VIN-B", "VIN-C"),
    actual_deductible=1000,
):
    expected = {
        "vehicles": [{"vin": vin, "year": 2020} for vin in source_vehicle_order],
        "coverages": [
            {"coverage_code": "COMP", "vehicle_vin": vin, "deductible": 1000}
            for vin in source_vehicle_order
        ],
    }
    actual = {
        "vehicles": [{"vin": vin, "year": 2020} for vin in actual_vehicle_order],
        "coverages": [{"coverage_code": "COMP", "deductible": actual_deductible}],
    }
    return expected, actual


def test_full_source_vehicle_set_expands_one_unscoped_row_using_model_vins():
    expected, actual = _full_vehicle_pair()

    prepared = prepare_pair(expected, actual)

    assert [row["vehicle_vin"] for row in prepared.actual["coverages"]] == [
        "VIN-C",
        "VIN-A",
        "VIN-B",
    ]
    assert prepared.expansions == (
        {
            "coverage_code": "comp",
            "source_row_count": 3,
            "expanded_row_count": 3,
            "basis": "source_full_vehicle_set_and_identical_non_vin_facts",
        },
    )
    result = evaluate_case(_reference(prepared.expected), prepared.actual)
    assert result["metrics"]["missing_facts"] == 0
    assert result["metrics"]["wrong_facts"] == 0


def test_expansion_does_not_hide_a_limit_or_deductible_mismatch():
    expected, actual = _full_vehicle_pair(actual_deductible=500)

    prepared = prepare_pair(expected, actual)
    result = evaluate_case(_reference(prepared.expected), prepared.actual)

    assert len(prepared.actual["coverages"]) == 3
    assert result["metrics"]["missing_facts"] == 0
    assert result["metrics"]["wrong_facts"] == 3


def test_single_scoped_row_does_not_satisfy_policywide_source_for_multi_vehicle_policy():
    expected = {
        "vehicles": [{"vin": "VIN-A"}, {"vin": "VIN-B"}, {"vin": "VIN-C"}],
        "coverages": [{"coverage_code": "COMP", "deductible": 1000}],
    }
    actual = {
        "vehicles": [{"vin": "VIN-A"}, {"vin": "VIN-B"}, {"vin": "VIN-C"}],
        "coverages": [{"coverage_code": "COMP", "vehicle_vin": "VIN-A", "deductible": 1000}],
    }

    result = evaluate_case(_reference(expected), actual)

    assert result["metrics"]["missing_facts"] > 0
    assert result["metrics"]["critical_errors"] > 0


def test_scoped_policywide_equivalence_remains_valid_for_one_vehicle():
    expected = {
        "vehicles": [{"vin": "VIN-A"}],
        "coverages": [{"coverage_code": "COMP", "deductible": 1000}],
    }
    actual = {
        "vehicles": [{"vin": "VIN-A"}],
        "coverages": [{"coverage_code": "COMP", "vehicle_vin": "VIN-A", "deductible": 1000}],
    }

    result = evaluate_case(_reference(expected), actual)

    assert result["metrics"]["missing_facts"] == 0
    assert result["metrics"]["wrong_facts"] == 0


def test_two_of_three_model_vehicles_does_not_expand_comp_rows():
    expected, actual = _full_vehicle_pair(actual_vehicle_order=("VIN-A", "VIN-B"))

    prepared = prepare_pair(expected, actual)
    result = evaluate_case(_reference(prepared.expected), prepared.actual)

    assert prepared.expansions == ()
    assert len(prepared.actual["coverages"]) == 1
    assert result["metrics"]["missing_facts"] > 0


def test_source_rows_must_cover_every_source_vehicle_before_expansion():
    expected, actual = _full_vehicle_pair()
    expected["coverages"] = expected["coverages"][:2]

    prepared = prepare_pair(expected, actual)

    assert prepared.expansions == ()
    assert len(prepared.actual["coverages"]) == 1


def test_source_non_vin_facts_must_be_identical_before_expansion():
    expected, actual = _full_vehicle_pair()
    expected["coverages"][1]["deductible"] = 500

    prepared = prepare_pair(expected, actual)

    assert prepared.expansions == ()
    assert len(prepared.actual["coverages"]) == 1


def test_competing_scoped_model_row_disables_expansion():
    expected, actual = _full_vehicle_pair()
    actual["coverages"].append(
        {"coverage_code": "COMP", "vehicle_vin": "VIN-A", "deductible": 1000}
    )

    prepared = prepare_pair(expected, actual)

    assert prepared.expansions == ()
    assert len(prepared.actual["coverages"]) == 2


def test_nested_policy_collection_is_copied_without_mutating_input():
    expected, actual = _full_vehicle_pair()
    nested_expected = {"policy": expected}
    nested_actual = {"policy": actual}

    prepared = prepare_pair(nested_expected, nested_actual)

    assert len(prepared.actual["policy"]["coverages"]) == 3
    assert actual["coverages"] == [{"coverage_code": "COMP", "deductible": 1000}]


def test_vin_suffix_is_preserved_until_source_semantics_are_defined():
    expected = {
        "vehicles": [{"vin": "1HGCM82633A004352"}],
        "coverages": [
            {
                "coverage_code": "COMP",
                "vehicle_vin": "1HGCM82633A004352",
                "deductible": 1000,
            }
        ],
    }
    actual = {
        "vehicles": [{"vin": "1HGCM82633A004352-ABCDEF"}],
        "coverages": [{"coverage_code": "COMP", "deductible": 1000}],
    }

    prepared = prepare_pair(expected, actual)

    assert prepared.actual["vehicles"][0]["vin"] == "1HGCM82633A004352-ABCDEF"
    assert prepared.expansions == ()


def test_provider_failure_is_kept_as_a_pair_without_synthetic_rows():
    expected, _ = _full_vehicle_pair()

    prepared = prepare_pair(expected, None)

    assert prepared.actual is None
    assert prepared.expansions == ()


def test_normalize_accepts_projected_reference_for_rescore_integration():
    expected, actual = _full_vehicle_pair()

    prepared = normalize(_reference(expected), actual)

    assert len(prepared.actual["coverages"]) == 3


def test_compare_paired_applies_v2_normalization_without_manual_preprocessing():
    expected, actual = _full_vehicle_pair()
    reference = _reference(expected)
    outputs = {
        "gemini": {"case-v2": actual},
        "luna": {"case-v2": actual},
    }

    report = compare_paired({"case-v2": reference}, outputs)

    assert report["scoring_version"] == 2
    assert report["models"]["gemini"]["missing_facts"] == 0
    assert report["models"]["luna"]["wrong_facts"] == 0
    for model in ("gemini", "luna"):
        metadata = report["normalization"]["per_model_case"][model]["case-v2"]
        assert metadata["coverage_expansions"][0]["expanded_row_count"] == 3


def test_protocol_v2_records_normalizer_and_fingerprints_its_source():
    protocol = protocol_manifest(
        {"cases": [{"id": "case-v2"}]},
        {"case-v2": _reference({"policy": {"policy_number": "P-1"}})},
        "cohort-sha",
    )

    assert PROTOCOL_ID.endswith("_v2")
    assert protocol["protocol_id"] == PROTOCOL_ID
    assert protocol["scoring_version"] == 2
    assert protocol["controls"]["scoring_normalization"].startswith("objective_v2_")
    assert protocol["code_sha256"]
