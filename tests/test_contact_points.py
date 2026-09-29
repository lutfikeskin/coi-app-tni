"""Phone and email normalization for party contact points."""

import pytest

from core.contact_points import (
    ContactPointInput,
    contact_point_inputs,
    normalize_email,
    normalize_phone,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("(555) 201-7788", "+15552017788"),
        ("1-555-201-7788", "+15552017788"),
        ("+1 555 201 7788", "+15552017788"),
        ("+44 20 7946 0958", "+442079460958"),
        ("555-201-7788 ext. 12", "+15552017788"),
        ("555.201.7788 x9", "+15552017788"),
        ("555-201-7788 #4", "+15552017788"),
        ("2017788", "2017788"),
        ("201-778", None),
        ("", None),
        (None, None),
        ("call me", None),
    ],
)
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" Dana@Example.COM ", "dana@example.com"),
        ("ops+coi@acme.example", "ops+coi@acme.example"),
        ("dana@example", None),
        ("dana@@example.com", None),
        ("@example.com", None),
        ("dana @example.com", None),
        ("dana@.com", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_email(raw, expected):
    assert normalize_email(raw) == expected


def test_inputs_drop_invalid_and_duplicates_and_cap_per_kind():
    phones = [
        ("(555) 201-7788", "WORK"),
        ("555-201-7788", "MOBILE"),
        ("bad", "HOME"),
        *[(f"555-201-770{i}", None) for i in range(6)],
    ]
    emails = [("Dana@Example.com", "WORK"), ("dana@example.com", "HOME"), ("nope", None)]

    inputs = contact_point_inputs(phones, emails, limit_per_kind=3)

    assert inputs == [
        ContactPointInput("phone", "(555) 201-7788", "+15552017788", "work"),
        ContactPointInput("phone", "555-201-7700", "+15552017700", None),
        ContactPointInput("phone", "555-201-7701", "+15552017701", None),
        ContactPointInput("email", "Dana@Example.com", "dana@example.com", "work"),
    ]
