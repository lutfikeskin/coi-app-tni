from types import SimpleNamespace

import pytest

from policyextract._util.naic import normalize_naic, resolve_naic_number
from utils.naic_utils import get_naic_for_carrier, normalize_policy_naic_fields, resolve_review_naic


def test_normalize_naic_accepts_five_digit_codes():
    assert normalize_naic("12345") == "12345"
    assert normalize_naic(" 01234 ") == "01234"


@pytest.mark.parametrize("value", ["1234", "123456", "abcde", "null", "", None])
def test_normalize_naic_rejects_invalid_or_nullish_values(value):
    assert normalize_naic(value) is None


def test_resolve_naic_prefers_valid_explicit_value():
    assert (
        resolve_naic_number(
            explicit_naic="12345",
            carrier_name="Progressive",
            underwriter_name="United Financial Casualty Co",
        )
        == "12345"
    )


def test_resolve_naic_falls_back_from_invalid_explicit_to_registry():
    assert (
        resolve_naic_number(
            explicit_naic="ABCDE",
            carrier_name="Progressive",
            underwriter_name="United Financial Casualty Co",
        )
        == "11770"
    )


def test_resolve_naic_prefers_underwriter_before_brand_carrier():
    assert (
        resolve_naic_number(
            carrier_name="Progressive",
            underwriter_name="United Financial Casualty Co",
        )
        == "11770"
    )


def test_existing_progressive_and_geico_mappings_resolve():
    assert resolve_naic_number(carrier_name="Progressive") == "24260"
    assert resolve_naic_number(carrier_name="GEICO") == "37923"
    assert get_naic_for_carrier("GEICO Casualty Company") == "41491"


def test_normalize_policy_naic_fields_preserves_valid_explicit_naic():
    policy_data = {
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
        "naic_number": "12345",
    }

    normalize_policy_naic_fields(policy_data)

    assert policy_data["naic_number"] == "12345"


def test_normalize_policy_naic_fields_resolves_invalid_explicit_from_registry():
    policy_data = {
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
        "naic_number": "BAD",
    }

    normalize_policy_naic_fields(policy_data)

    assert policy_data["naic_number"] == "11770"


def test_normalize_policy_naic_fields_sets_none_when_invalid_and_unresolved():
    policy_data = {
        "carrier_name": "Unknown Carrier",
        "naic_number": "BAD",
    }

    normalize_policy_naic_fields(policy_data)

    assert policy_data["naic_number"] is None


def test_normalize_policy_naic_fields_re_resolves_existing_policy_insurer_change():
    policy_data = {
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
    }
    existing_policy = SimpleNamespace(
        carrier_name="Old Carrier",
        underwriter_name=None,
        naic_number="12345",
    )

    normalize_policy_naic_fields(policy_data, existing_policy)

    assert policy_data["naic_number"] == "11770"


def test_normalize_policy_naic_fields_leaves_unrelated_update_untouched():
    policy_data = {"insured_name": "Updated Test"}
    existing_policy = SimpleNamespace(
        carrier_name="Progressive",
        underwriter_name="United Financial Casualty Co",
        naic_number="12345",
    )

    normalize_policy_naic_fields(policy_data, existing_policy)

    assert "naic_number" not in policy_data


def test_resolve_review_naic_prefers_valid_explicit_value():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "12345",
        }
    )

    assert value == "12345"
    assert warning is None


def test_resolve_review_naic_replaces_invalid_extracted_value_from_registry():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "BAD",
        }
    )

    assert value == "11770"
    assert warning == "Invalid extracted NAIC was replaced from the carrier registry."


def test_resolve_review_naic_warns_when_missing_and_unresolved():
    value, warning = resolve_review_naic(
        {
            "carrier_name": "Unknown Carrier",
            "underwriter_name": None,
            "naic_number": None,
        }
    )

    assert value == ""
    assert warning == "Missing NAIC. Enter a 5-digit NAIC code before issuing a COI."
