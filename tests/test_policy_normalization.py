from core.application.policy_normalization import reconcile_flat_limits_into_coverages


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
