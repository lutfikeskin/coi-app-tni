"""Tests for coverage dict ↔ ORM persistence helpers."""

import math

import pytest

from core.coverage_persistence import append_coverage_from_dict, clone_coverage_row, norm_vin
from core.database import Coverage, Policy, Vehicle
from policyextract.ontology.limits import coverage_to_dict


def test_coverage_to_dict_includes_limit_descriptor():
    cov = Coverage(
        coverage_code="MED_PAY",
        family="medical_payments",
        limit_descriptor="Included",
    )
    row = coverage_to_dict(cov)
    assert row["limit_descriptor"] == "Included"


def test_append_coverage_from_dict_persists_limit_descriptor():
    policy = Policy(policy_number="P-1")
    policy.coverages = []
    append_coverage_from_dict(
        policy,
        {
            "coverage_code": "MED_PAY",
            "family": "medical_payments",
            "limit_descriptor": "Included",
        },
        {},
    )
    assert policy.coverages[0].limit_descriptor == "Included"


def test_append_coverage_from_dict_treats_nan_limits_as_missing():
    policy = Policy(policy_number="P-1")
    policy.coverages = []

    append_coverage_from_dict(
        policy,
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limits": {"combined_single_limit": float("nan")},
            "deductible": math.nan,
        },
        {},
    )

    assert policy.coverages[0].combined_single_limit is None
    assert policy.coverages[0].deductible is None


@pytest.mark.parametrize(
    "code",
    [
        "APD",
        "COMP",
        "COLL",
        "NTL",
        "GAP",
        "COLL_WAIVER",
        "TOWING_STORAGE",
        "TRAILER_INTERCHANGE_COMP",
        "TRAILER_INTERCHANGE_COLL",
    ],
)
def test_documented_limits_validate_and_survive_mapping(code):
    from policyextract.ontology.normalization import enrich_coverage_from_registry
    from policyextract.ontology.registry import validate_coverage

    row = enrich_coverage_from_registry(
        {
            "coverage_code": code,
            "limits": {"per_occurrence": 66000},
            "deductible": 1000,
            "vehicle_vin": "1HGCM82633A004352",
        }
    )
    assert validate_coverage(row) == (True, None)
    policy = Policy(policy_number="SOURCE-LIMIT")
    vehicle = Vehicle(vin=row["vehicle_vin"])
    append_coverage_from_dict(policy, row, {vehicle.vin: vehicle})
    saved = policy.coverages[0]
    assert (saved.per_occurrence, saved.deductible, saved.vehicle) == (66000, 1000, vehicle)
    row["limits"]["per_person"] = 66000
    assert validate_coverage(row)[0] is False


def test_clone_coverage_row_preserves_limit_descriptor():
    source = Coverage(
        coverage_code="MED_PAY",
        family="medical_payments",
        limit_descriptor="Included",
    )
    cloned = clone_coverage_row(source)
    assert cloned.limit_descriptor == "Included"
    assert cloned.coverage_code == "MED_PAY"


def test_norm_vin_uses_strict_vehicle_vin_contract():
    assert norm_vin("1hgcm82633a004352") == "1HGCM82633A004352"
    assert norm_vin("vin123") is None
    assert norm_vin("N/A") is None


def test_append_coverage_from_dict_links_valid_vehicle_vin():
    policy = Policy(policy_number="P-1")
    policy.coverages = []
    vehicle = Vehicle(vin="1HGCM82633A004352")
    vin_to_vehicle = {norm_vin(vehicle.vin): vehicle}

    append_coverage_from_dict(
        policy,
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "vehicle_vin": "1hgcm82633a004352",
        },
        vin_to_vehicle,
    )

    assert policy.coverages[0].vehicle is vehicle


def test_append_coverage_from_dict_does_not_link_invalid_vehicle_vin():
    policy = Policy(policy_number="P-1")
    policy.coverages = []
    vehicle = Vehicle(vin="VIN123")
    vin_to_vehicle = {}
    normalized_vehicle_vin = norm_vin(vehicle.vin)
    if normalized_vehicle_vin:
        vin_to_vehicle[normalized_vehicle_vin] = vehicle

    append_coverage_from_dict(
        policy,
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "vehicle_vin": "VIN123",
        },
        vin_to_vehicle,
    )

    assert policy.coverages[0].vehicle is None
