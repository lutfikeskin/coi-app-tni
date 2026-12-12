"""Offline end-to-end regressions for vehicle assignments and lienholder output."""

import json
from types import SimpleNamespace

import pytest

from core.application.coi_coverage_overrides import CoiCoverageFormInput
from core.application.coi_physical_damage import resolve_lienholder_input
from core.application.coi_workflow import COIWorkflowService
from core.application.errors import ApplicationValidationError
from policyextract import Extractor
from policyextract.testing import ReplayProvider, build_text_pdf, replay_fixture


def _fixture(name):
    f = replay_fixture(name)
    request = next(iter(f.responses()))
    return f, request, json.loads(f.responses()[request][0])


@pytest.mark.parametrize("name", ["commercial_auto_dec", "personal_auto_dec"])
@pytest.mark.parametrize("count", [1, 2])
def test_unassigned_damage_requires_operator(name, count):
    fixture, request, reply = _fixture(name)
    reply["coverages"][-1]["vehicle_vin"] = None
    if count == 2:
        reply["vehicles"].append({**reply["vehicles"][0], "vin": "2" * 17})
    provider = ReplayProvider({request: [json.dumps(reply)]})
    result = Extractor(provider).extract(
        build_text_pdf(["Policy summary"]),
        product=fixture.product,
        document_type=fixture.document_type,
    )
    assert not provider.unexpected and not provider.unused_responses()
    assert result.disposition.value == "REVIEW"
    assert [f.code for f in result.findings] == ["VEHICLE_ASSIGNMENT_REQUIRED"]
    assert not result.payload["coverages"][-1].get("vehicle_vin")


@pytest.mark.parametrize("product", ["commercial_auto", "personal_auto"])
@pytest.mark.parametrize("copies", [False, True])
@pytest.mark.parametrize("count", [1, 2])
def test_memo_general_amounts_after_vehicle_list_stay_unassigned(product, copies, count):
    _, request, reply = _fixture("commercial_auto_coi")
    reply["classification"]["document_type"] = "memorandum"
    reply["classification"]["policy_type"] = product
    vins = ["1" * 17, "2" * 17][:count]
    reply["vehicles"] = [
        {"vin": vin, "make": "Test", "model": "Demo", "year": 2024} for vin in vins
    ]
    if copies:
        for vin in vins:
            for code, amount in [("COMP", 1000), ("COLL", 2500)]:
                reply["coverages"].append(
                    {
                        "coverage_code": code,
                        "family": "physical_damage",
                        "limit_structure": "deductible_only",
                        "limits": {},
                        "deductible": amount,
                        "vehicle_vin": vin,
                    }
                )
    provider = ReplayProvider({request: [json.dumps(reply)]})
    pdf = build_text_pdf(
        [
            "MEMORANDUM",
            "Active vehicles",
            *vins,
            "Comprehensive Deductible $1000 Collision Deductible $2500",
        ]
    )
    result = Extractor(provider).extract(pdf, product=product, document_type="memorandum")
    assert not provider.unexpected and not provider.unused_responses()
    assert result.disposition.value == "REVIEW"
    assert [f.code for f in result.findings] == ["VEHICLE_ASSIGNMENT_REQUIRED"] * 2
    rows = [
        (c["coverage_code"], c["deductible"], c.get("vehicle_vin"))
        for c in result.payload["coverages"]
        if c["coverage_code"] in {"COMP", "COLL"}
    ]
    assert sorted(rows) == [("COLL", 2500, None), ("COMP", 1000, None)]


@pytest.mark.parametrize("direct_row", [False, True])
def test_memo_checks_provider_vehicle_link_against_document(direct_row):
    fixture, request, reply = _fixture("commercial_auto_coi")
    reply["classification"]["document_type"] = "memorandum"
    vin = "1" * 17
    reply["vehicles"] = [{"vin": vin, "make": "Test", "model": "Demo", "year": 2024}]
    reply["coverages"].append(
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limit_structure": "deductible_only",
            "limits": {},
            "deductible": 500,
            "vehicle_vin": vin,
        }
    )
    provider = ReplayProvider({request: [json.dumps(reply)]})
    line = f"{vin} Comprehensive Deductible $500" if direct_row else "Memo summary"
    result = Extractor(provider).extract(
        build_text_pdf(["MEMORANDUM", line]), product=fixture.product, document_type="memorandum"
    )
    rows = [c for c in result.payload["coverages"] if c["coverage_code"] == "COMP"]
    assert len(rows) == 1 and rows[0]["deductible"] == 500
    assert rows[0]["vehicle_vin"] == (vin if direct_row else None)
    assert result.disposition.value == ("PASS" if direct_row else "REVIEW")


def test_legacy_document_label_cannot_bypass_vehicle_review():
    from core.application.policy_normalization import validate_extraction_candidate

    with pytest.raises(ApplicationValidationError) as exc:
        validate_extraction_candidate(
            {
                "policy": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
                "coverages": [{"coverage_code": "COMP", "deductible": 500}],
            }
        )
    assert exc.value.field_errors[0].code == "VEHICLE_ASSIGNMENT_REQUIRED"


def test_policy_summary_does_not_choose_one_vehicle_or_use_waiver_as_collision():
    from policyextract.ontology.registry import summarize_physical_damage

    rows = [
        {"coverage_code": code, "family": "physical_damage", "deductible": amount}
        for code, amount in (("COMP", 500), ("COMP", 1000), ("COLL_WAIVER", 250))
    ]
    assert summarize_physical_damage(rows) == {"comp": "Exists"}


def _schedule():
    vehicles = [
        SimpleNamespace(id=i, year=2024, make="Test", model="Demo", vin=str(i) * 17) for i in (1, 2)
    ]
    rows = [
        SimpleNamespace(
            coverage_code=code,
            vehicle_id=v.id,
            vehicle=v,
            deductible=amount,
            family="physical_damage",
            type=code,
            limit_structure="deductible_only",
        )
        for v, amount in zip(vehicles, (1000, 2500), strict=True)
        for code in ("COMP", "COLL")
    ]
    return SimpleNamespace(
        id=1,
        policy_type="commercial_auto",
        vehicles=vehicles,
        coverages=rows,
        drivers=[],
        additional_interests=[],
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_lienholder_deductibles_use_selected_vehicle_even_on_stale_post(reverse):
    policy = _schedule()
    if reverse:
        policy.coverages.reverse()
    selected = policy.vehicles[1:]
    stale = CoiCoverageFormInput(comp_deductible="$1,000", coll_deductible="$1,000")
    resolved = resolve_lienholder_input(policy, selected, stale)
    assert resolved.comp_deductible == resolved.coll_deductible == "$2,500"
    description = COIWorkflowService().default_description(
        policy, "Lienholder", selected, "Example"
    )
    assert "$1,000" not in description
    assert description.count("$2,500") == 2


def test_lienholder_requires_matching_deductibles_and_assigned_rows():
    policy = _schedule()
    with pytest.raises(ApplicationValidationError, match="different coverage"):
        resolve_lienholder_input(policy, policy.vehicles, CoiCoverageFormInput())
    for row in policy.coverages:
        row.deductible = 0
    assert (
        resolve_lienholder_input(policy, policy.vehicles, CoiCoverageFormInput()).comp_deductible
        == "$0"
    )
    policy.coverages[0].vehicle_id = None
    with pytest.raises(ApplicationValidationError, match="Assign each"):
        resolve_lienholder_input(policy, policy.vehicles, CoiCoverageFormInput())
