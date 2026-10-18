import json

import pytest

from modules.extraction.evaluation.objective import (
    ObjectiveEvaluationError,
    collection_identity,
    compare_paired,
    evaluate_case,
    load_references,
    normalize_field,
    normalize_scalar,
    project_reference,
)
from scripts.run_objective_comparison import _application_payload, load_or_create_protocol


def reference(expected, *, exhaustive=(), uncertain=()):
    return {
        "case_id": "case-001",
        "pdf_sha256": "ignored-in-unit-test",
        "route": {"product_type": "commercial_auto", "document_type": "memorandum"},
        "review": {"status": "ai_source_checked", "human_reviewed": False},
        "expected": expected,
        "evidence": [{"path": "page-1", "page": 1, "quote": "source"}],
        "uncertain_fields": list(uncertain),
        "exhaustive_collections": list(exhaustive),
    }


def test_normalizes_currency_dates_and_empty_values_without_changing_meaning():
    assert normalize_scalar("$1,000.00") == 1000
    assert normalize_scalar("04/10/2026") == "2026-04-10"
    assert normalize_scalar("  Actual   Cash Value ") == "actual cash value"
    assert normalize_scalar("") is None


def test_field_normalization_preserves_identifier_zeroes_and_bool_types():
    assert normalize_field("policy.policy_number", "00123") != normalize_field(
        "policy.policy_number", 123
    )
    assert normalize_field("policy.insured_zip", "01234") != normalize_field(
        "policy.insured_zip", 1234
    )
    assert normalize_field("drivers[0].is_excluded", True) is not normalize_field(
        "drivers[0].is_excluded", 1
    )
    assert normalize_field("coverages[0].limits.per_occurrence", "$1,000") == 1000


def test_coverage_identity_keeps_same_code_rows_separate_by_vehicle():
    first = {"coverage_code": "COMP", "vehicle_vin": "VIN-A"}
    second = {"coverage_code": "COMP", "vehicle_vin": "VIN-B"}
    assert collection_identity("coverages", first) != collection_identity("coverages", second)


def test_single_vehicle_policy_wide_coverage_is_scope_equivalent_to_sole_vin():
    ref = reference(
        {
            "coverages": [
                {
                    "coverage_code": "AUTO_LIAB_CSL",
                    "vehicle_vin": "VIN-A",
                    "limits": {"combined_single_limit": 1000000},
                }
            ]
        },
        exhaustive=("coverages",),
    )
    actual = {
        "vehicles": [{"vin": "VIN-A"}],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "vehicle_vin": None,
                "limits": {"combined_single_limit": "$1,000,000"},
            }
        ],
    }
    result = evaluate_case(ref, actual)
    assert result["metrics"]["wrong_facts"] == 0
    assert result["metrics"]["critical_errors"] == 0


def test_evaluation_matches_collections_by_identity_and_not_list_position():
    ref = reference(
        {
            "coverages": [
                {"coverage_code": "COMP", "vehicle_vin": "VIN-A", "deductible": 1000},
                {"coverage_code": "COMP", "vehicle_vin": "VIN-B", "deductible": 500},
            ]
        },
        exhaustive=("coverages",),
    )
    actual = {
        "coverages": [
            {"coverage_code": "COMP", "vehicle_vin": "VIN-B", "deductible": "$500"},
            {"coverage_code": "COMP", "vehicle_vin": "VIN-A", "deductible": 1000},
        ]
    }
    result = evaluate_case(ref, actual)
    assert result["metrics"]["wrong_facts"] == 0
    assert result["metrics"]["missing_facts"] == 0
    # Presence plus code, deductible and scope are measured for each row.
    assert result["metrics"]["correct_facts"] == 8


def test_missing_and_wrong_facts_are_distinguished_and_unscoped_extra_is_not_hallucination():
    ref = reference(
        {
            "policy": {"policy_number": "ABC", "effective_date": "2026-01-01"},
            "vehicles": [{"vin": "VIN-A"}],
        }
    )
    result = evaluate_case(
        ref,
        {"policy": {"policy_number": "wrong"}, "vehicles": [{"vin": "VIN-A"}, {"vin": "VIN-B"}]},
    )
    assert result["metrics"]["wrong_facts"] == 1
    assert result["metrics"]["missing_facts"] == 1
    assert result["metrics"]["unsupported_extras"] == 0


def test_exhaustive_collection_reports_unsupported_extra():
    ref = reference({"coverages": [{"coverage_code": "AUTO_LIAB_CSL"}]}, exhaustive=("coverages",))
    result = evaluate_case(
        ref, {"coverages": [{"coverage_code": "AUTO_LIAB_CSL"}, {"coverage_code": "INVENTED"}]}
    )
    assert result["metrics"]["unsupported_extras"] == 1


def test_uncertain_field_is_excluded_without_reward_or_penalty():
    ref = reference(
        {"policy": {"premium": "100"}},
        uncertain=({"path": "policy.premium", "reason": "ambiguous"},),
    )
    result = evaluate_case(ref, {"policy": {"premium": "999"}})
    assert result["metrics"]["compared_facts"] == 0
    assert result["metrics"]["wrong_facts"] == 0
    assert result["checks"][0]["status"] == "excluded_uncertain"


def test_uncertain_coverage_pattern_excludes_the_declared_row_scope():
    ref = reference(
        {
            "coverages": [
                {"coverage_code": "UM_PD", "deductible": 200, "limits": {"per_occurrence": 0}}
            ]
        },
        uncertain=({"path": "coverages.UM_PD.limits", "reason": "included"},),
    )
    result = evaluate_case(
        ref,
        {
            "coverages": [
                {"coverage_code": "UM_PD", "deductible": 200, "limits": {"per_occurrence": 999}}
            ]
        },
    )
    assert result["metrics"]["wrong_facts"] == 0
    assert result["metrics"]["correct_facts"] == 3


def test_uncertain_coverage_vin_does_not_make_the_entire_row_missing():
    ref = reference(
        {"coverages": [{"coverage_code": "COMP", "vehicle_vin": "VIN-SOURCE", "deductible": 1000}]},
        uncertain=({"path": "coverages.COMP.vehicle_vin", "reason": "source VIN is unreadable"},),
    )
    result = evaluate_case(
        ref,
        {"coverages": [{"coverage_code": "COMP", "vehicle_vin": "VIN-MODEL", "deductible": 1000}]},
    )
    assert result["metrics"]["missing_facts"] == 0
    assert result["metrics"]["wrong_facts"] == 0
    assert result["metrics"]["correct_facts"] == 3


def test_provider_failure_is_counted_as_a_case_failure():
    result = evaluate_case(reference({"policy": {"policy_number": "ABC"}}), None)
    assert result["status"] == "provider_failure"
    assert result["checks"][0]["critical"] is True
    assert result["metrics"]["missing_facts"] == 1


def test_compare_paired_retains_source_review_provenance():
    refs = {"case-001": reference({"policy": {"policy_number": "ABC"}})}
    outputs = {
        "gemini": {"case-001": {"policy": {"policy_number": "ABC"}}},
        "luna": {"case-001": None},
    }
    report = compare_paired(refs, outputs)
    assert report["models"]["gemini"]["recall"] == 1
    assert report["models"]["luna"]["provider_failures"] == 1
    assert "ai_source_checked" in report["source_review_status"]


def test_controlled_projection_excludes_coi_only_roots_without_scoring_them():
    ref = reference(
        {
            "policy": {"policy_number": "ABC"},
            "insured": {"name": "Insured"},
            "policies": [{"policy_number": "ABC"}],
            "certificate_holder": {"name": "Holder"},
        }
    )
    projected = project_reference(ref, mode="controlled")
    assert set(projected["expected"]) == {"policy"}
    assert "insured.name" in projected["_contract_excluded_paths"]
    assert "policies" in projected["_contract_excluded_paths"]


def test_application_projection_uses_canonical_policy_without_duplicate_policies_root():
    ref = reference(
        {
            "policy": {"policy_number": "ABC"},
            "policies": [{"policy_number": "ABC"}],
            "producer": {"name": "Producer"},
        }
    )
    projected = project_reference(ref, mode="application")
    assert "policy" in projected["expected"]
    assert "policies" not in projected["expected"]
    assert "policies" in projected["_contract_excluded_paths"]
    assert "producer" in projected["expected"]


def test_application_payload_projects_coi_summary_roots_without_replacing_canonical_policy():
    actual = {
        "policy": {"policy_number": "canonical"},
        "coi_summary": {
            "policies": [{"policy_number": "coi"}],
            "insured": {"name": "Insured"},
            "certificate_holder": {"name": "Holder"},
        },
    }
    projected = _application_payload(actual, {})
    assert projected["policy"]["policy_number"] == "canonical"
    assert projected["policies"][0]["policy_number"] == "coi"
    assert projected["insured"]["name"] == "Insured"


def test_endorsement_controlled_projection_scores_only_endorsement_contract():
    ref = reference(
        {"endorsement": {"parent_policy_number": "ABC"}, "policy": {"policy_number": "ABC"}},
    )
    ref["route"] = {"extraction_goal": "endorsement_summary"}
    projected = project_reference(ref, mode="controlled")
    assert set(projected["expected"]) == {"endorsement"}


def test_provider_failure_stays_in_the_fact_denominator():
    refs = {"case-001": reference({"policy": {"policy_number": "ABC"}})}
    summary = compare_paired(refs, {"gemini": {"case-001": None}, "luna": {"case-001": None}})[
        "models"
    ]["gemini"]
    assert summary["compared_facts"] == 1
    assert summary["provider_failures"] == 1


def test_load_references_rejects_non_source_checked_or_missing_evidence(tmp_path):
    bad = reference({"policy": {}}, exhaustive=())
    bad["review"]["status"] = "human_reviewed"
    (tmp_path / "case-001.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ObjectiveEvaluationError, match="review status"):
        load_references(tmp_path)


def test_resume_protocol_rejects_changed_code_or_reference_digest(tmp_path):
    protocol = {
        "protocol_id": "objective",
        "cohort_sha256": "cohort-a",
        "source_reference_sha256": "refs-a",
        "code_sha256": "code-a",
        "controls": {"cache": "off"},
        "controlled_case_ids": ["case-001"],
        "excluded_nonextractable_case_ids": [],
    }
    path = tmp_path / "protocol.json"
    load_or_create_protocol(path, protocol)
    assert (
        load_or_create_protocol(path, {**protocol, "created_at": "later"})["code_sha256"]
        == "code-a"
    )
    with pytest.raises(ObjectiveEvaluationError, match="different frozen protocol"):
        load_or_create_protocol(path, {**protocol, "code_sha256": "code-b"})
