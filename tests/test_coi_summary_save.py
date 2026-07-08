from core.application.coi_summary_save import (
    build_coi_summary_extraction_payload,
    group_coi_summary_policies,
)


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

    assert result.skipped_count == 2
    assert list(result.grouped.keys()) == ["COI-1"]
    assert len(result.grouped["COI-1"]) == 2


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
            "policy_type": "commercial_auto",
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

    by_code = {row["coverage_code"]: row for row in payload["coverages"]}
    assert payload["policy"]["gl_occurrence_limit"] == "$1,000,000"
    assert payload["policy"]["gl_general_aggregate"] == "$2,000,000"
    assert payload["policy"]["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 1000000}
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 2000000}
    assert by_code["GL_PRODUCTS_COMP_OPS"]["limits"] == {"aggregate": 2000000}
