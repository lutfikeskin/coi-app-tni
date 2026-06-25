import pytest

from utils.naic_utils import (
    get_naic_for_carrier,
    normalize_naic,
    resolve_naic_number,
)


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
