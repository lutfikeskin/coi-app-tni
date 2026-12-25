"""Scoring against a golden a person read from the PDF (schema version 2).

All vehicles, names and amounts are made up.
"""

import copy
import json

import pytest

from core.application.evaluation_corpus import compare_corpus_payloads
from core.extraction_compare import CARRIER_COMPARE_CONFIGS, carrier_compare_config
from policyextract.ontology.registry import COVERAGE_REGISTRY
from policyextract.pipeline.canonical import VEHICLE_REQUIRED_CODES

VIN_A, VIN_B, VIN_C = "1" * 17, "2" * 17, "3" * 17
POLICY = {
    "policy_number": "DEMO-1",
    "effective_date": "2026-01-01",
    "expiration_date": "2027-01-01",
    "carrier_name": "Example Mutual",
    "insured_name": "Northline Transport LLC",
    "underwriter_name": "Example Underwriters",
}
ALL_SECTIONS = {"policy": "listed", "vehicles": "listed", "coverages": "listed"}


def _row(code, vin=None, deductible=None, **limits):
    return {
        "coverage_code": code,
        "vehicle_vin": vin,
        "limits": limits,
        "deductible": deductible,
    }


def _golden(coverages=(), vehicles=(VIN_A, VIN_B), sections=ALL_SECTIONS, **policy):
    return {
        "_meta": {"schema_version": 2, "sections": dict(sections)},
        "policy": {**POLICY, **policy},
        "vehicles": [{"vin": vin} for vin in vehicles],
        "coverages": list(coverages),
    }


def _extracted(golden):
    """What a perfect pipeline returns for this golden."""
    payload = copy.deepcopy(golden)
    del payload["_meta"]
    for row in payload["coverages"]:
        meta = COVERAGE_REGISTRY[row["coverage_code"]]
        row.update(family=meta["family"], limit_structure=meta["limit_structure"])
    return payload


def _compare(extracted, golden, carrier="default"):
    return compare_corpus_payloads(extracted, golden, carrier=carrier)


def _critical_fields(comparison):
    return [check.field for check in comparison.checks if check.status == "critical"]


@pytest.mark.parametrize("carrier", sorted(CARRIER_COMPARE_CONFIGS))
def test_a_perfect_extraction_has_no_errors_for_any_coverage(carrier):
    rows = []
    for code, meta in COVERAGE_REGISTRY.items():
        limits = {
            name: 100_000 * (index + 1) for index, name in enumerate(meta.get("allowed_limits", []))
        }
        vin = VIN_B if code in VEHICLE_REQUIRED_CODES else None
        rows.append(_row(code, vin, 500 if vin else None, **limits))
    golden = _golden(rows)

    comparison = _compare(_extracted(golden), golden, carrier)

    assert comparison.mode == "structured"
    assert [check.field for check in comparison.checks if not check.matched] == []


@pytest.mark.parametrize("code", sorted(VEHICLE_REQUIRED_CODES))
def test_a_coverage_on_the_wrong_vehicle_is_one_critical_error(code):
    golden = _golden([_row(code, VIN_B)])
    extracted = _extracted(golden)
    extracted["coverages"][0]["vehicle_vin"] = VIN_A

    assert _critical_fields(_compare(extracted, golden)) == [f"coverages.{code}.vehicle"]


def test_a_vehicle_the_document_does_not_name_must_not_be_assigned():
    golden = _golden([_row("COMP", None, 1000)])
    extracted = _extracted(golden)
    assert _critical_fields(_compare(extracted, golden)) == []

    extracted["coverages"][0]["vehicle_vin"] = VIN_A

    assert _critical_fields(_compare(extracted, golden)) == ["coverages.COMP.vehicle"]


def test_the_only_vehicle_is_assigned_on_both_sides():
    golden = _golden([_row("COMP", None, 1000)], vehicles=[VIN_A])
    extracted = _extracted(golden)
    extracted["coverages"][0]["vehicle_vin"] = VIN_A

    assert _critical_fields(_compare(extracted, golden)) == []


def test_rows_pair_by_vehicle_whatever_their_order():
    golden = _golden([_row("COLL", VIN_A, 500), _row("COLL", VIN_B, 1000)])
    extracted = _extracted(golden)
    extracted["coverages"].reverse()
    assert _critical_fields(_compare(extracted, golden)) == []

    extracted["coverages"][0]["deductible"], extracted["coverages"][1]["deductible"] = 500, 1000

    assert _critical_fields(_compare(extracted, golden)) == ["coverages.COLL.deductible"] * 2


def test_two_unassigned_rows_pair_by_amount():
    golden = _golden([_row("COMP", None, 1000), _row("COMP", None, 500)])
    extracted = _extracted(golden)
    extracted["coverages"].reverse()

    assert _critical_fields(_compare(extracted, golden)) == []


def test_a_missing_and_a_made_up_vehicle_are_critical_and_never_named():
    golden = _golden()
    extracted = _extracted(golden)
    extracted["vehicles"].pop()
    assert _critical_fields(_compare(extracted, golden)) == ["vehicles.vin"]

    extracted["vehicles"].append({"vin": VIN_C})
    comparison = _compare(extracted, golden)

    assert _critical_fields(comparison) == ["vehicles.vin"] * 2
    report = json.dumps(comparison.safe_dict()) + " ".join(comparison.critical_errors)
    assert not any(vin in report for vin in (VIN_A, VIN_B, VIN_C))


def test_a_different_year_make_or_model_is_a_warning_on_its_own_vehicle():
    golden = _golden()
    golden["vehicles"][1].update(year=2023, make="Demo", model="Truck")
    extracted = _extracted(golden)
    extracted["vehicles"][1].update(year="2023", make="DEMO")
    extracted["vehicles"].reverse()
    assert [check for check in _compare(extracted, golden).checks if not check.matched] == []

    extracted["vehicles"][0].update(year=2019)
    comparison = _compare(extracted, golden)

    assert _critical_fields(comparison) == []
    assert comparison.warnings == ["WARN vehicle year differs"]


def test_vehicles_without_a_vin_are_counted():
    golden = _golden(vehicles=[VIN_A, None])
    extracted = _extracted(golden)
    assert _critical_fields(_compare(extracted, golden)) == []

    extracted["vehicles"].pop()

    assert _critical_fields(_compare(extracted, golden)) == ["vehicles.without_vin"]


def test_a_made_up_coverage_limit_or_deductible_is_critical():
    golden = _golden([_row("UM_BI", per_person=20_000), _row("COMP", VIN_A)])
    extracted = _extracted(golden)
    extracted["coverages"][0]["limits"]["per_accident"] = 40_000
    extracted["coverages"][1]["deductible"] = 500
    extracted["coverages"].append(_row("COLL", VIN_A, 500))

    comparison = _compare(extracted, golden)

    assert set(_critical_fields(comparison)) == {
        "coverages.UM_BI.limits.per_accident",
        "coverages.COMP.deductible",
        "coverages.COLL.presence",
    }
    assert [c.field for c in comparison.checks if c.unexpected] == ["coverages.COLL.presence"]


def test_none_on_document_is_scored_and_an_unchecked_section_is_not():
    extracted = _extracted(_golden([_row("AUTO_LIAB_CSL", combined_single_limit=1_000_000)]))

    none_on_document = _golden(vehicles=(), sections={**ALL_SECTIONS, "coverages": "none"})
    errors = _critical_fields(_compare(extracted, none_on_document))
    assert errors.count("vehicles.vin") == 2
    assert {"coverages.AUTO_LIAB_CSL.presence", "policy.liability_limit"} <= set(errors)

    not_checked = _golden(vehicles=(), sections={"policy": "listed"})
    comparison = _compare(extracted, not_checked)
    assert _critical_fields(comparison) == []
    assert {check.category for check in comparison.checks} == {"policy"}


def test_a_blank_policy_field_means_the_document_does_not_show_it():
    golden = _golden(underwriter_name="")
    extracted = _extracted(golden)
    extracted["policy"]["underwriter_name"] = "Made Up Insurance"

    assert _critical_fields(_compare(extracted, golden)) == ["policy.underwriter_name"]


def test_earlier_goldens_keep_their_scoring():
    golden = _golden([_row("COLL", VIN_B)])
    golden["_meta"] = {"compare_mode": "structured"}
    extracted = _extracted(golden)
    extracted["coverages"][0]["vehicle_vin"] = VIN_A
    extracted["vehicles"].pop()

    comparison = _compare(extracted, golden)

    assert comparison.critical_errors == []
    assert comparison.warnings == []


def test_carrier_rules_are_found_whatever_the_case():
    assert carrier_compare_config(" GEICO ") == CARRIER_COMPARE_CONFIGS["geico"]
    assert carrier_compare_config(None) == CARRIER_COMPARE_CONFIGS["default"]
    assert carrier_compare_config("unlisted") == CARRIER_COMPARE_CONFIGS["default"]
