"""Tests for extraction payload canonicalization."""

import pytest

from core.extraction_canonical import canonicalize_extraction_payload
from policyextract.ontology.limits import apply_derived_limit_display


@pytest.mark.parametrize("count", [0, 1, 2])
def test_only_a_sole_vehicle_takes_unassigned_vehicle_coverages(count):
    payload = {
        "coverages": [
            {"coverage_code": code, "family": "physical_damage", "deductible": 1000}
            for code in ("COMP", "COLL", "TRAILER_INTERCHANGE_COLL")
        ],
        "vehicles": [{"vin": str(n) * 17} for n in range(1, count + 1)],
    }
    rows = canonicalize_extraction_payload(payload)["coverages"]
    vin = "1" * 17 if count == 1 else None
    # Trailer interchange can apply across the fleet, so it never takes a vehicle.
    assert [row.get("vehicle_vin") for row in rows] == [vin, vin, None]
    assert "vehicle_vin" not in payload["coverages"][0]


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
