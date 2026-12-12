"""Tests for extraction payload canonicalization."""

from core.extraction_canonical import canonicalize_extraction_payload
from policyextract.ontology.limits import apply_derived_limit_display


def test_evaluation_does_not_manufacture_a_link_to_the_only_vehicle():
    payload = {
        "coverages": [
            {"coverage_code": code, "family": "physical_damage", "deductible": 1000}
            for code in ("COMP", "COLL")
        ],
        "vehicles": [{"vin": "1" * 17}],
    }
    assert canonicalize_extraction_payload(payload)["coverages"] == payload["coverages"]


def test_apply_derived_limit_display_overwrites_flat_fields():
    policy = {"liability_limit": "1,000,000"}
    coverages = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1000000},
        }
    ]

    apply_derived_limit_display(policy, coverages)

    assert policy["liability_limit"] == "$1,000,000 CSL"
    assert policy["has_auto_liability"] is True


def test_apply_derived_limit_display_noop_for_empty_coverages():
    policy = {"liability_limit": "$500,000"}
    apply_derived_limit_display(policy, [])
    assert policy["liability_limit"] == "$500,000"


def test_canonicalize_extraction_payload_deep_copies():
    payload = {
        "policy": {"liability_limit": "1,000,000"},
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
            }
        ],
        "vehicles": [{"vin": "W1Y40BHY3NT108525"}],
    }

    canonical = canonicalize_extraction_payload(payload)

    assert canonical is not payload
    assert canonical["policy"]["liability_limit"] == "$1,000,000 CSL"
    assert payload["policy"]["liability_limit"] == "1,000,000"
