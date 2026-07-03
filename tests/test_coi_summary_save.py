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
