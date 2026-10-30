"""Reading the policy number out of a Bitrix deal's policy number field."""

from __future__ import annotations

import pytest

from integrations.bitrix.policy_numbers import CLEAN, NOTE, UNREADABLE, read_policy_number


@pytest.mark.parametrize(
    "raw",
    [
        "9300157018",
        "CA 1234567",
        "ABC-123-456",
        "0123 4567 8901",
        "PPA1234567",
        "BA12345 A",
        "1234567 FAO",
        "Q1234567-01",
        "12-34",
        "123456/01",
        "123456+01",
        "02-123456-789012",
    ],
)
def test_a_clean_field_is_used_exactly_as_before(raw):
    reading = read_policy_number(f"  {raw} ")

    assert reading == read_policy_number(raw)
    assert (reading.number, reading.status) == (raw, CLEAN)
    assert reading.has_issue is False


@pytest.mark.parametrize(
    "raw,number",
    [
        ("9300157018 (switched over to Geico from FAO renewal)", "9300157018"),
        ("123456 - renewal", "123456"),
        ("123456: old carrier", "123456"),
        ("123456 old carrier", "123456"),
        ("CA 1234567 renewal", "CA 1234567"),
        ("01-AB-123456 (auto)", "01-AB-123456"),
        ("1234567890 cancelled 01/02/2026", "1234567890"),
        ("1234567890 01/02/2026", "1234567890"),
        ("1234567890 (cancelled 1/2/2026)", "1234567890"),
        ("ABC1234567 $1,200 renewal", "ABC1234567"),
    ],
)
def test_a_note_after_the_number_is_ignored(raw, number):
    reading = read_policy_number(raw)

    assert (reading.number, reading.status) == (number, NOTE)
    assert reading.has_issue is True


@pytest.mark.parametrize(
    "raw",
    [
        "123456 / 789012",
        "123456 & 789012",
        "ABC123456-01; AB1234567-01",
        "123456789 1234567890",
        "123456789 1234567890 (old and new)",
        "123456 renewed as 789012",
        "123456 (GL) 789012",
        "renewal 123456",
        "Pending",
    ],
)
def test_a_field_that_cannot_be_read_safely_matches_nothing(raw):
    reading = read_policy_number(raw)

    assert (reading.number, reading.status) == (None, UNREADABLE)


def test_an_empty_field_has_no_number_and_no_issue():
    assert read_policy_number(None) == read_policy_number("   ")
    assert (read_policy_number("").number, read_policy_number("").status) == (None, CLEAN)
