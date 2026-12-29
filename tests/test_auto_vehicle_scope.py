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

_VIN_1 = "1HGCM8267JA004352"
_VIN_2 = "2T1BURHEXJA004352"
_VIN_3 = "3FA6P0H79JA004352"


def _fixture(name):
    f = replay_fixture(name)
    request = next(iter(f.responses()))
    return f, request, json.loads(f.responses()[request][0])


@pytest.mark.parametrize("name", ["commercial_auto_dec", "personal_auto_dec"])
@pytest.mark.parametrize("count", [1, 2])
def test_unassigned_damage_goes_to_the_only_vehicle_or_the_operator(name, count):
    fixture, request, reply = _fixture(name)
    reply["coverages"][-1]["vehicle_vin"] = None
    if count == 2:
        reply["vehicles"].append({**reply["vehicles"][0], "vin": _VIN_2})
    provider = ReplayProvider({request: [json.dumps(reply)]})
    result = Extractor(provider).extract(
        build_text_pdf(list(fixture.pdf_lines)),
        product=fixture.product,
        document_type=fixture.document_type,
    )
    assert not provider.unexpected and not provider.unused_responses()
    vin = result.payload["coverages"][-1].get("vehicle_vin")
    if count == 1:
        assert result.disposition.value == "PASS"
        assert vin == reply["vehicles"][0]["vin"]
    else:
        assert result.disposition.value == "REVIEW"
        assert [f.code for f in result.findings] == ["VEHICLE_ASSIGNMENT_REQUIRED"]
        assert not vin


@pytest.mark.parametrize("product", ["commercial_auto", "personal_auto"])
@pytest.mark.parametrize("copies", [False, True])
@pytest.mark.parametrize("count", [1, 2])
def test_memo_general_amounts_need_an_operator_only_for_several_vehicles(product, copies, count):
    _, request, reply = _fixture("commercial_auto_coi")
    reply["classification"]["document_type"] = "memorandum"
    reply["classification"]["policy_type"] = product
    vins = [_VIN_1, _VIN_2][:count]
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
            "MEMORANDUM OF INSURANCE",
            "Policy Number CA-0000001",
            "Insured Example Trucking LLC",
            "Active vehicles",
            *vins,
            "Comprehensive Deductible $1000 Collision Deductible $2500",
        ]
    )
    result = Extractor(provider).extract(pdf, product=product, document_type="memorandum")
    assert not provider.unexpected and not provider.unused_responses()
    if count == 1:
        assert result.disposition.value == "PASS"
    else:
        assert result.disposition.value == "REVIEW"
        assert [f.code for f in result.findings] == ["VEHICLE_ASSIGNMENT_REQUIRED"] * 2
    vin = vins[0] if count == 1 else None
    rows = [
        (c["coverage_code"], c["deductible"], c.get("vehicle_vin"))
        for c in result.payload["coverages"]
        if c["coverage_code"] in {"COMP", "COLL"}
    ]
    assert sorted(rows) == [("COLL", 2500, vin), ("COMP", 1000, vin)]


def _memo_rows(*lines, vehicles=2):
    _, request, reply = _fixture("commercial_auto_coi")
    reply["classification"]["document_type"] = "memorandum"
    vins = (_VIN_1, _VIN_2, _VIN_3)[:vehicles]
    reply["vehicles"] = [
        {"vin": vin, "make": "Test", "model": "Demo", "year": 2024} for vin in vins
    ]
    provider = ReplayProvider({request: [json.dumps(reply)]})
    result = Extractor(provider).extract(
        build_text_pdf(
            [
                "MEMORANDUM OF INSURANCE",
                "Policy Number CA-0000001",
                "Insured Example Trucking LLC",
                *lines,
            ]
        ),
        product="commercial_auto",
        document_type="memorandum",
    )
    rows = {
        (c["coverage_code"], c["deductible"], (c.get("vehicle_vin") or "")[:1])
        for c in result.payload["coverages"]
        if c["coverage_code"] in {"COMP", "COLL"}
    }
    return result, rows


def test_memo_takes_the_vehicle_printed_on_the_deductible_row():
    """Other amounts may stand between the VIN and the label."""
    result, rows = _memo_rows(
        f"{_VIN_1} $85,000 Comprehensive Deductible $500 Collision Deductible $1000",
        f"{_VIN_2} Comprehensive Deductible $2500 Collision Deductible $5000",
    )
    assert rows == {
        ("COMP", 500, "1"),
        ("COLL", 1000, "1"),
        ("COMP", 2500, "2"),
        ("COLL", 5000, "2"),
    }
    assert "VEHICLE_ASSIGNMENT_REQUIRED" not in [f.code for f in result.findings]


@pytest.mark.parametrize(
    "lines",
    [
        # The amount is on a line of its own, below the list.
        (f"1 {_VIN_1}", f"2 {_VIN_2}", "Comprehensive Deductible $500"),
        # The row also prints a vehicle the extraction did not list.
        (f"{_VIN_1} {_VIN_3} Comprehensive Deductible $500",),
    ],
)
def test_memo_does_not_choose_between_vehicles(lines):
    result, rows = _memo_rows(*lines)
    assert rows == {("COMP", 500, "")}
    assert result.disposition.value == "REVIEW"


@pytest.mark.parametrize("vehicles", [1, 2])
def test_memo_collision_on_the_next_line_needs_an_operator_for_several_vehicles(vehicles):
    _, rows = _memo_rows(
        f"{_VIN_1} Comprehensive Deductible $500",
        "Collision Deductible $1000 applies to all vehicles",
        vehicles=vehicles,
    )
    assert rows == {("COMP", 500, "1"), ("COLL", 1000, "1" if vehicles == 1 else "")}


def test_conflicting_deductibles_for_the_only_vehicle_are_reviewed():
    fixture, request, reply = _fixture("commercial_auto_dec")
    row = {**reply["coverages"][-1], "vehicle_vin": None}
    reply["coverages"][-1] = {**row, "deductible": 500}
    reply["coverages"].append({**row, "deductible": 1000})
    provider = ReplayProvider({request: [json.dumps(reply)]})
    result = Extractor(provider).extract(
        build_text_pdf(["Policy summary"]),
        product=fixture.product,
        document_type=fixture.document_type,
    )
    assert result.disposition.value == "REVIEW"
    assert "DUPLICATE_COVERAGE_IDENTITY" in [f.code for f in result.findings]


@pytest.mark.parametrize("direct_row", [False, True])
def test_memo_checks_provider_vehicle_link_against_document(direct_row):
    fixture, request, reply = _fixture("commercial_auto_coi")
    reply["classification"]["document_type"] = "memorandum"
    vin = _VIN_1
    reply["vehicles"] = [
        {"vin": v, "make": "Test", "model": "Demo", "year": 2024} for v in (vin, _VIN_2)
    ]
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
    responses = {request: [json.dumps(reply)]}
    if direct_row:
        responses["targeted_verification"] = [
            json.dumps(
                [
                    {
                        "target_id": "target-0",
                        "resolution": "UNCHANGED",
                        "document_value": None,
                        "page_number": 1,
                        "coverage_rows": None,
                    }
                ]
            )
        ]
    provider = ReplayProvider(responses)
    line = f"{vin} Comprehensive Deductible $500" if direct_row else "Memo summary"
    result = Extractor(provider).extract(
        build_text_pdf(
            [
                "MEMORANDUM OF INSURANCE",
                "Policy Number CA-0000001",
                "Insured Example Trucking LLC",
                line,
            ]
        ),
        product=fixture.product,
        document_type="memorandum",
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


def test_the_only_vehicle_never_needs_a_choice_even_with_a_pre_1981_vin():
    """An old short VIN cannot be picked in the form, so asking for it would block the save."""
    fixture, request, reply = _fixture("personal_auto_dec")
    reply["vehicles"] = [{**reply["vehicles"][0], "vin": "ABC12345", "year": 1965}]
    for row in reply["coverages"]:
        row["vehicle_vin"] = None
    provider = ReplayProvider({request: [json.dumps(reply)]})
    result = Extractor(provider).extract(
        build_text_pdf(list(fixture.pdf_lines)),
        product=fixture.product,
        document_type=fixture.document_type,
    )
    assert {f.code for f in result.findings} == {"INVALID_VIN"}


@pytest.mark.parametrize("blank", [None, "", " ", "N/A", "-"])
def test_placeholder_vehicles_count_as_unassigned(blank):
    from policyextract.pipeline.canonical import assign_sole_vehicle

    rows = [{"coverage_code": "COMP", "vehicle_vin": blank}]
    assign_sole_vehicle(rows, [{"vin": "1" * 17}])
    assert rows[0]["vehicle_vin"] == "1" * 17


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


@pytest.mark.parametrize("blanket", [False, True])
def test_lienholder_uses_the_only_vehicle_for_unassigned_rows(blanket):
    policy = _schedule()
    policy.vehicles, policy.coverages = policy.vehicles[:1], policy.coverages[:2]
    for row in policy.coverages:
        row.vehicle_id = None
    if blanket:
        policy.coverages.append(SimpleNamespace(coverage_code="APD", vehicle_id=None))
    resolved = resolve_lienholder_input(policy, policy.vehicles, CoiCoverageFormInput())
    assert (resolved.comp_deductible, resolved.coll_deductible) == ("$1,000", "$1,000")
