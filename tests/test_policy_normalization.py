from core.application.policy_factory import normalize_policy_data
from core.application.policy_normalization import (
    format_policy_type_label,
    reconcile_flat_limits_into_coverages,
)


def test_reconcile_flat_gl_review_fields_into_coverage_rows():
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "gl_occurrence_limit": "$500,000",
            "gl_general_aggregate": "$1,000,000",
            "gl_products_completed_operations_aggregate": "$1,000,000",
        },
        "coverages": [],
    }

    reconcile_flat_limits_into_coverages(payload)

    by_code = {row["coverage_code"]: row for row in payload["coverages"]}
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 500000}
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 1000000}
    assert by_code["GL_PRODUCTS_COMP_OPS"]["limits"] == {"aggregate": 1000000}


def test_reconcile_derives_legacy_general_liability_limit_from_gl_occurrence():
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "gl_occurrence_limit": "$500,000",
            "gl_general_aggregate": "$1,000,000",
        },
        "coverages": [],
    }

    reconcile_flat_limits_into_coverages(payload)

    assert payload["policy"]["general_liability_limit"] == "$500,000"
    assert payload["policy"]["general_liability_aggregate"] == "$1,000,000"


def test_normalize_policy_data_overlays_coi_summary_limits_before_reconcile():
    extraction_result = {
        "policy_data_source": "coi_summary",
        "classification": {"policy_type": "commercial_auto"},
        "policy": {"policy_number": "9300217157"},
        "coi_summary": {
            "policies": [
                {
                    "policy_number": "9300217157",
                    "policy_type": "commercial_auto",
                    "limits": {
                        "gl_occurrence_limit": "$1,000,000",
                        "gl_general_aggregate": "$2,000,000",
                        "gl_products_completed_operations_aggregate": "$2,000,000",
                    },
                }
            ]
        },
        "coverages": [],
    }

    normalized = normalize_policy_data(extraction_result)

    by_code = {row["coverage_code"]: row for row in normalized["coverages"]}
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 1000000}
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 2000000}
    assert by_code["GL_PRODUCTS_COMP_OPS"]["limits"] == {"aggregate": 2000000}


def test_normalize_policy_data_coerces_unknown_policy_type_to_commercial_auto():
    normalized = normalize_policy_data(
        {
            "classification": {"policy_type": "unknown"},
            "policy": {"policy_number": "POL-1"},
            "coverages": [],
        }
    )
    assert normalized["policy"]["policy_type"] == "commercial_auto"
    assert normalized["policy"]["account_type"] == "Commercial"


def test_format_policy_type_label_maps_unknown_to_commercial_auto():
    assert format_policy_type_label("unknown") == "Commercial Auto"
    assert format_policy_type_label(None) == "Commercial Auto"
    assert format_policy_type_label("personal_auto") == "Personal Auto"
