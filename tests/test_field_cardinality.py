"""Unit tests for FieldCardinality ontology and resolve_distinct_normalized."""

from __future__ import annotations

from core.document_intelligence_contracts import FieldCandidate
from core.field_cardinality import (
    FieldCardinality,
    cardinality_for_field,
    resolve_distinct_normalized,
)


def test_unknown_field_defaults_to_scalar():
    assert cardinality_for_field("policy.policy_number") is FieldCardinality.SCALAR
    assert cardinality_for_field("unknown.field") is FieldCardinality.SCALAR


def test_vin_and_form_number_are_collection():
    assert cardinality_for_field("vehicles[].vin") is FieldCardinality.COLLECTION
    assert (
        cardinality_for_field("endorsement.endorsement_form_number")
        is FieldCardinality.COLLECTION
    )


def test_zero_keys_yield_no_valid_candidates():
    resolution = resolve_distinct_normalized("vehicles[].vin", {})
    assert resolution.reason_code == "no_valid_candidates"
    assert resolution.selected is None


def test_one_key_yields_single_normalized_value():
    candidate = FieldCandidate("vehicles[].vin", "1FTBW2CM5HKA12345", "test", ())
    resolution = resolve_distinct_normalized(
        "vehicles[].vin", {"1FTBW2CM5HKA12345": candidate}
    )
    assert resolution.reason_code == "single_normalized_value"
    assert resolution.selected is candidate


def test_collection_multi_distinct_yields_multiple_expected():
    a = FieldCandidate("vehicles[].vin", "1FTBW2CM5HKA12345", "test", ())
    b = FieldCandidate("vehicles[].vin", "JH4KA8260MC000000", "test", ())
    resolution = resolve_distinct_normalized(
        "vehicles[].vin",
        {"1FTBW2CM5HKA12345": a, "JH4KA8260MC000000": b},
    )
    assert resolution.reason_code == "resolution.multiple_expected"
    assert resolution.selected is None


def test_form_number_collection_multi_distinct_yields_multiple_expected():
    a = FieldCandidate(
        "endorsement.endorsement_form_number", "CA 20 01", "test", ()
    )
    b = FieldCandidate(
        "endorsement.endorsement_form_number", "CA 99 10", "test", ()
    )
    resolution = resolve_distinct_normalized(
        "endorsement.endorsement_form_number",
        {"CA 20 01": a, "CA 99 10": b},
    )
    assert resolution.reason_code == "resolution.multiple_expected"
    assert resolution.selected is None


def test_scalar_multi_distinct_yields_conflicting_scalar():
    a = FieldCandidate("policy.policy_number", "A", "test", ())
    b = FieldCandidate("policy.policy_number", "B", "test", ())
    resolution = resolve_distinct_normalized(
        "policy.policy_number",
        {"A": a, "B": b},
    )
    assert resolution.reason_code == "resolution.conflicting_scalar"
    assert resolution.selected is None
