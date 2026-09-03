"""Tests for the Milestone 2 source-neutral canonical policy contract."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import FrozenInstanceError
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from core.canonical_policy import (
    DRAFT_VERSION,
    SNAPSHOT_VERSION,
    CanonicalPolicyDraft,
    CanonicalPolicyError,
    CanonicalPolicySnapshot,
    SourceProvenance,
    canonical_snapshot_bytes,
    canonical_snapshot_hash,
    canonical_snapshot_json,
    content_to_dict,
    draft_from_normalized_payload,
    draft_to_dict,
    is_canonical_noop,
    parse_canonical_json,
    snapshot_from_dict,
    snapshot_from_draft,
    snapshot_from_json,
    snapshot_from_policy_projection,
    snapshot_to_dict,
    snapshot_to_policy_projection,
)
from core.database import AdditionalInterest, Coverage, Driver, Policy, Vehicle

VALID_VIN = "1HGCM82633A004352"
DOC_SHA256 = hashlib.sha256(b"canonical-policy-fixture").hexdigest()


def _source(**overrides):
    payload = {
        "source_kind": "document",
        "source_system": "extraction",
        "occurred_at": "2026-04-01T12:00:00",
        "actor_user_id": 9,
        "correlation_id": "corr-1",
        "document_id": 44,
        "document_type": "declaration_page",
        "extraction_run_id": 88,
        "source_document_sha256": DOC_SHA256,
    }
    payload.update(overrides)
    return payload


def _policy_facts(**overrides):
    payload = {
        "policy_number": "ABC-1001",
        "carrier_name": "Acme Mutual",
        "underwriter_name": "Jane Underwriter",
        "naic_number": "12345",
        "account_type": "Commercial",
        "state": "TX",
        "financial_responsibility_name": "Acme FR",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
        "insured_name": "Pat Insured",
        "business_name": "Pat Hauling LLC",
        "insured_address": "1 Main St",
        "insured_city": "Austin",
        "insured_state_code": "TX",
        "insured_zip": "78701",
        "premium_amount": "1500.00",
        "premium_currency": "usd",
    }
    payload.update(overrides)
    return payload


def _payload(**overrides):
    payload = {
        "tenant_id": 7,
        "source": _source(),
        "policy": _policy_facts(),
        "vehicles": [
            {
                "year": 2020,
                "make": "Honda",
                "model": "Civic",
                "vin": f"  {VALID_VIN.lower()}  ",
                "gvw": 3500,
                "vehicle_type": "sedan",
                "chassis": None,
                "body": None,
            }
        ],
        "drivers": [
            {
                "full_name": "Pat Driver",
                "license_number": "D100",
                "is_excluded": False,
            }
        ],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "type": "Auto Liability",
                "combined_single_limit": 1_000_000,
                "vehicle_vin": VALID_VIN.lower(),
            }
        ],
        "additional_interests": [
            {
                "name": "Bank One",
                "address": "2 Finance Way",
                "interest_type": "Loss Payee",
            }
        ],
        "product_extensions": {"commercial_auto.fleet_rating": "A"},
    }
    payload.update(overrides)
    return payload


def _draft(**overrides) -> CanonicalPolicyDraft:
    return draft_from_normalized_payload(_payload(**overrides))


def _snapshot(**overrides) -> CanonicalPolicySnapshot:
    return snapshot_from_draft(_draft(**overrides))


def test_version_constants_are_independently_named():
    assert DRAFT_VERSION == "canonical-policy-draft/v1"
    assert SNAPSHOT_VERSION == "canonical-policy-snapshot/v1"
    assert DRAFT_VERSION != SNAPSHOT_VERSION


def test_unknown_draft_version_is_rejected():
    with pytest.raises(CanonicalPolicyError, match="unsupported draft version"):
        draft_from_normalized_payload(_payload(version="canonical-policy-draft/v0"))


def test_unknown_snapshot_version_is_rejected():
    with pytest.raises(CanonicalPolicyError, match="unsupported snapshot version"):
        snapshot_from_dict(
            {
                "version": "canonical-policy-snapshot/v0",
                "tenant_id": 7,
                "source": _source(),
                "content": snapshot_to_dict(_snapshot())["content"],
            }
        )


def test_snapshot_version_is_not_accepted_as_draft_version():
    with pytest.raises(CanonicalPolicyError, match="unsupported draft version"):
        draft_from_normalized_payload(_payload(version=SNAPSHOT_VERSION))


def test_snapshot_requires_positive_tenant_and_never_defaults():
    for tenant_id in (0, -1, None, True, "7"):
        with pytest.raises(CanonicalPolicyError, match="tenant_id"):
            draft_from_normalized_payload(_payload(tenant_id=tenant_id))


def test_snapshot_never_infers_tenant_from_policy_id():
    policy = Policy(id=1, policy_number="ABC-1001", insured_name="Pat")
    with pytest.raises(CanonicalPolicyError, match="tenant_id"):
        snapshot_from_policy_projection(policy, None, _source())
    snapshot = snapshot_from_policy_projection(policy, 7, _source())
    assert snapshot.tenant_id == 7
    assert snapshot.tenant_id != policy.id


def test_snapshot_requires_usable_policy_number():
    for policy_number in (None, "", "   ", "---"):
        draft = _draft(policy=_policy_facts(policy_number=policy_number))
        with pytest.raises(CanonicalPolicyError, match="usable policy number"):
            snapshot_from_draft(draft)


def test_types_are_frozen():
    snapshot = _snapshot()
    with pytest.raises(FrozenInstanceError):
        snapshot.tenant_id = 99
    with pytest.raises(FrozenInstanceError):
        snapshot.content.identity.carrier_name = "Other"


def test_full_replacement_semantics_include_missing_scalars_and_empty_collections():
    draft = draft_from_normalized_payload(
        {
            "tenant_id": 7,
            "source": _source(),
            "policy": {"policy_number": "ABC-1001"},
        }
    )
    content = content_to_dict(draft.content)
    assert content["vehicles"] == []
    assert content["drivers"] == []
    assert content["coverages"] == []
    assert content["additional_interests"] == []
    assert content["product_extensions"] == {}
    assert content["identity"]["carrier_name"] is None
    assert content["named_insured"]["insured_name"] is None
    assert content["premium"]["amount"] is None
    assert content["premium"]["display"] is None
    assert "policy_number" in content["identity"]
    encoded = json.dumps(content)
    assert "carrier_name" in encoded
    snapshot = snapshot_from_draft(draft)
    projection = snapshot_to_policy_projection(snapshot)
    assert projection["vehicles"] == []
    assert projection["policy"]["carrier_name"] is None
    assert projection["policy"]["premium"] is None


def test_adapters_do_not_mutate_input_payload():
    payload = _payload()
    original = copy.deepcopy(payload)
    draft_from_normalized_payload(payload)
    assert payload == original


def test_naic_enrichment_does_not_mutate_caller_payload_bytes():
    policy = _policy_facts(carrier_name="Progressive")
    policy.pop("naic_number")
    payload = _payload(policy=policy)
    before = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()

    draft = draft_from_normalized_payload(payload)

    after = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    assert after == before
    assert draft.content.identity.naic_number == "24260"


@pytest.mark.parametrize("source_kind", ["document", "api", "import", "manual"])
def test_all_source_kinds_converge_on_the_same_content_hash(source_kind):
    snapshot = _snapshot(source=_source(source_kind=source_kind, source_system=source_kind))
    assert snapshot.source.source_kind == source_kind
    assert canonical_snapshot_hash(snapshot) == canonical_snapshot_hash(_snapshot())


def test_unknown_source_kind_is_rejected():
    with pytest.raises(CanonicalPolicyError, match="unsupported source_kind"):
        _draft(source=_source(source_kind="bitrix"))


def test_provenance_is_excluded_from_content_hash_and_is_a_noop():
    first = _snapshot(source=_source(actor_user_id=1, correlation_id="a"))
    second = _snapshot(
        source=_source(
            source_kind="manual",
            source_system="review-ui",
            actor_user_id=99,
            correlation_id="b",
            document_id=None,
            extraction_run_id=None,
            source_document_sha256=None,
        )
    )
    assert first.source != second.source
    assert canonical_snapshot_hash(first) == canonical_snapshot_hash(second)
    assert canonical_snapshot_bytes(first) == canonical_snapshot_bytes(second)
    assert is_canonical_noop(first, second) is True


def test_cross_tenant_snapshots_are_not_noops():
    left = snapshot_from_draft(_draft(tenant_id=7))
    right = snapshot_from_draft(_draft(tenant_id=8))
    assert canonical_snapshot_hash(left) == canonical_snapshot_hash(right)
    assert is_canonical_noop(left, right) is False


def test_policy_number_date_vin_and_premium_normalization_are_equivalent():
    baseline = _snapshot(policy=_policy_facts(premium="$1,500.00|USD"))
    equivalent = _snapshot(
        policy=_policy_facts(
            policy_number="abc 1001",
            effective_date=date(2026, 1, 1),
            expiration_date=datetime(2027, 1, 1, 8, 30),
            premium_amount=None,
            premium_currency=None,
            premium="$1,500.00|USD",
        ),
        vehicles=[
            {
                "year": "2020",
                "make": "Honda",
                "model": "Civic",
                "vin": VALID_VIN.lower(),
                "gvw": "3500",
                "vehicle_type": "sedan",
            }
        ],
    )
    assert equivalent.content.identity.policy_number == "ABC1001"
    assert equivalent.content.term.effective_date == "2026-01-01"
    assert equivalent.content.vehicles[0].vin == VALID_VIN
    assert equivalent.content.premium.amount == "1500"
    assert equivalent.content.premium.currency == "USD"
    assert is_canonical_noop(baseline, equivalent) is True


def test_nullish_and_boolean_normalization():
    draft = _draft(
        policy=_policy_facts(underwriter_name=" n/a ", business_name=""),
        drivers=[{"full_name": "Pat Driver", "license_number": "D100", "is_excluded": "yes"}],
    )
    assert draft.content.identity.underwriter_name is None
    assert draft.content.named_insured.business_name is None
    assert draft.content.drivers[0].is_excluded is True


def test_coverage_integer_limits_and_descriptors():
    snapshot = _snapshot(
        coverages=[
            {
                "coverage_code": "MED_PAY",
                "family": "medical",
                "type": "Med Pay",
                "limits": {"per_person": "5000"},
                "limit_descriptor": "Included",
                "deductible": "0",
            }
        ]
    )
    coverage = snapshot.content.coverages[0]
    assert coverage.per_person == 5000
    assert coverage.deductible == 0
    assert coverage.limit_descriptor == "Included"


def test_collection_order_is_normalized_while_duplicates_are_preserved():
    first = _snapshot(
        vehicles=[
            {"year": 2019, "make": "Ford", "vin": "1FTFW1ET0EFA00001"},
            {"year": 2020, "make": "Honda", "vin": VALID_VIN},
        ]
    )
    second = _snapshot(
        vehicles=[
            {"year": 2020, "make": "Honda", "vin": VALID_VIN},
            {"year": 2019, "make": "Ford", "vin": "1FTFW1ET0EFA00001"},
        ]
    )
    duplicated = _snapshot(
        vehicles=[
            {"year": 2020, "make": "Honda", "vin": VALID_VIN},
            {"year": 2020, "make": "Honda", "vin": VALID_VIN},
        ]
    )
    assert is_canonical_noop(first, second) is True
    assert is_canonical_noop(first, duplicated) is False
    assert len(content_to_dict(duplicated.content)["vehicles"]) == 2


def test_material_content_change_is_not_a_noop():
    baseline = _snapshot()
    changed = _snapshot(policy=_policy_facts(carrier_name="Other Mutual"))
    assert is_canonical_noop(baseline, changed) is False
    assert canonical_snapshot_hash(baseline) != canonical_snapshot_hash(changed)


def test_derived_display_confidence_audit_and_assignment_fields_are_excluded():
    policy = Policy(
        id=11,
        customer_id=3,
        account_id=4,
        policy_number="ABC-1001",
        carrier_name="Acme Mutual",
        insured_name="Pat Insured",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
        classification_confidence="high",
        classification_signals='{"x": 1}',
        field_confidences={"insured_name": 0.9},
        extraction_extras='{"legacy": true}',
        has_full_collision=True,
        has_general_liability=True,
        has_auto_liability=True,
        status="Active",
        policy_status="active",
        premium_source="manual",
        premium_match_status="matched",
    )
    other = Policy(
        id=99,
        customer_id=30,
        account_id=40,
        policy_number="ABC-1001",
        carrier_name="Acme Mutual",
        insured_name="Pat Insured",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
        classification_confidence="low",
        field_confidences={"insured_name": 0.1},
        extraction_extras='{"legacy": false}',
        has_full_collision=False,
        status="Expired",
    )
    first = snapshot_from_policy_projection(policy, 7, _source())
    second = snapshot_from_policy_projection(other, 7, _source(source_kind="manual"))
    assert is_canonical_noop(first, second) is True
    projection = snapshot_to_policy_projection(first)
    assert "customer_id" not in projection["policy"]
    assert "account_id" not in projection["policy"]
    assert "classification_confidence" not in projection["policy"]
    assert "field_confidences" not in projection["policy"]
    assert "extraction_extras" not in projection["policy"]
    assert "has_full_collision" not in projection["policy"]


def test_product_extensions_are_namespaced_and_hashed():
    baseline = _snapshot()
    changed = _snapshot(product_extensions={"commercial_auto.fleet_rating": "B"})
    assert is_canonical_noop(baseline, changed) is False
    with pytest.raises(CanonicalPolicyError, match="namespaced"):
        _snapshot(product_extensions={"fleet_rating": "A"})


def test_product_extensions_are_deep_frozen_and_hash_stable_after_caller_mutation():
    nested = {"tier": "A", "notes": ["one"]}
    extensions = {"commercial_auto.fleet_rating": nested}
    snapshot = _snapshot(product_extensions=extensions)
    digest = canonical_snapshot_hash(snapshot)

    nested["tier"] = "Z"
    nested["notes"].append("two")
    extensions["commercial_auto.extra"] = 1

    assert canonical_snapshot_hash(snapshot) == digest
    frozen = snapshot.content.product_extensions["commercial_auto.fleet_rating"]
    assert frozen["tier"] == "A"
    assert frozen["notes"] == ("one",)
    with pytest.raises(TypeError):
        snapshot.content.product_extensions["commercial_auto.fleet_rating"] = "no"
    with pytest.raises(TypeError):
        frozen["tier"] = "no"
    with pytest.raises(TypeError):
        frozen["notes"][0] = "no"


def test_product_extensions_reject_unsafe_or_colliding_nested_keys():
    with pytest.raises(CanonicalPolicyError, match="must be strings"):
        _snapshot(product_extensions={"commercial_auto.meta": {1: "a"}})
    with pytest.raises(CanonicalPolicyError, match="must be strings"):
        _snapshot(product_extensions={"commercial_auto.meta": {True: "a"}})
    with pytest.raises(CanonicalPolicyError, match="colliding nested mapping keys"):
        _snapshot(product_extensions={"commercial_auto.meta": {"a": 1, " a ": 2}})
    with pytest.raises(CanonicalPolicyError, match="collide after normalization"):
        _snapshot(
            product_extensions={
                "commercial_auto.x": 1,
                " commercial_auto.x ": 2,
            }
        )
    with pytest.raises(CanonicalPolicyError, match="must be non-empty"):
        _snapshot(product_extensions={"commercial_auto.meta": {"": 1}})


def test_projection_adapters_round_trip_canonical_facts_with_supplied_children():
    policy = Policy(
        id=5,
        policy_number="zz-42",
        carrier_name="Acme Mutual",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
        insured_name="Pat Insured",
        premium_amount="1500.00",
        premium_currency="USD",
        customer_id=3,
    )
    vehicles = [
        Vehicle(id=21, year=2020, make="Honda", model="Civic", vin=VALID_VIN.lower()),
    ]
    drivers = [Driver(full_name="Pat Driver", license_number="D100", is_excluded=False)]
    coverages = [
        Coverage(
            coverage_code="AUTO_LIAB_CSL",
            family="auto_liability",
            type="Auto Liability",
            combined_single_limit=1_000_000,
            vehicle_id=21,
        )
    ]
    interests = [
        AdditionalInterest(name="Bank One", address="2 Finance Way", interest_type="Loss Payee")
    ]
    snapshot = snapshot_from_policy_projection(
        policy,
        7,
        SourceProvenance(source_kind="import", source_system="csv"),
        vehicles=vehicles,
        drivers=drivers,
        coverages=coverages,
        additional_interests=interests,
        product_extensions={"commercial_auto.fleet_rating": "A"},
    )
    assert snapshot.content.identity.policy_number == "ZZ42"
    assert snapshot.content.coverages[0].vehicle_vin == VALID_VIN
    projection = snapshot_to_policy_projection(snapshot)
    rebuilt = snapshot_from_draft(
        draft_from_normalized_payload(
            {
                "tenant_id": 7,
                "source": _source(source_kind="manual"),
                "policy": projection["policy"],
                "vehicles": projection["vehicles"],
                "drivers": projection["drivers"],
                "coverages": projection["coverages"],
                "additional_interests": projection["additional_interests"],
                "product_extensions": projection["product_extensions"],
            }
        )
    )
    assert is_canonical_noop(snapshot, rebuilt) is True


def test_projection_reads_loaded_child_attributes_without_an_explicit_query():
    policy = SimpleNamespace(
        policy_number="ABC-1001",
        carrier_name="Acme Mutual",
        vehicles=[SimpleNamespace(year=2020, make="Honda", vin=VALID_VIN)],
        drivers=[],
        coverages=[],
        additional_interests=[],
    )
    snapshot = snapshot_from_policy_projection(policy, 7, _source())
    assert snapshot.content.vehicles[0].make == "Honda"


def test_hash_is_lowercase_sha256_of_canonical_bytes():
    snapshot = _snapshot()
    digest = canonical_snapshot_hash(snapshot)
    assert digest == hashlib.sha256(canonical_snapshot_bytes(snapshot)).hexdigest()
    assert digest == digest.lower()
    assert len(digest) == 64
    assert canonical_snapshot_json(snapshot) == canonical_snapshot_bytes(snapshot).decode("utf-8")
    parsed = json.loads(canonical_snapshot_json(snapshot))
    assert list(parsed.keys()) == sorted(parsed.keys())


def test_invalid_json_and_nan_are_rejected():
    with pytest.raises(CanonicalPolicyError, match="invalid canonical JSON"):
        parse_canonical_json("{not json")
    with pytest.raises(CanonicalPolicyError, match="non-JSON-safe"):
        parse_canonical_json('{"amount": NaN}')
    with pytest.raises(CanonicalPolicyError, match="non-JSON-safe|not JSON-safe"):
        _snapshot(product_extensions={"commercial_auto.score": float("nan")})
    with pytest.raises(CanonicalPolicyError, match="canonical snapshot JSON"):
        snapshot_from_json("[1, 2]")


def test_snapshot_round_trip_dict_preserves_equality_authority():
    snapshot = _snapshot()
    restored = snapshot_from_dict(snapshot_to_dict(snapshot))
    assert is_canonical_noop(snapshot, restored) is True
    assert draft_to_dict(_draft())["version"] == DRAFT_VERSION
    assert snapshot_to_dict(snapshot)["version"] == SNAPSHOT_VERSION


def test_premium_only_projection_preserves_authoritative_display():
    policy = Policy(policy_number="ABC-1001", premium="$1,500.00")
    snapshot = snapshot_from_policy_projection(policy, 7, _source())
    assert snapshot.content.premium.display == "$1,500.00"
    assert snapshot.content.premium.amount == "1500"
    assert snapshot.content.premium.currency == "USD"
    projection = snapshot_to_policy_projection(snapshot)
    assert projection["policy"]["premium"] == "$1,500.00"
    assert projection["policy"]["premium_amount"] == "1500"
    assert projection["policy"]["premium_currency"] == "USD"


def test_legacy_coverage_limits_are_projected_without_reinterpretation():
    policy = Policy(policy_number="ABC-1001")
    snapshot = snapshot_from_policy_projection(
        policy,
        7,
        _source(),
        coverages=[
            Coverage(
                type="Auto Liability",
                limit_per_person=250_000,
                limit_per_accident=500_000,
                limit_property_damage=100_000,
            )
        ],
    )
    coverage = snapshot.content.coverages[0]
    assert coverage.per_person == 250_000
    assert coverage.per_accident == 500_000
    assert coverage.per_occurrence == 100_000
    assert coverage.combined_single_limit is None

    mixed = snapshot_from_policy_projection(
        policy,
        7,
        _source(),
        coverages=[
            Coverage(
                per_person=1,
                per_accident=2,
                per_occurrence=3,
                limit_per_person=250_000,
                limit_per_accident=500_000,
                limit_property_damage=100_000,
            )
        ],
    )
    assert mixed.content.coverages[0].per_person == 1
    assert mixed.content.coverages[0].per_accident == 2
    assert mixed.content.coverages[0].per_occurrence == 3


def test_projection_round_trip_preserves_premium_display_and_legacy_limits():
    policy = Policy(policy_number="ABC-1001", premium="$1,500.00")
    snapshot = snapshot_from_policy_projection(
        policy,
        7,
        _source(),
        coverages=[
            Coverage(
                type="Auto Liability",
                limit_per_person=250_000,
                limit_per_accident=500_000,
                limit_property_damage=100_000,
            )
        ],
        product_extensions={
            "commercial_auto.fleet_rating": {"tier": "A", "notes": ["one"]}
        },
    )
    projection = snapshot_to_policy_projection(snapshot)
    rebuilt = snapshot_from_draft(
        draft_from_normalized_payload(
            {
                "tenant_id": 7,
                "source": _source(source_kind="manual"),
                "policy": projection["policy"],
                "vehicles": projection["vehicles"],
                "drivers": projection["drivers"],
                "coverages": projection["coverages"],
                "additional_interests": projection["additional_interests"],
                "product_extensions": projection["product_extensions"],
            }
        )
    )
    assert rebuilt.content.premium.display == "$1,500.00"
    assert rebuilt.content.coverages[0].per_person == 250_000
    assert rebuilt.content.coverages[0].per_accident == 500_000
    assert rebuilt.content.coverages[0].per_occurrence == 100_000
    assert rebuilt.content.product_extensions["commercial_auto.fleet_rating"]["notes"] == (
        "one",
    )
    assert is_canonical_noop(snapshot, rebuilt) is True
