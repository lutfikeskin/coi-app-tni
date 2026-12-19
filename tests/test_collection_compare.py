"""Tests for shared collection comparison helpers."""

from core.collection_compare import (
    coverage_compare_sig,
    driver_compare_sig,
    driver_record_from_row,
    policy_collection_payload,
    sig_bool,
)
from core.database import AdditionalInterest, Coverage, Driver, Policy, Vehicle
from policyextract._util.nullish import is_nullish


def test_sig_bool_treats_false_and_none_as_not_excluded():
    assert sig_bool(False) == ""
    assert sig_bool(None) == ""
    assert sig_bool(0) == ""
    assert sig_bool("false") == ""
    assert sig_bool("") == ""


def test_sig_bool_treats_true_as_excluded():
    assert sig_bool(True) == "1"
    assert sig_bool(1) == "1"
    assert sig_bool("true") == "1"


def test_driver_compare_sig_ignores_name_casing():
    db_driver = Driver(full_name="Abdulhaluk Alkis", license_number="D1", is_excluded=False)
    extract_driver = {
        "full_name": "abdulhaluk alkis",
        "license_number": "d1",
    }
    assert driver_compare_sig(db_driver) == driver_compare_sig(extract_driver)


def test_driver_compare_sig_matches_omitted_is_excluded_with_db_false():
    db_driver = Driver(full_name="Jane Driver", license_number="D1", is_excluded=False)
    extract_driver = {"full_name": "Jane Driver", "license_number": "D1"}
    assert driver_compare_sig(db_driver) == driver_compare_sig(extract_driver)


def test_driver_compare_sig_flags_excluded_change():
    included = Driver(full_name="Jane Driver", license_number="D1", is_excluded=False)
    excluded = Driver(full_name="Jane Driver", license_number="D1", is_excluded=True)
    assert driver_compare_sig(included) != driver_compare_sig(excluded)


def test_driver_record_from_row_coerces_defaults():
    row = driver_record_from_row({"full_name": "Jane Driver", "license_number": "D1"})
    assert row == {
        "full_name": "Jane Driver",
        "license_number": "D1",
        "is_excluded": False,
    }

    orm = Driver(full_name="Jane Driver", license_number="D1", is_excluded=True)
    assert driver_record_from_row(orm)["is_excluded"] is True


def test_nullish_values_include_editor_and_legacy_representations():
    assert is_nullish(float("nan")) is True
    assert is_nullish("<NA>") is True
    assert is_nullish("nan") is True
    assert is_nullish("null") is True
    assert is_nullish(0) is False


def test_coverage_signature_treats_nullish_editor_values_as_absent():
    stored = {
        "coverage_code": "AUTO_LIAB_CSL",
        "family": "auto_liability",
        "limits": {"combined_single_limit": 1_000_000},
    }
    from_editor = {
        "coverage_code": "AUTO_LIAB_CSL",
        "family": "auto_liability",
        "vehicle_vin": float("nan"),
        "deductible": "<NA>",
        "limits": {
            "combined_single_limit": 1_000_000,
            "per_person": "nan",
        },
    }
    assert coverage_compare_sig(stored) == coverage_compare_sig(from_editor)


def test_coverage_signature_matches_editor_float_and_persisted_integer_limits():
    stored = {"coverage_code": "COMP", "deductible": 1000, "limits": {}}
    from_editor = {"coverage_code": "COMP", "deductible": 1000.0, "limits": {}}
    assert coverage_compare_sig(stored) == coverage_compare_sig(from_editor)


def test_policy_collection_payload_contains_all_saved_collections():
    policy = Policy(policy_number="SNAP-100")
    vehicle = Vehicle(vin="1FDBF6P86NKA63293", year=2022, make="Ford", model="F-550")
    policy.vehicles.append(vehicle)
    policy.drivers.append(Driver(full_name="Jane Driver", license_number="D1"))
    policy.coverages.append(Coverage(coverage_code="COMP", deductible=1000, vehicle=vehicle))
    policy.additional_interests.append(
        AdditionalInterest(name="Lender", interest_type="Loss Payee")
    )

    payload = policy_collection_payload(policy)

    assert payload["vehicles"][0]["vin"] == "1FDBF6P86NKA63293"
    assert payload["drivers"][0]["full_name"] == "Jane Driver"
    assert payload["coverages"][0]["vehicle_vin"] == "1FDBF6P86NKA63293"
    assert payload["additional_interests"][0]["name"] == "Lender"
