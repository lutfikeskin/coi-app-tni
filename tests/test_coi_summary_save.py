from core.application.coi_summary_save import (
    build_coi_summary_extraction_payload,
    group_coi_summary_policies,
)
import pytest
from core.application.errors import ApplicationValidationError


@pytest.mark.parametrize("conflict", [
    {"carrier_name": "Another Carrier"}, {"effective_date": "2026-02-01"},
    {"limits": {"liability_limit": "$2,000,000"}},
])
def test_coi_builder_rejects_contradictory_rows(conflict):
    row = {"policy_number": "COI-1", "carrier_name": "Carrier", "effective_date": "2026-01-01",
           "limits": {"liability_limit": "$1,000,000"}}
    with pytest.raises(ApplicationValidationError, match="conflicting"):
        build_coi_summary_extraction_payload("COI-1", [row, {**row, **conflict}], {}, {})


def test_group_coi_summary_policies_skips_invalid_rows():
    summary = {
        "policies": [
            {"policy_number": "COI-1"},
            {"policy_number": ""},
            "bad-row",
            {"policy_number": "COI-1", "carrier_name": "Second Row"},
        ]
    }

    result = group_coi_summary_policies(summary)

    assert list(result) == ["COI-1"]
    assert len(result["COI-1"]) == 2


def test_same_policy_auto_and_cargo_rows_remain_reviewable():
    from core.application.coi_summary_save import prepare_single_policy_extraction
    from core.application.extraction_review import resolve_review_edits

    rows = [
        {"policy_number": "COI-1", "carrier_name": "Carrier", "policy_type": "automobile_liability",
         "limits": {"liability_limit": "$1,000,000"}},
        {"policy_number": "COI-1", "carrier_name": "Carrier", "policy_type": "motor_truck_cargo",
         "limits": {"cargo_limit": "$100,000", "cargo_deductible": "$1,000"}},
    ]
    source = {"classification": {"policy_type": "commercial_auto", "document_type": "certificate_of_insurance"},
              "coi_summary": {"policies": rows}}
    resolved = resolve_review_edits(prepare_single_policy_extraction(source))
    by_code = {row["coverage_code"]: row for row in resolved["coverages"]}
    assert resolved["policy"]["policy_number"] == "COI-1"
    assert by_code["AUTO_LIAB_CSL"]["limits"]["combined_single_limit"] == 1000000
    assert by_code["CARGO_LEGAL_LIAB"]["limits"]["per_occurrence"] == 100000
    assert by_code["CARGO_LEGAL_LIAB"]["deductible"] == 1000


def test_build_coi_summary_extraction_payload_shapes_policy_block():
    summary = {
        "insured": {"name": "Acme LLC", "city": "Dallas", "state_code": "TX"},
        "producer": {"name": "Producer Co"},
        "policies": [],
    }
    extraction_result = {
        "classification": {"policy_type": "commercial_auto", "document_type": "coi"},
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }
    rows = [
        {
            "policy_number": "COI-99",
            "carrier_name": "GEICO",
            "limits": {"liability_limit": "$1,000,000"},
            "policy_type": "commercial_auto",
        }
    ]

    payload = build_coi_summary_extraction_payload(
        "COI-99",
        rows,
        summary,
        extraction_result,
    )

    assert payload["policy_data_source"] == "coi_summary"
    assert payload["policy"]["policy_number"] == "COI-99"
    assert payload["policy"]["insured_name"] == "Acme LLC"
    assert payload["policy"]["insured_city"] == "Dallas"
    assert payload["policy"]["liability_limit"] == "$1,000,000"
    assert payload["coi_summary"]["merged_row_count"] == 1


def test_build_coi_summary_payload_backfills_repaired_gl_coverage_rows():
    from core.application.extraction_review import resolve_review_edits
    summary = {
        "insured": {"name": "Rebber United Group LLC"},
        "producer": {},
        "policies": [],
    }
    extraction_result = {
        "classification": {"policy_type": "commercial_auto", "document_type": "memorandum"},
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }
    rows = [
        {
            "policy_number": "9300217157",
            "carrier_name": "GEICO",
            "policy_type": "commercial_general_liability",
            "limits": {
                "gl_occurrence_limit": "$1,000,000",
                "gl_general_aggregate": "$2,000,000",
                "gl_products_completed_operations_aggregate": "$2,000,000",
            },
        }
    ]

    payload = build_coi_summary_extraction_payload(
        "9300217157",
        rows,
        summary,
        extraction_result,
    )

    payload = resolve_review_edits(payload)
    assert payload["classification"]["policy_type"] == "commercial_auto"
    by_code = {row["coverage_code"]: row for row in payload["coverages"]}
    assert payload["policy"]["gl_occurrence_limit"] == "$1,000,000"
    assert payload["policy"]["gl_general_aggregate"] == "$2,000,000"
    assert payload["policy"]["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 1000000}
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 2000000}
    assert by_code["GL_PRODUCTS_COMP_OPS"]["limits"] == {"aggregate": 2000000}


def test_multiple_policy_numbers_are_rejected_by_direct_persistence(mock_db_session):
    from core.application.policy_persistence import PolicyPersistenceService
    payload = {"policy_data_source": "coi_summary", "coi_summary": {"policies": [
        {"policy_number": "A"}, {"policy_number": "B"},
    ]}}
    with pytest.raises(ApplicationValidationError, match="multiple policies"):
        PolicyPersistenceService(mock_db_session).save_policy_from_extraction(payload)
