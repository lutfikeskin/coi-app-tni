"""Tests for shared collection comparison helpers."""

from core.collection_compare import (
    driver_compare_sig,
    driver_record_from_row,
    sig_bool,
)
from core.database import Driver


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
