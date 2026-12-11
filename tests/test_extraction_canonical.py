"""Tests for extraction payload canonicalization."""

from core.extraction_canonical import canonicalize_extraction_payload
from policyextract.ontology.limits import apply_derived_limit_display
from policyextract.pipeline.canonical import bind_single_vehicle_coverage_vins


def test_bind_single_vehicle_coverage_vins_attaches_physical_damage_rows():
    coverages = [
        {"coverage_code": "COMP", "family": "physical_damage", "deductible": 1000},
        {"coverage_code": "COLL", "family": "physical_damage", "deductible": 1000},
        {"coverage_code": "AUTO_LIAB_CSL", "family": "auto_liability"},
    ]
    vehicles = [{"vin": "W1Y40BHY3NT108525"}]

    bind_single_vehicle_coverage_vins(coverages, vehicles)

    assert coverages[0]["vehicle_vin"] == "W1Y40BHY3NT108525"
    assert coverages[1]["vehicle_vin"] == "W1Y40BHY3NT108525"
    assert "vehicle_vin" not in coverages[2]


def test_bind_single_vehicle_coverage_vins_skips_multiple_vehicles():
    coverages = [{"coverage_code": "COMP", "family": "physical_damage"}]
    vehicles = [{"vin": "VIN1"}, {"vin": "VIN2"}]

    bind_single_vehicle_coverage_vins(coverages, vehicles)

    assert "vehicle_vin" not in coverages[0]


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
