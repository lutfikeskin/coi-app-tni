"""Policy-backed ACORD 25 invariants, including the real fillable PDF before baking."""

import io
import json
import re
from datetime import timedelta

import fitz
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from core import business_time
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.coi_composition import CoiCompositionService
from core.application.coi_coverage_overrides import CoiCoverageFormInput
from core.application.coi_query import CoiQueryService
from core.application.coi_slots import (
    SLOT_ORDER,
    allocate_insurer_letters,
    evaluate_policy_coi_eligibility,
)
from core.application.coi_sources import _slot_labels, source_options
from core.application.errors import ApplicationValidationError, ConflictError
from core.database import Account, AdditionalInterest, Coverage, Policy, Vehicle, init_db
from core.platform.unit_of_work import UnitOfWork
from modules.coi.generator import COIGenerator
from tests.coi_slot_fixtures import seed_lines
from tests.test_web_coi import _patch_holders, _session, _settings, _write_holders
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter


@pytest.fixture()
def portfolio(tmp_path, monkeypatch):
    path = tmp_path / "slots.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(path))
    with UnitOfWork(engine) as uow:
        yield uow
    engine.dispose()


def _prepare(session, policy, **kwargs):
    svc = CoiCompositionService(session, InMemoryArtifactStore())
    prep = svc.prepare_single(policy_id=policy.id, holder_name="Acme Logistics", **kwargs)
    assert not prep.validation.errors
    return prep


def _fields(monkeypatch, prep):
    # Keep real form widgets available for pypdf inspection. The production
    # download is baked, and is separately read as text in the browser test.
    monkeypatch.setattr(fitz.Document, "bake", lambda self: None)
    pdf = COIGenerator().generate_coi(prep.payload, prep.holder)
    widgets = [a.get_object() for a in PdfReader(io.BytesIO(pdf)).pages[0]["/Annots"]]
    return {w["/T"].removesuffix("_A[0]"): w.get("/V", "") for w in widgets if "/T" in w}


@pytest.mark.parametrize("count", [2, 3, 4, 6])
def test_canonical_order_is_independent_of_selection_order(count):
    slots = ("gl", "auto", "umbrella", "wc", "cargo", "ntl")[:count]
    lines = {slot: {"carrier_name": slot} for slot in reversed(slots)}
    assert allocate_insurer_letters(lines) == dict(zip(slots, "ABCDEF"[:count], strict=True))


def test_normalize_insurer_pair_without_guessing_missing_naic():
    assert allocate_insurer_letters(
        {
            "gl": {"carrier_name": "Example Mutual", "naic_number": "12345"},
            "auto": {"carrier_name": "  EXAMPLE   mutual ", "naic_number": " 12345 "},
            "cargo": {"carrier_name": "Example Mutual", "naic_number": ""},
        }
    ) == {"gl": "A", "auto": "A", "cargo": "B"}
    with pytest.raises(
        ApplicationValidationError, match="ACORD 25 supports at most 6 insurers per certificate"
    ):
        allocate_insurer_letters({slot: {"carrier_name": slot} for slot in SLOT_ORDER})


GL_FIELDS = (
    "GeneralLiability_EachOccurrence_LimitAmount",
    "GeneralLiability_FireDamageRentedPremises_EachOccurrenceLimitAmount",
    "GeneralLiability_MedicalExpense_EachPersonLimitAmount",
    "GeneralLiability_PersonalAndAdvertisingInjury_LimitAmount",
    "GeneralLiability_GeneralAggregate_LimitAmount",
    "GeneralLiability_ProductsAndCompletedOperations_AggregateLimitAmount",
)


@pytest.mark.parametrize("slots", [("ntl",), ("auto",), ("gl", "ntl"), ("auto", "ntl")])
def test_flattened_auto_row_matches_occupying_policy(portfolio, slots):
    session = portfolio.session
    policies = seed_lines(session, slots=slots)
    prep = _prepare(session, policies[slots[0]])
    pdf = COIGenerator().generate_coi(prep.payload, prep.holder)
    with fitz.open("pdf", pdf) as doc:
        page = doc[0]
        assert not list(page.widgets())
        heading = page.get_text(clip=fitz.Rect(37, 384, 173, 396)).strip()
        auto = "auto" in policies
        assert heading == ("AUTOMOBILE LIABILITY" if auto else "NON-TRUCKING LIABILITY")
        policy = policies["auto" if auto else "ntl"]
        row = page.get_text(clip=fitz.Rect(18, 384, 594, 444))
        assert policy.policy_number in row
        for date in (policy.effective_date, policy.expiration_date):
            assert date.strftime("%m/%d/%Y") in row
        assert ("1,250,000" if auto else "800,000") in row
        # Sample only the interior of the Auto "Other" checkbox, excluding its border.
        checkbox = page.get_pixmap(clip=fitz.Rect(39, 434, 47, 442), colorspace=fitz.csGRAY)
        assert (min(checkbox.samples) < 128) == (not auto)
        if not auto:
            assert "Non-Trucking Liability" in row


@pytest.mark.parametrize("anchor", ["auto", "gl", "cargo"])
def test_symmetric_defaults_and_actual_pdf(portfolio, monkeypatch, anchor):
    session = portfolio.session
    policies = seed_lines(session, slots=("auto", "gl", "cargo", "umbrella", "wc", "ntl"))
    policy = policies[anchor]
    page = CoiQueryService(session).build_page(policy_id=policy.id)
    assert {s.name: s.letter for s in page.compose.slots} == {
        "gl": "A",
        "auto": "B",
        "umbrella": "C",
        "wc": "D",
        "cargo": "E",
        "ntl": "F",
    }
    prep = _prepare(session, policy)
    assert prep.request_json["slot_versions"] == {k: [p.id, p.version] for k, p in policies.items()}
    fields = _fields(monkeypatch, prep)
    for letter, slot in zip(
        "ABCDEF", ("gl", "auto", "umbrella", "wc", "cargo", "ntl"), strict=True
    ):
        p = policies[slot]
        suffix = "" if letter == "A" else f"_{letter}[0]"
        assert fields["Insurer_FullName" + suffix] == p.carrier_name
        assert fields["Insurer_NAICCode" + suffix] == p.naic_number
        eff, exp = (d.strftime("%m/%d/%Y") for d in (p.effective_date, p.expiration_date))
        if slot == "ntl":
            remarks = fields["CertificateOfLiabilityInsurance_ACORDForm_RemarkText"]
            for value in (
                "Insurer F",
                p.policy_number,
                eff,
                exp,
                "$800,000 CSL",
                "ADDL INSD Y",
                "SUBR WVD N",
            ):
                assert value in remarks
            continue
        row, section = {
            "gl": ("GeneralLiability", "GeneralLiability"),
            "auto": ("Vehicle", "AutomobileLiability"),
            "umbrella": ("ExcessUmbrella", "ExcessLiability"),
            "wc": (
                "WorkersCompensationEmployersLiability",
                "WorkersCompensationAndEmployersLiability",
            ),
            "cargo": ("OtherPolicy", "OtherPolicy"),
        }[slot]
        prefix = "OtherPolicy" if slot == "cargo" else f"Policy_{section}"
        date_prefix = prefix + ("_Policy" if slot == "cargo" else "_")
        assert fields[f"{row}_InsurerLetterCode"] == letter
        assert fields[f"{prefix}_PolicyNumberIdentifier"] == p.policy_number
        assert fields[date_prefix + "EffectiveDate"] == eff
        assert fields[date_prefix + "ExpirationDate"] == exp
        if slot != "wc":
            assert fields[f"CertificateOfInsurance_{section}_AdditionalInsuredCode"] == "Y"
        subr = "Policy_WorkersCompensation" if slot == "wc" else prefix
        assert fields[f"{subr}_SubrogationWaivedCode"] == ("Y" if slot == "gl" else "N")
    assert [fields[key] for key in GL_FIELDS] == [
        "$500,000",
        "$75,000",
        "$3,500",
        "$450,000",
        "$1,000,000",
        "$950,000",
    ]
    assert fields["GeneralLiability_CoverageIndicator"] == "/1"
    assert fields["GeneralLiability_ClaimsMadeIndicator"] == "/1"
    assert fields["GeneralLiability_OccurrenceIndicator"] == "/Off"
    for scope in ("Policy", "Project", "Location"):
        assert fields[f"GeneralLiability_GeneralAggregate_LimitAppliesPer{scope}Indicator"] == (
            "/1" if scope == "Project" else "/Off"
        )
    assert fields["Vehicle_CombinedSingleLimit_EachAccidentAmount"] == "$1,250,000"
    assert fields["Policy_PolicyType_UmbrellaIndicator"] == "/1"
    assert fields["ExcessUmbrella_Umbrella_EachOccurrenceAmount"] == "$3,000,000"
    assert fields["ExcessUmbrella_Umbrella_AggregateAmount"] == "$4,000,000"
    for limit, value in (
        ("EachAccident", "$250,000"),
        ("DiseaseEachEmployee", "$350,000"),
        ("DiseasePolicy", "$550,000"),
    ):
        assert (
            fields[f"WorkersCompensationEmployersLiability_EmployersLiability_{limit}LimitAmount"]
            == value
        )
    assert fields["OtherPolicy_CoverageLimitAmount"] == "$150,000 Cargo\n$1,500 Ded"


def test_package_vehicle_med_pay_does_not_conflict_with_gl(portfolio, monkeypatch):
    session = portfolio.session
    policy = seed_lines(session, slots=("auto",))["auto"]
    vehicle = Vehicle(vin="1" * 17)
    policy.vehicles.append(vehicle)
    policy.coverages.extend(
        [
            Coverage(coverage_code="GL_OCCURRENCE", per_occurrence=1_000_000),
            Coverage(coverage_code="GL_AGGREGATE", aggregate=2_000_000),
            Coverage(coverage_code="MED_PAY", per_person=5_000),
            Coverage(coverage_code="MED_PAY", per_person=10_000, vehicle=vehicle),
        ]
    )
    session.flush()

    choices = source_options(CoiQueryService(session).portfolio, policy)
    assert choices.defaults(policy)["gl"].policy is policy
    assert not choices.exclusions
    fields = _fields(monkeypatch, _prepare(session, policy))
    assert [fields[key] for key in GL_FIELDS] == ["$1,000,000", "", "", "", "$2,000,000", ""]

    # Mixed policies normally leave medical expense blank. When GL has an explicit
    # amount, the slot check must still ignore vehicle-specific Auto payments.
    data = {**choices.options["gl"][0].data, "gl_med_exp_limit": "$5,000"}
    assert dict(_slot_labels(policy, data))["gl"] == "$1,000,000 / $2,000,000"


@pytest.mark.parametrize(
    ("slot", "code", "limits"),
    [
        ("umbrella", "UMBRELLA", {"per_occurrence": 1_000_000, "aggregate": 2_000_000}),
        ("umbrella", "EXCESS_AGGREGATE", {"aggregate": 5_000_000}),
        ("wc", "EL_EACH_ACCIDENT", {"per_accident": 500_000}),
        ("wc", "WC_DISEASE_EACH_EMPLOYEE", {"per_person": 500_000}),
        ("wc", "WC_DISEASE_POLICY", {"aggregate": 500_000}),
        ("auto", "AUTO_LIAB_CSL", {"combined_single_limit": 2_000_000}),
        ("gl", "MED_PAY", {"per_person": 10_000}),
        ("gl", "GL_OCCURRENCE", {"per_occurrence": 500_000}),
        ("gl", "GL_AGGREGATE", {"aggregate": 3_000_000}),
        ("ntl", "NTL", {"combined_single_limit": 500_000}),
        ("cargo", "CARGO_LEGAL_LIAB", {"per_occurrence": 250_000}),
        ("cargo", "CARGO_LEGAL_LIAB", {"per_occurrence": 150_000, "deductible": 3_000}),
    ],
)
def test_conflicting_recorded_limits_exclude_entire_source(portfolio, slot, code, limits):
    session = portfolio.session
    anchor = "gl" if slot == "auto" else "auto"
    primary, disputed = seed_lines(session, slots=(anchor, slot)).values()
    if slot == "umbrella":
        disputed.coverages[0].aggregate = 2_000_000
    if slot == "gl":
        next(c for c in disputed.coverages if c.coverage_code == "MED_PAY").per_person = 5_000
    disputed.coverages.append(Coverage(coverage_code=code, **limits))
    session.flush()

    query = CoiQueryService(session)
    choices = source_options(query.portfolio, primary)
    assert slot not in choices.options
    assert slot not in choices.defaults(primary)
    assert any(disputed.policy_number in msg and "Conflicting" in msg for msg in choices.exclusions)
    own_choices = source_options(query.portfolio, disputed)
    assert slot not in own_choices.options
    assert slot in own_choices.primary_conflicts
    assert slot not in _prepare(session, primary).payload["line_sources"]

    key = f"{primary.id}.{primary.version}.{disputed.id}.{disputed.version}"
    with pytest.raises(ApplicationValidationError) as exc:
        _prepare(session, primary, coverage=CoiCoverageFormInput(slot_sources={slot: key}))
    assert exc.value.error_code == "coi.source_unavailable"

    # Legacy checkbox submissions must not re-enable a disputed primary limit.
    flags = {"auto": "has_auto_liability", "cargo": "has_cargo", "gl": "has_general_liability"}
    if slot in flags:
        assert not getattr(query.compose_defaults(disputed), flags[slot])
        with pytest.raises(ApplicationValidationError, match="Conflicting"):
            _prepare(session, disputed, coverage=CoiCoverageFormInput(**{flags[slot]: True}))


@pytest.mark.parametrize("slot", ["umbrella", "wc"])
@pytest.mark.parametrize("standalone", [False, True])
def test_no_recorded_limits_block_selection_and_issuance(portfolio, slot, standalone):
    session = portfolio.session
    policies = seed_lines(session, slots=(slot,) if standalone else ("auto", slot))
    empty = policies[slot]
    primary = policies.get("auto", empty)
    empty.coverages = (
        [] if standalone else [Coverage(coverage_code=empty.coverages[0].coverage_code)]
    )
    session.flush()

    choices = source_options(CoiQueryService(session).portfolio, primary)
    assert slot not in choices.options
    assert slot not in choices.defaults(primary)
    assert any(empty.policy_number in msg and "Missing" in msg for msg in choices.exclusions)
    key = f"{primary.id}.{primary.version}.{empty.id}.{empty.version}"
    with pytest.raises(ApplicationValidationError) as exc:
        _prepare(session, primary, coverage=CoiCoverageFormInput(slot_sources={slot: key}))
    assert exc.value.error_code == "coi.source_unavailable"

    if standalone:
        with pytest.raises(ApplicationValidationError, match="Missing .* limits"):
            _prepare(session, primary)
    else:
        assert set(_prepare(session, primary).payload["line_sources"]) == {"auto"}


def test_matching_and_missing_recorded_limits_still_render(portfolio, monkeypatch):
    session = portfolio.session
    umbrella, wc = seed_lines(session, slots=("umbrella", "wc")).values()
    umbrella.coverages.append(Coverage(coverage_code="EXCESS_OCCURRENCE", per_occurrence=3_000_000))
    wc.coverages.append(Coverage(coverage_code="WC_EACH_ACCIDENT", per_accident=250_000))
    wc.coverages[1].per_person = None
    fields = _fields(monkeypatch, _prepare(session, umbrella))
    assert fields["ExcessUmbrella_Umbrella_EachOccurrenceAmount"] == "$3,000,000"
    assert fields["ExcessUmbrella_Umbrella_AggregateAmount"] == "$4,000,000"
    prefix = "WorkersCompensationEmployersLiability_EmployersLiability_"
    assert fields[prefix + "EachAccidentLimitAmount"] == "$250,000"
    assert fields[prefix + "DiseaseEachEmployeeLimitAmount"] == ""
    assert fields[prefix + "DiseasePolicyLimitAmount"] == "$550,000"


@pytest.mark.parametrize("missing_carrier", [False, True])
def test_primary_insurer_edits_reach_pdf_without_changing_policy(
    portfolio, monkeypatch, missing_carrier
):
    session = portfolio.session
    auto = seed_lines(session, slots=("auto",))["auto"]
    if missing_carrier:
        auto.carrier_name = auto.naic_number = None
    original = auto.carrier_name, auto.naic_number
    edits = {"carrier_name": "Certificate Mutual"}
    if not missing_carrier:
        edits["naic_number"] = "98765"
    prep = _prepare(
        session,
        auto,
        coverage=CoiCoverageFormInput(has_auto_liability=True),
        insured_overrides=edits,
    )
    fields = _fields(monkeypatch, prep)
    assert fields["Insurer_FullName"] == edits["carrier_name"]
    assert fields["Insurer_NAICCode"] == edits.get("naic_number", "")
    assert (auto.carrier_name, auto.naic_number) == original


def test_changed_insurer_cannot_reuse_a_previous_preview(portfolio):
    session = portfolio.session
    auto = seed_lines(session, slots=("auto",))["auto"]
    preview = _prepare(session, auto, insured_overrides={"carrier_name": "First Mutual"})
    with pytest.raises(ConflictError) as exc:
        CoiCompositionService(session, InMemoryArtifactStore()).generate_single(
            policy_id=auto.id,
            holder_name="Acme Logistics",
            insured_overrides={"carrier_name": "Second Mutual"},
            idempotency_key="changed-insurer",
            expected_fingerprint=preview.fingerprint,
        )
    assert exc.value.error_code == "coi.preparation_changed"


@pytest.mark.parametrize("edit", [{"carrier_name": "Certificate Mutual"}, {"naic_number": "98765"}])
def test_combining_policies_still_rejects_insurer_edits(portfolio, edit):
    auto = seed_lines(portfolio.session, slots=("auto", "gl"))["auto"]
    with pytest.raises(
        ApplicationValidationError, match="Keep the recorded insured and insurer identity"
    ):
        _prepare(portfolio.session, auto, insured_overrides=edit)


def test_no_preset_or_template_values_on_standalone_gl(portfolio, monkeypatch):
    gl = seed_lines(portfolio.session, slots=("gl",))["gl"]
    gl.coverages = [c for c in gl.coverages if c.coverage_code in {"GL_OCCURRENCE", "GL_AGGREGATE"}]
    gl.naic_number = None
    gl.extraction_extras = json.dumps(
        {
            "product_extensions": {
                "general_liability.coverage_trigger": "unknown",
                "general_liability.aggregate_applies_per": "unknown",
            }
        }
    )

    def reject(*args):
        pytest.fail("A recorded GL policy must never expand a preset")

    monkeypatch.setattr("core.application.coi_coverage_overrides.resolve_gl_limits", reject)
    prep = _prepare(
        portfolio.session, gl, coverage=CoiCoverageFormInput(has_general_liability=True)
    )
    fields = _fields(monkeypatch, prep)
    assert [fields[k] for k in GL_FIELDS] == ["$500,000", "", "", "", "$1,000,000", ""]
    assert fields["Insurer_NAICCode"] == ""
    assert fields["Vehicle_ScheduledAutosIndicator"] == "/Off"
    for name in ("ClaimsMade", "Occurrence", "GeneralAggregate_LimitAppliesPerPolicy"):
        assert fields[f"GeneralLiability_{name}Indicator"] == "/Off"
    for name in (
        "Vehicle",
        "OtherPolicy",
        "ExcessUmbrella",
        "WorkersCompensationEmployersLiability",
    ):
        assert fields[f"{name}_InsurerLetterCode"] == ""


def test_split_auto_other_aggregate_and_per_line_codes(portfolio, monkeypatch):
    session = portfolio.session
    policies = seed_lines(session, slots=("gl", "auto"))
    gl, auto = policies["gl"], policies["auto"]
    auto.vehicles = [Vehicle(vin="1" * 17)]
    auto.extraction_extras = json.dumps(
        {
            "vehicles_ontology": [
                {"vin": "1" * 17, "covered_auto_symbols": "7, 8"},
                {"vin": "2" * 17, "covered_auto_symbols": "9"},
            ]
        }
    )
    auto.coverages = [
        Coverage(coverage_code="AUTO_LIAB_BI", per_person=100000, per_accident=300000),
        Coverage(coverage_code="AUTO_LIAB_PD", per_occurrence=50000),
    ]
    gl.extraction_extras = json.dumps(
        {
            "product_extensions": {
                "general_liability.aggregate_applies_per": "other",
                "general_liability.aggregate_applies_other_text": "Per site",
            }
        }
    )
    gl.carrier_name = " CARRIER   b "
    gl.naic_number = auto.naic_number
    opts = source_options(CoiQueryService(session).portfolio, gl)
    coverage = CoiCoverageFormInput(
        slot_sources={k: s.key for k, s in opts.defaults(gl).items()},
        line_overrides={"gl_addl_insd": "Y", "auto_subr_wvd": "Y"},
    )
    fields = _fields(
        monkeypatch, _prepare(session, gl, coi_type="Certificate Holder", coverage=coverage)
    )
    assert (
        fields["Vehicle_InsurerLetterCode"] == fields["GeneralLiability_InsurerLetterCode"] == "A"
    )
    assert fields["Insurer_FullName_B[0]"] == ""
    assert fields["GeneralLiability_OccurrenceIndicator"] == "/1"
    assert fields["GeneralLiability_GeneralAggregate_LimitAppliesToOtherIndicator"] == "/1"
    assert fields["GeneralLiability_GeneralAggregate_LimitAppliesToCode"] == "Per site"
    assert fields["Vehicle_CombinedSingleLimit_EachAccidentAmount"] == ""
    assert (
        fields["Vehicle_ScheduledAutosIndicator"] == fields["Vehicle_HiredAutosIndicator"] == "/1"
    )
    assert fields["Vehicle_NonOwnedAutosIndicator"] == "/Off"
    assert fields["Vehicle_BodilyInjury_PerPersonLimitAmount"] == "$100,000"
    assert fields["Vehicle_BodilyInjury_PerAccidentLimitAmount"] == "$300,000"
    assert fields["Vehicle_PropertyDamage_PerAccidentLimitAmount"] == "$50,000"
    assert fields["CertificateOfInsurance_GeneralLiability_AdditionalInsuredCode"] == "Y"
    assert fields["CertificateOfInsurance_AutomobileLiability_AdditionalInsuredCode"] == "N"
    assert fields["Policy_AutomobileLiability_SubrogationWaivedCode"] == "Y"
    assert fields["Policy_GeneralLiability_SubrogationWaivedCode"] == "N"
    prep = _prepare(
        session,
        gl,
        coverage=CoiCoverageFormInput(
            slot_sources=coverage.slot_sources, line_overrides={"auto_addl_insd": "N"}
        ),
    )
    assert prep.payload["line_sources"]["gl"]["addl_insd"] == "Y"
    assert prep.payload["line_sources"]["auto"]["addl_insd"] == "N"
    assert "also listed as an additional insured" not in prep.holder["description"]


def test_mixed_auto_and_duplicate_gl_keep_the_editor_and_assistant_in_sync(portfolio):
    session = portfolio.session
    policy = seed_lines(session, slots=("auto",))["auto"]
    policy.coverages.extend(
        Coverage(coverage_code="GL_OCCURRENCE", per_occurrence=amount)
        for amount in (500_000, 1_000_000)
    )
    session.flush()
    query = CoiQueryService(session)
    defaults = query.compose_defaults(policy)
    assert [(slot.name, slot.letter) for slot in defaults.slots] == [("auto", "A")]
    prep = _prepare(session, policy, coverage=query.default_coverage_input(policy))
    assert set(prep.payload["line_sources"]) == {"auto"}


def test_customer_choice_shows_business_names_across_distinct_lines(portfolio):
    session = portfolio.session
    auto, gl, cargo = seed_lines(session).values()
    # A blank business name on one policy must not conceal a mismatch between the others.
    gl.business_name, cargo.business_name = "Example East", "Example West"
    session.flush()
    page = CoiQueryService(session).build_page(customer_id=auto.customer_id)
    assert page.selected_policy_id is None
    labels = dict(page.customer_choices)
    assert set(labels) == {auto.id, gl.id, cargo.id}
    assert gl.business_name in labels[gl.id] and cargo.business_name in labels[cargo.id]
    engine, customer_id = session.get_bind(), auto.customer_id
    portfolio.commit()
    user = _session(engine)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", user.raw_token)
        response = client.get("/coi/create", params={"customer_id": customer_id})
        assert response.status_code == 200
        assert "Example East" in response.text and "Example West" in response.text
        assert "Choose a starting policy" in response.text
        assert "cover the same line" not in response.text


def test_ambiguous_or_incompatible_siblings_are_never_guessed(portfolio):
    session = portfolio.session
    policies = seed_lines(session, slots=("auto", "gl", "gl2", "gl3", "gl4", "gl5", "gl6", "gl7"))
    auto = policies["auto"]
    policies["gl3"].insured_name = "Different LLC"
    policies["gl4"].status = "canceled"
    policies["gl5"].policy_status = "replaced"
    policies["gl6"].expiration_date = business_time.today() - timedelta(days=1)
    policies["gl7"].policy_status = "rescinded"
    page = CoiQueryService(session).build_page(customer_id=auto.customer_id)
    assert page.selected_policy_id is None
    assert set(dict(page.customer_choices)) == {
        policies[k].id for k in ("auto", "gl", "gl2", "gl3")
    }
    page = CoiQueryService(session).build_page(policy_id=auto.id)
    assert not page.compose.gl_source and not page.compose.has_general_liability
    assert len(page.compose.gl_options) == 2
    assert "2 active GL policies" in page.compose.slots[0].warning
    assert not _prepare(session, auto).payload["has_general_liability"]
    for reason in ("Different named insured", "canceled", "replaced", "expired", "rescinded"):
        assert any(reason in item for item in page.compose.exclusions)
    for slot in ("gl3", "gl4", "gl5", "gl6", "gl7"):
        other = policies[slot]
        with pytest.raises(ApplicationValidationError):
            _prepare(
                session,
                auto,
                coverage=CoiCoverageFormInput(
                    gl_source=f"{auto.id}.{auto.version}.{other.id}.{other.version}"
                ),
            )
    selected = _prepare(
        session, auto, coverage=CoiCoverageFormInput(gl_source=page.compose.gl_options[1][0])
    )
    assert selected.payload["line_sources"]["gl"]["policy_number"] == policies["gl2"].policy_number


def test_eligibility_boundaries_and_future_warning(portfolio):
    session = portfolio.session
    policies = seed_lines(session, slots=("auto", "gl", "gl2"))
    today = business_time.today()
    gl = policies["gl"]
    gl.effective_date = gl.policy_term.effective_date = today + timedelta(days=5)
    query = CoiQueryService(session)
    assert "not started yet" in query.build_page(policy_id=gl.id).validation_warnings[0]
    assert _prepare(session, gl).payload["line_sources"]["gl"]["policy_number"] == gl.policy_number
    assert (
        _prepare(session, policies["auto"]).payload["line_sources"]["gl"]["policy_number"]
        == policies["gl2"].policy_number
    )
    for days in (15, 14, 0, -1):
        auto = policies["auto"]
        auto.expiration_date = auto.policy_term.expiration_date = today + timedelta(days=days)
        status = evaluate_policy_coi_eligibility(auto, today)
        assert status.active is (days >= 0)
        assert bool(status.warning) is (0 <= days <= 14)
    with pytest.raises(ApplicationValidationError, match="Policy expired on"):
        _prepare(session, auto)


def test_account_only_match_and_expired_gl_cannot_be_replaced_with_preset(portfolio):
    session = portfolio.session
    auto, gl = seed_lines(session, slots=("auto", "gl")).values()
    auto.account = gl.account = Account(account_type="commercial", display_name="Demo Freight")
    gl.customer_id = None
    session.flush()
    assert (
        _prepare(session, auto).payload["line_sources"]["gl"]["policy_number"] == gl.policy_number
    )
    gl.expiration_date = gl.policy_term.expiration_date = business_time.today() - timedelta(days=1)
    page = CoiQueryService(session).build_page(policy_id=auto.id)
    assert page.compose.recorded_gl and not page.compose.gl_options
    with pytest.raises(ApplicationValidationError, match="Choose a recorded General Liability"):
        _prepare(session, auto, coverage=CoiCoverageFormInput(has_general_liability=True))


@pytest.mark.parametrize("assigned", [False, True])
@pytest.mark.parametrize("coi_type", ["Lienholder", "Certificate Holder"])
def test_apd_only_schedule_supplies_both_deductibles(portfolio, assigned, coi_type):
    session = portfolio.session
    vehicle = Vehicle(vin="1HGCM82633A004352")
    policy = seed_lines(session, slots=("auto",), auto_vehicles=[vehicle])["auto"]
    if assigned:
        policy.vehicles.append(Vehicle(vin="1FTFW1ET9DFC10312"))
    policy.coverages = [
        Coverage(coverage_code="APD", vehicle=vehicle if assigned else None, deductible=750)
    ]
    session.flush()
    prep = _prepare(
        session,
        policy,
        coi_type=coi_type,
        vehicle_ids=[vehicle.id],
        coverage=CoiCoverageFormInput(
            include_physical_damage=coi_type != "Lienholder",
            comp_deductible="$1",
            coll_deductible="$2",
        ),
    )
    line = prep.payload["line_sources"]["physical_damage"]
    assert (line["comp_deductible"], line["coll_deductible"]) == ("$750", "$750")


@pytest.mark.parametrize(
    "coverage",
    [None, CoiCoverageFormInput(), CoiCoverageFormInput(has_non_trucking_liability=True)],
)
def test_implicit_or_legacy_ntl_must_cover_selected_vehicle(portfolio, coverage):
    session = portfolio.session
    policy = seed_lines(session, slots=("ntl",))["ntl"]
    first, second = Vehicle(vin="1HGCM82633A004352"), Vehicle(vin="1FTFW1ET9DFC10312")
    policy.vehicles = [first, second]
    policy.coverages[0].vehicle = first
    session.flush()
    with pytest.raises(ApplicationValidationError, match="schedule does not cover"):
        _prepare(session, policy, vehicle_ids=[second.id], coverage=coverage)
    prep = _prepare(session, policy, vehicle_ids=[first.id], coverage=coverage)
    assert "ntl" in prep.payload["line_sources"]


def test_apd_without_a_deductible_keeps_manual_lienholder_entry(portfolio):
    session = portfolio.session
    vehicle = Vehicle(vin="1HGCM82633A004352")
    policy = seed_lines(session, slots=("auto",), auto_vehicles=[vehicle])["auto"]
    policy.coverages.append(Coverage(coverage_code="APD", vehicle=vehicle))
    session.flush()
    assert (
        "physical_damage" not in source_options(CoiQueryService(session).portfolio, policy).options
    )
    prep = _prepare(
        session,
        policy,
        coi_type="Lienholder",
        vehicle_ids=[vehicle.id],
        coverage=CoiCoverageFormInput(comp_deductible="$500", coll_deductible="$750"),
    )
    assert (prep.payload["comp_deductible"], prep.payload["coll_deductible"]) == ("$500", "$750")


def test_conflicting_ntl_cannot_leak_through_flat_payload(portfolio):
    session = portfolio.session
    policy = seed_lines(session, slots=("auto",))["auto"]
    policy.coverages.extend(
        Coverage(coverage_code="NTL", combined_single_limit=n) for n in (500000, 800000)
    )
    session.flush()
    with pytest.raises(ApplicationValidationError, match="Conflicting"):
        _prepare(session, policy, coverage=CoiCoverageFormInput(has_auto_liability=True))
    for coverage in (
        None,
        CoiCoverageFormInput(has_auto_liability=True, has_non_trucking_liability=False),
    ):
        prep = _prepare(session, policy, coverage=coverage)
        assert not prep.payload["has_non_trucking_liability"]
        assert set(prep.payload["line_sources"]) == {"auto"}


def test_physical_damage_sibling_uses_own_schedule_and_cannot_share_cargo_row(
    portfolio, monkeypatch
):
    session = portfolio.session
    policies = seed_lines(session, slots=("auto", "gl", "umbrella", "wc", "cargo", "ntl", "auto2"))
    primary, damage = policies["gl"], policies["auto2"]
    vehicle = Vehicle(vin="3" * 17)
    damage.vehicles.append(vehicle)
    damage.coverages = [Coverage(coverage_code="COMP", vehicle=vehicle, deductible=725)]
    session.flush()
    opts = source_options(CoiQueryService(session).portfolio, primary)
    keys = {slot: sources[0].key for slot, sources in opts.options.items()}
    with pytest.raises(ApplicationValidationError, match="at most 6 insurers"):
        _prepare(session, primary, coverage=CoiCoverageFormInput(slot_sources=keys))
    keys = {slot: keys[slot] for slot in ("gl", "physical_damage", "cargo")}
    with pytest.raises(ApplicationValidationError, match="share a certificate row"):
        _prepare(session, primary, coverage=CoiCoverageFormInput(slot_sources=keys))
    del keys["cargo"]
    prep = _prepare(
        session,
        primary,
        vehicle_ids=[vehicle.id],
        coverage=CoiCoverageFormInput(
            slot_sources=keys,
            comp_deductible="$1",
            coll_deductible="$2",
        ),
    )
    fields = _fields(monkeypatch, prep)
    assert fields["OtherPolicy_InsurerLetterCode"] == "B"
    assert fields["OtherPolicy_PolicyNumberIdentifier"] == damage.policy_number
    assert "$725" in fields["OtherPolicy_CoverageLimitAmount"]
    assert "$2" not in fields["OtherPolicy_CoverageLimitAmount"]


@pytest.mark.parametrize("combined", [False, True])
def test_repeat_download_reuses_only_the_unchanged_certificate(portfolio, combined, monkeypatch):
    session = portfolio.session
    policies = seed_lines(session, slots=("auto", "gl") if combined else ("auto",))
    auto = policies["auto"]
    engine = session.get_bind()
    pid, version = auto.id, auto.version
    expiration = auto.expiration_date
    target_id = policies["gl" if combined else "auto"].id
    form = {
        "policy_id": str(pid),
        "holder": "Acme Logistics",
        "idempotency_key": "repeat-download",
        "delivery_action": "download",
    }
    if combined:
        keys = _prepare(session, auto).request_json["coverage_sources"]
        form.update({f"{slot}_source": key for slot, key in keys.items()})
    else:
        form["has_auto_liability"] = "on"
    portfolio.commit()
    user = _session(engine)
    form["_csrf"] = user.csrf_token
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", user.raw_token)
        preview = client.post("/coi/create/preview", data=form)
        assert preview.status_code == 200
        form["preview_fingerprint"] = re.search(
            r'name="preview_fingerprint" value="([^"]+)"', preview.text
        ).group(1)

        def download(**changes):
            return client.post("/coi/create/generate", data={**form, **changes})

        first = download()
        assert first.status_code == 200 and first.content.startswith(b"%PDF")
        with UnitOfWork(engine) as uow:
            assert uow.session.get(Policy, pid).version == version + 1
            assert uow.session.query(AdditionalInterest).filter_by(policy_id=pid).count() == 1

        second = download()
        assert second.status_code == 200 and second.url == first.url
        assert second.content == first.content
        assert download(holder="Beta Brokers").status_code == 409
        assert download(description="Different certificate").status_code == 409
        assert download(idempotency_key="different-key").status_code == 409
        with monkeypatch.context() as patch:
            patch.setattr(business_time, "today", lambda: expiration + timedelta(days=1))
            assert download().status_code == 409

        # A change to a child row must invalidate the artifact even without a version bump.
        with UnitOfWork(engine) as uow:
            target = uow.session.get(Policy, target_id)
            if combined:
                target.coverages[0].per_occurrence = 900_000
            else:
                target.vehicles.append(Vehicle(year=2024, make="Volvo", model="VNL", vin="1" * 17))
            uow.commit()
        assert download().status_code == 409
        with UnitOfWork(engine) as uow:
            target = uow.session.get(Policy, target_id)
            if combined:
                target.coverages[0].per_occurrence = 500_000
            else:
                target.vehicles.clear()
            target.carrier_name = "Changed Mutual"
            target.version += 1
            uow.commit()
        assert download().status_code == 409
        assert download(holder="Beta Brokers").status_code == 409


def test_customer_url_rechecks_every_version_and_expiration(portfolio):
    session = portfolio.session
    policies = seed_lines(session)
    auto, gl, cargo = policies.values()
    engine = session.get_bind()
    cid, pid, gid = auto.customer_id, auto.id, gl.id
    svc = CoiCompositionService(session, InMemoryArtifactStore())
    before = _prepare(session, auto)
    args = {"policy_id": pid, "holder_name": "Acme Logistics"}
    cargo.version += 1
    with pytest.raises(ConflictError) as exc:
        svc.generate_single(
            **args, idempotency_key="changed", expected_fingerprint=before.fingerprint
        )
    assert exc.value.error_code == "coi.preparation_changed"
    keys = _prepare(session, auto).request_json["coverage_sources"]
    portfolio.commit()
    user = _session(engine)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", user.raw_token)
        page = client.get("/coi/create", params={"customer_id": cid})
        assert page.status_code == 200
        for key in keys.values():
            assert f'value="{key}" selected' in page.text
        form = {
            "_csrf": user.csrf_token,
            "policy_id": str(pid),
            "holder": "Acme Logistics",
            **{f"{slot}_source": key for slot, key in keys.items()},
        }
        assert client.post("/coi/create/preview", data=form).status_code == 200
        with UnitOfWork(engine) as uow:
            uow.session.get(Policy, gid).version += 1
            uow.commit()
        for mode in ("single", "bulk"):
            response = client.post(
                "/coi/create/generate", data={**form, "mode": mode, "delivery_action": "download"}
            )
            assert response.status_code == 409
            assert response.headers["content-type"].startswith("text/html")
            assert "<html" in response.text and "Reload" in response.text
        with UnitOfWork(engine) as uow:
            uow.session.get(Policy, pid).expiration_date = business_time.today() - timedelta(days=1)
            uow.commit()
        page = client.get("/coi/create", params={"policy_id": pid})
        assert "Policy expired on" in page.text and 'id="create-coi-generate-form"' not in page.text
        blocked = client.post("/coi/create/generate", data=form)
        assert blocked.status_code == 422 and "Policy expired on" in blocked.text
