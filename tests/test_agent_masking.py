"""Masking of VINs, emails and phones before tool data reaches the model (audit L4)."""

import time

import pytest

from core.application.agent.masking import (
    field_kind,
    mask_email,
    mask_fields,
    mask_phone,
    mask_text,
    mask_vin,
)


@pytest.mark.parametrize(
    ("masker", "value", "expected"),
    [
        (mask_vin, "1FUJHHDR0LLLH1234", "…LH1234"),
        (mask_vin, " 1FUJ HHDR0 LLLH1234 ", "…LH1234"),
        (mask_vin, None, None),
        (mask_vin, "", ""),
        (mask_email, "jane.doe@example.com", "j…@example.com"),
        (mask_email, "a@b.co, ops@carrier.example.com", "a…@b.co, o…@carrier.example.com"),
        (mask_email, "not an address", "…"),
        (mask_email, None, None),
        (mask_phone, "+1 (555) 010-0100", "…0100"),
        (mask_phone, "x12", "…"),
        (mask_phone, "", ""),
    ],
)
def test_maskers_keep_only_the_recognizable_part(masker, value, expected):
    assert masker(value) == expected


def test_field_names_decide_what_is_masked():
    assert field_kind("vehicle_vin") == "vin"
    assert field_kind("bitrix_contact_email") == "email"
    assert field_kind("Primary Phone") == "phone"
    assert field_kind("license_number") == "license"
    assert field_kind("has_email") == "email"
    assert field_kind("policy_number") is None
    record = {
        "policy_number": "9300217157",
        "vehicles": [{"vin": "1FUJHHDR0LLLH1234", "year": 2020}],
        "contact": {"email": "jane@example.com", "phone": "555-010-0100"},
        "license_number": "D1234567",
        "has_email": True,
    }
    assert mask_fields(record) == {
        "policy_number": "9300217157",
        "vehicles": [{"vin": "…LH1234", "year": 2020}],
        "contact": {"email": "j…@example.com", "phone": "…0100"},
        "has_email": True,
    }
    assert mask_fields("D1234567", "license_number") == "…"


def test_free_text_masks_addresses_and_only_mixed_17_character_vins():
    text = "Call jane@example.com about 1FUJHHDR0LLLH1234; policy 12345678901234567 stays."
    assert mask_text(text) == (
        "Call j…@example.com about 1FUJHHDR0LLLH1234; policy 12345678901234567 stays."
    )
    assert mask_text(text, vins=True) == (
        "Call j…@example.com about …LH1234; policy 12345678901234567 stays."
    )
    assert mask_text({"a": ["x@y.io", 3]}) == {"a": ["x…@y.io", 3]}
    assert mask_text("Mail josé@example.com or 用户@例子.公司.") == (
        "Mail j…@example.com or 用…@例子.公司."
    )
    assert mask_text("(ops+coi@carrier.example.com)") == "(o…@carrier.example.com)"
    assert mask_text("@team handles it") == "@team handles it"
    assert mask_text("a@b.com/c@d.com|e@f.org") == "a…@b.com/c…@d.com|e…@f.org"
    assert mask_text('Write "John Doe"@example.com or ops@[192.0.2.1].') == (
        "Write …@example.com or …@[…]."
    )
    record = {"title": "Truck 1FUJHHDR0LLLH1234", "policy_number": "AB12CD34EF56GH78J"}
    assert mask_text(record, vins=True) == {
        "title": "Truck …LH1234",
        "policy_number": "AB12CD34EF56GH78J",
    }


def test_masking_long_text_stays_fast():
    # Long runs of address-like characters without an "@" must not go quadratic.
    hostile = ("a" * 20_000 + " ") * 2 + "c@" + "b." * 10_000 + " " + "1A" * 10_000
    started = time.perf_counter()
    mask_text(hostile, vins=True)
    assert time.perf_counter() - started < 1.0
