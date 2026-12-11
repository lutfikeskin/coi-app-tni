from core.policy_limits import overlay_coi_policy_row
from policyextract.ontology.limits import (
    derive_legacy_gl_flat_fields,
    has_general_liability_from_flat,
)


def test_derive_legacy_gl_flat_fields_maps_canonical_keys():
    policy = {
        "gl_occurrence_limit": "$1,000,000",
        "gl_general_aggregate": "$2,000,000",
    }

    derive_legacy_gl_flat_fields(policy)

    assert policy["general_liability_limit"] == "$1,000,000"
    assert policy["general_liability_aggregate"] == "$2,000,000"


def test_has_general_liability_from_flat_detects_gl_occurrence():
    assert has_general_liability_from_flat({"gl_occurrence_limit": "$1,000,000"})
    assert not has_general_liability_from_flat({})


def test_overlay_coi_policy_row_includes_gl_flat_limits():
    base = {"insured_name": "Acme LLC"}
    row = {
        "policy_number": "9300217157",
        "carrier_name": "GEICO",
        "limits": {
            "liability_limit": "$1,000,000",
            "gl_occurrence_limit": "$1,000,000",
            "gl_general_aggregate": "$2,000,000",
            "gl_products_completed_operations_aggregate": "$2,000,000",
        },
    }

    merged = overlay_coi_policy_row(base, row)

    assert merged["policy_number"] == "9300217157"
    assert merged["gl_occurrence_limit"] == "$1,000,000"
    assert merged["gl_general_aggregate"] == "$2,000,000"
    assert merged["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert merged["insured_name"] == "Acme LLC"
