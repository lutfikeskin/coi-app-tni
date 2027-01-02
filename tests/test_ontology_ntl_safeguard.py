"""Regression tests for Phase 0 Slice A: ontology fixes, NTL/Bobtail/Unladen, and ACORD 25 safeguard."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.application.coi_coverage_overrides import (
    CoiCoverageFormInput,
    apply_coi_coverage_overrides,
)
from core.application.coi_query import CoiQueryService
from core.application.coi_workflow import validate_coi_generation
from core.coi_payload import COIService
from modules.coi import COIGenerator
from policyextract.ontology.limits import (
    apply_derived_limit_display,
    format_policy_limits,
    resolve_limits_from_coverages,
    resolve_policy_limits,
)
from policyextract.ontology.normalization import (
    POLICY_WIDE_AUTO_CODES,
    apply_alias_resolution,
    enrich_statutory_policy_display,
    normalize_extracted_coverages,
)
from policyextract.ontology.registry import (
    COVERAGE_REGISTRY,
    CoverageFamily,
    LimitStructure,
    LineOfBusiness,
    is_coverage_allowed_for_policy_type,
    summarize_auto_liability,
    summarize_non_trucking_liability,
    validate_coverage,
)
from policyextract.ontology.vocabulary import (
    get_coverage_vocabulary_for_policy_type,
    prompt_aliases_for_code,
)
from policyextract.pipeline.coverage_backfill import synthesize_missing_coverages
from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals
from policyextract.pipeline.extraction_assembly import assemble_extraction_result
from policyextract.pipeline.extraction_types import ExtractionContext
from policyextract.products.commercial_auto.validators import validate_commercial_auto
from reporting.acord_view import build_acord_view, build_acord_view_from_orm_policy

NTL_MISSING_LIMIT_ERROR = (
    "Non-Trucking Liability is on the policy but has no limit. "
    "Add the limit to the policy before issuing a certificate."
)


class _StubPdfProcessor:
    def get_dimensions(self) -> list[dict]:
        return []

    def get_page_count(self) -> int:
        return 1

    def extract_text(self, _pages) -> str:
        return ""


def _orm_coverage(**kwargs):
    defaults = {
        "coverage_code": None,
        "family": None,
        "type": None,
        "per_person": None,
        "per_accident": None,
        "per_occurrence": None,
        "combined_single_limit": None,
        "aggregate": None,
        "deductible": None,
        "limit_descriptor": None,
        "limit_per_person": None,
        "limit_per_accident": None,
        "limit_property_damage": None,
        "vehicle": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _orm_policy(coverages, **overrides):
    defaults = {
        "id": 1,
        "carrier_name": "Progressive",
        "underwriter_name": "United Financial Casualty Co",
        "naic_number": "11770",
        "policy_number": "NTL-100",
        "effective_date": datetime(2026, 1, 1),
        "expiration_date": datetime(2027, 1, 1),
        "insured_name": "Owner Operator LLC",
        "insured_address": "100 Main St",
        "insured_city": "Detroit",
        "insured_state_code": "MI",
        "insured_zip": "48201",
        "has_auto_liability": True,  # Intentionally simulates legacy column default
        "has_general_liability": False,
        "has_full_collision": False,
        "vehicles": [],
        "drivers": [],
        "coverages": coverages,
        "extraction_extras": None,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _holder(**overrides):
    data = {
        "name": "Brokerage Logistics LLC",
        "address": "500 Freight Way",
        "city": "Chicago",
        "state": "IL",
        "zip": "60601",
        "description": "Operations note",
    }
    data.update(overrides)
    return data


def _generate_unflattened_widgets(policy_data: dict, holder_data: dict) -> dict[str, str]:
    import fitz

    gen = COIGenerator(template_path="data/COI Example.pdf")
    real_open = fitz.open

    def open_skip_bake(data, filetype=None):
        doc = real_open(data, filetype=filetype)
        doc.bake = lambda: None
        return doc

    fitz.open = open_skip_bake
    try:
        pdf_bytes = gen.generate_coi(policy_data, holder_data)
    finally:
        fitz.open = real_open

    targets = {
        "auto_letter": "Vehicle_InsurerLetterCode_A[0]",
        "auto_policy": "Policy_AutomobileLiability_PolicyNumberIdentifier_A[0]",
        "auto_eff": "Policy_AutomobileLiability_EffectiveDate_A[0]",
        "auto_exp": "Policy_AutomobileLiability_ExpirationDate_A[0]",
        "auto_csl": "Vehicle_CombinedSingleLimit_EachAccidentAmount_A[0]",
        "addl_auto": "CertificateOfInsurance_AutomobileLiability_AdditionalInsuredCode_A[0]",
        "subr_auto": "Policy_AutomobileLiability_SubrogationWaivedCode_A[0]",
        "other_letter": "OtherPolicy_InsurerLetterCode_A[0]",
        "other_box": "OtherPolicy_OtherPolicyDescription_A[0]",
        "other_limit": "OtherPolicy_CoverageLimitAmount_A[0]",
        "other_policy": "OtherPolicy_PolicyNumberIdentifier_A[0]",
        "other_eff": "OtherPolicy_PolicyEffectiveDate_A[0]",
        "other_exp": "OtherPolicy_PolicyExpirationDate_A[0]",
        "addl_other": "CertificateOfInsurance_OtherPolicy_AdditionalInsuredCode_A[0]",
        "subr_other": "OtherPolicy_SubrogationWaivedCode_A[0]",
        "auto_other_tick": "Vehicle_OtherCoveredAutoIndicator_A[0]",
        "auto_other_name": "Vehicle_OtherCoveredAutoDescription_A[0]",
        "auto_scheduled_tick": "Vehicle_ScheduledAutosIndicator_A[0]",
        "description": "CertificateOfLiabilityInsurance_ACORDForm_RemarkText_A[0]",
    }
    values: dict[str, str] = {}
    doc = fitz.open("pdf", pdf_bytes)
    try:
        for page in doc:
            for widget in page.widgets():
                wname = widget.field_name or ""
                for key, suffix in targets.items():
                    if wname == suffix or wname.endswith(suffix):
                        values[key] = str(widget.field_value or "")
    finally:
        doc.close()
    return values


# --- 1. Prompt / Registry Fixes: MI_PPI, UIM_PD, GL MED_PAY, ontology_golden.json ---


def test_mi_ppi_registered_allowed_and_aliased():
    reg = COVERAGE_REGISTRY["MI_PPI"]
    assert reg["family"] == CoverageFamily.OTHER
    assert reg["line_of_business"] == LineOfBusiness.AUTO
    assert reg["limit_structure"] == LimitStructure.PER_OCCURRENCE
    assert reg["allowed_limits"] == ["per_occurrence"]

    cov = {
        "coverage_code": "MI_PPI",
        "family": CoverageFamily.OTHER,
        "limit_structure": LimitStructure.PER_OCCURRENCE,
        "limits": {"per_occurrence": 1_000_000},
    }
    assert validate_coverage(cov) == (True, None)
    assert is_coverage_allowed_for_policy_type("MI_PPI", "personal_auto") is True
    assert is_coverage_allowed_for_policy_type("MI_PPI", "commercial_auto") is True
    assert is_coverage_allowed_for_policy_type("MI_PPI", "general_liability") is False
    assert "MI_PPI" in POLICY_WIDE_AUTO_CODES
    assert prompt_aliases_for_code("MI_PPI", "personal_auto")

    for raw_name in (
        "Michigan PPI",
        "MI PPI",
        "Property Protection",
        "Property Protection Insurance",
    ):
        resolved = apply_alias_resolution([{"coverage_code": None, "display_name": raw_name}])
        assert resolved[0]["coverage_code"] == "MI_PPI"

    # MI_PPI must never populate Primary Auto Liability.
    assert summarize_auto_liability([cov]) is None
    assert resolve_limits_from_coverages([cov]).has_auto_liability is False


def test_uim_pd_registered_allowed_aliased_and_normalized():
    reg = COVERAGE_REGISTRY["UIM_PD"]
    assert reg["family"] == CoverageFamily.UNDERINSURED_MOTORIST
    assert reg["line_of_business"] == LineOfBusiness.AUTO
    assert reg["limit_structure"] == LimitStructure.PER_OCCURRENCE
    assert "per_occurrence" in reg["allowed_limits"]

    cov = {
        "coverage_code": "UIM_PD",
        "family": CoverageFamily.UNDERINSURED_MOTORIST,
        "limit_structure": LimitStructure.PER_OCCURRENCE,
        "limits": {"per_occurrence": 25_000},
        "deductible": 250,
    }
    assert validate_coverage(cov) == (True, None)
    assert is_coverage_allowed_for_policy_type("UIM_PD", "personal_auto") is True
    assert is_coverage_allowed_for_policy_type("UIM_PD", "commercial_auto") is True
    assert "UIM_PD" not in POLICY_WIDE_AUTO_CODES
    assert prompt_aliases_for_code("UIM_PD", "personal_auto")

    for raw_name in (
        "Underinsured Motorist PD",
        "Underinsured Motorist Property Damage",
        "UIM PD",
        "UIM Property Damage",
    ):
        resolved = apply_alias_resolution([{"coverage_code": None, "display_name": raw_name}])
        assert resolved[0]["coverage_code"] == "UIM_PD"

    normalized = normalize_extracted_coverages(
        [{"coverage_code": "UIM_PD", "limits": {"per_accident": 25_000}, "vehicle_vin": "VIN1"}]
    )
    assert normalized[0]["limits"] == {"per_occurrence": 25_000}
    assert normalized[0]["vehicle_vin"] == "VIN1"


def test_gl_med_pay_allowed_in_ontology_vocabulary_and_assembly():
    assert is_coverage_allowed_for_policy_type("MED_PAY", "general_liability") is True
    assert is_coverage_allowed_for_policy_type("MED_PAY", "personal_auto") is True
    assert is_coverage_allowed_for_policy_type("MED_PAY", "commercial_auto") is True

    gl_vocab = get_coverage_vocabulary_for_policy_type("general_liability")
    assert "MED_PAY" in gl_vocab
    assert "MED_PAY" in get_coverage_vocabulary_for_policy_type("bop")
    assert "MED_PAY" in get_coverage_vocabulary_for_policy_type("commercial_package")

    ctx = ExtractionContext(
        file_bytes=b"%PDF",
        file_hash="gl-medpay",
        classification={"document_type": "declarations_page", "policy_type": "general_liability"},
        extracted_data={
            "policy": {"policy_number": "GL-100"},
            "coverages": [
                {
                    "coverage_code": "GL_OCCURRENCE",
                    "family": "general_liability",
                    "limit_structure": "per_occurrence",
                    "limits": {"per_occurrence": 1_000_000},
                },
                {
                    "coverage_code": "MED_PAY",
                    "family": "medical_payments",
                    "limit_structure": "split",
                    "limits": {"per_person": 5_000},
                },
            ],
            "vehicles": [],
            "drivers": [],
        },
    )
    assembled = assemble_extraction_result(ctx, _StubPdfProcessor())
    codes = {row["coverage_code"] for row in assembled["coverages"]}
    assert codes == {"GL_OCCURRENCE", "MED_PAY"}
    assert assembled["extraction_audit"]["rejected_coverages"] == []
    assert assembled["policy"]["med_pay_limit"] == "$5,000"


def test_ontology_golden_fixture_passes_registry_and_policy_type_validation():
    golden_path = Path(__file__).resolve().parent / "data" / "generic" / "ontology_golden.json"
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    policy_type = golden["classification"]["policy_type"]

    for cov in golden["coverages"]:
        code = cov["coverage_code"]
        assert code in COVERAGE_REGISTRY, f"{code} missing from COVERAGE_REGISTRY"
        assert is_coverage_allowed_for_policy_type(code, policy_type), (
            f"{code} disallowed for {policy_type}"
        )
        assert validate_coverage(cov) == (True, None)


# --- 2. NTL / Bobtail / Unladen Ontology, Normalization, Assembly & Validators ---


@pytest.mark.parametrize("code", ["NTL", "BOBTAIL_LIAB", "UNLADEN_LIAB"])
def test_ntl_bobtail_unladen_registry_accepts_csl_and_occurrence_aggregate(code):
    reg = COVERAGE_REGISTRY[code]
    assert reg["family"] == CoverageFamily.NON_TRUCKING_LIABILITY
    assert reg["line_of_business"] == LineOfBusiness.AUTO
    assert set(reg["allowed_limits"]) == {"combined_single_limit", "per_occurrence", "aggregate"}
    assert is_coverage_allowed_for_policy_type(code, "commercial_auto") is True
    assert is_coverage_allowed_for_policy_type(code, "personal_auto") is False
    assert is_coverage_allowed_for_policy_type(code, "general_liability") is False
    assert code in POLICY_WIDE_AUTO_CODES

    csl_row = {
        "coverage_code": code,
        "family": CoverageFamily.NON_TRUCKING_LIABILITY,
        "limit_structure": LimitStructure.CSL,
        "limits": {"combined_single_limit": 1_000_000},
    }
    occ_agg_row = {
        "coverage_code": code,
        "family": CoverageFamily.NON_TRUCKING_LIABILITY,
        "limit_structure": LimitStructure.PER_OCCURRENCE,
        "limits": {"per_occurrence": 1_000_000, "aggregate": 2_000_000},
    }
    assert validate_coverage(csl_row) == (True, None)
    assert validate_coverage(occ_agg_row) == (True, None)

    # Commercial auto deterministic validator must not flag CSL or Occ/Agg NTL rows.
    for row in (csl_row, occ_agg_row):
        payload = {
            "classification": {
                "document_type": "declarations_page",
                "policy_type": "commercial_auto",
            },
            "policy": {
                "policy_number": "NTL-VAL-1",
                "carrier_name": "Synthetic Mutual",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "insured_name": "Synthetic Insured",
            },
            "vehicles": [],
            "coverages": [row],
            "extraction_audit": {"rejected_coverages": []},
        }
        assert list(validate_commercial_auto(payload)) == []


@pytest.mark.parametrize(
    ("raw_label", "expected_code"),
    [
        ("Non-Trucking Liability", "NTL"),
        ("Non-Truck Liability", "NTL"),
        ("Non Trucking Liability", "NTL"),
        ("NTL", "NTL"),
        ("Non-Trucking Auto Liability", "NTL"),
        ("Bobtail", "BOBTAIL_LIAB"),
        ("Bobtail Liability", "BOBTAIL_LIAB"),
        ("Bobtail Insurance", "BOBTAIL_LIAB"),
        ("Deadhead", "UNLADEN_LIAB"),
        ("Deadhead Liability", "UNLADEN_LIAB"),
        ("Unladen", "UNLADEN_LIAB"),
        ("Unladen Liability", "UNLADEN_LIAB"),
        ("Unladen Auto Liability", "UNLADEN_LIAB"),
    ],
)
def test_ntl_bobtail_unladen_alias_resolution_and_policy_wide_scope(raw_label, expected_code):
    rows = apply_alias_resolution(
        [
            {
                "coverage_code": None,
                "display_name": raw_label,
                "limits": {"combined_single_limit": 1_000_000},
                "vehicle_vin": "1FUJGLDR5CSBM1234",
            }
        ]
    )
    assert rows[0]["coverage_code"] == expected_code
    normalized = normalize_extracted_coverages(rows)
    assert normalized[0]["vehicle_vin"] is None


class _TextPagesProcessor:
    def __init__(self, pages: list[str]):
        self._pages = pages

    def get_page_count(self) -> int:
        return len(self._pages)

    def extract_text(self, page_indexes: list[int]) -> str:
        return self._pages[page_indexes[0]]


@pytest.mark.parametrize(
    ("page_text", "expected_code"),
    [
        ("Deadhead Liability $1,000,000 CSL", "UNLADEN_LIAB"),
        ("Deadhead coverage applies while not under dispatch", "UNLADEN_LIAB"),
        ("Unladen Liability $1,000,000 CSL", "UNLADEN_LIAB"),
        ("Bobtail Liability $1,000,000 CSL", "BOBTAIL_LIAB"),
        ("Bobtail Insurance $1,000,000 CSL", "BOBTAIL_LIAB"),
    ],
)
def test_deadhead_is_unladen_not_bobtail_in_extraction_vocabulary(page_text, expected_code):
    # Deadhead means driving an empty trailer (unladen); bobtail means a
    # tractor with no trailer at all. The two must not share a code.
    signals = collect_coverage_text_signals(_TextPagesProcessor([page_text]), "commercial_auto")
    non_trucking = {
        code
        for signal in signals
        for code in signal["expected_codes"]
        if code in {"NTL", "BOBTAIL_LIAB", "UNLADEN_LIAB"}
    }
    assert non_trucking == {expected_code}

    bobtail_aliases = prompt_aliases_for_code("BOBTAIL_LIAB", "commercial_auto")
    unladen_aliases = prompt_aliases_for_code("UNLADEN_LIAB", "commercial_auto")
    assert not any("deadhead" in alias for alias in bobtail_aliases)
    assert "deadhead liability" in unladen_aliases


@pytest.mark.parametrize("code", ["NTL", "BOBTAIL_LIAB", "UNLADEN_LIAB"])
def test_ntl_bobtail_unladen_never_populates_auto_liability_or_backfills_auto_csl(code):
    csl_cov = {
        "coverage_code": code,
        "family": CoverageFamily.NON_TRUCKING_LIABILITY,
        "limit_structure": LimitStructure.CSL,
        "limits": {"combined_single_limit": 1_000_000},
    }
    assert summarize_auto_liability([csl_cov]) is None
    ntl_summary = summarize_non_trucking_liability([csl_cov])
    assert ntl_summary is not None
    assert ntl_summary["type"] == "csl"
    assert ntl_summary["value"] == 1_000_000
    assert ntl_summary["coverage_code"] == code

    # Even a legacy row stored with family="auto_liability" must not populate primary Auto Liability.
    legacy_row = {**csl_cov, "family": CoverageFamily.AUTO_LIABILITY}
    assert summarize_auto_liability([legacy_row]) is None
    legacy_view = resolve_limits_from_coverages([legacy_row])
    assert legacy_view.has_auto_liability is False
    assert legacy_view.has_non_trucking_liability is True
    assert legacy_view.non_trucking_liability.amount == 1_000_000

    # Backfill must NOT fabricate AUTO_LIAB_CSL from a flat liability_limit string.
    assert (
        synthesize_missing_coverages(
            [csl_cov],
            {"liability_limit": "$1,000,000"},
            "commercial_auto",
        )
        == []
    )

    # Statutory policy display helper must not leak NTL into statutory_auto_liability_display.
    payload = {"policy": {}, "coverages": [legacy_row]}
    enrich_statutory_policy_display(payload)
    assert "statutory_auto_liability_display" not in payload["policy"]


def test_assembly_keeps_csl_bobtail_isolated_from_primary_auto_liability():
    ctx = ExtractionContext(
        file_bytes=b"%PDF",
        file_hash="bobtail-csl",
        classification={"document_type": "declarations_page", "policy_type": "commercial_auto"},
        extracted_data={
            "policy": {
                "policy_number": "BT-100",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "liability_limit": "$1,000,000",
            },
            "coverages": [
                {
                    "coverage_code": None,
                    "display_name": "Bobtail Liability",
                    "limit_structure": "csl",
                    "limits": {"combined_single_limit": 1_000_000},
                }
            ],
            "vehicles": [],
            "drivers": [],
        },
    )
    assembled = assemble_extraction_result(ctx, _StubPdfProcessor())
    assert [c["coverage_code"] for c in assembled["coverages"]] == ["BOBTAIL_LIAB"]
    assert assembled["coverages"][0]["family"] == CoverageFamily.NON_TRUCKING_LIABILITY
    assert assembled["coverages"][0]["limit_structure"] == LimitStructure.CSL
    assert assembled["extraction_audit"]["rejected_coverages"] == []
    assert assembled["policy"]["has_auto_liability"] is False
    assert assembled["policy"]["liability_limit"] == ""
    assert assembled["policy"]["has_non_trucking_liability"] is True
    assert assembled["policy"]["non_trucking_liability_limit"] == "$1,000,000 CSL"
    assert assembled["policy"]["non_trucking_liability_label"] == "Bobtail Liability"


def _assemble_single_coverage(file_hash: str, coverage: dict) -> dict:
    ctx = ExtractionContext(
        file_bytes=b"%PDF",
        file_hash=file_hash,
        classification={"document_type": "declarations_page", "policy_type": "commercial_auto"},
        extracted_data={
            "policy": {
                "policy_number": "SYN-NTL-1",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
            },
            "coverages": [coverage],
            "vehicles": [],
            "drivers": [],
        },
    )
    return assemble_extraction_result(ctx, _StubPdfProcessor())


@pytest.mark.parametrize("code", ["NTL", "BOBTAIL_LIAB", "UNLADEN_LIAB"])
def test_assembly_realigns_legacy_auto_liability_family_on_ntl_rows(code):
    assembled = _assemble_single_coverage(
        f"legacy-family-{code}",
        {
            "coverage_code": code,
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1_000_000},
        },
    )

    assert [c["coverage_code"] for c in assembled["coverages"]] == [code]
    assert assembled["coverages"][0]["family"] == CoverageFamily.NON_TRUCKING_LIABILITY
    assert assembled["extraction_audit"]["rejected_coverages"] == []
    assert f"Aligned {code} family with its registry entry." in (
        assembled["extraction_audit"].get("ontology_notes") or []
    )
    assert assembled["policy"]["has_auto_liability"] is False
    assert assembled["policy"]["has_non_trucking_liability"] is True


@pytest.mark.parametrize(
    ("code", "family", "limit_structure", "limits"),
    [
        ("NTL", "general_liability", "csl", {"combined_single_limit": 1_000_000}),
        ("NTL", "cargo", "csl", {"combined_single_limit": 1_000_000}),
        ("AUTO_LIAB_CSL", "non_trucking_liability", "csl", {"combined_single_limit": 1_000_000}),
    ],
)
def test_assembly_still_rejects_other_wrong_families(code, family, limit_structure, limits):
    assembled = _assemble_single_coverage(
        f"wrong-family-{code}-{family}",
        {
            "coverage_code": code,
            "family": family,
            "limit_structure": limit_structure,
            "limits": limits,
        },
    )

    assert assembled["coverages"] == []
    rejected = assembled["extraction_audit"]["rejected_coverages"]
    assert [r["coverage_code"] for r in rejected] == [code]
    assert "Family mismatch" in rejected[0]["reason"]
    assert not any(
        "family with its registry entry" in note
        for note in assembled["extraction_audit"].get("ontology_notes") or []
    )


def test_apply_derived_limit_display_clears_primary_auto_for_ntl_only():
    policy = {"has_auto_liability": True, "liability_limit": "$1,000,000"}
    coverages = [
        {
            "coverage_code": "NTL",
            "family": CoverageFamily.NON_TRUCKING_LIABILITY,
            "limit_structure": LimitStructure.PER_OCCURRENCE,
            "limits": {"per_occurrence": 1_000_000, "aggregate": 2_000_000},
        }
    ]
    apply_derived_limit_display(policy, coverages)
    assert policy["has_auto_liability"] is False
    assert policy["liability_limit"] == ""
    assert policy["has_non_trucking_liability"] is True
    assert policy["non_trucking_liability_limit"] == "$1,000,000 Occ"


# --- 3. Policy Limits, ACORD View & ACORD 25 COI Safeguard ---


def test_policy_limits_and_acord_view_isolate_ntl_from_primary_auto():
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            )
        ]
    )
    view = resolve_policy_limits(policy)
    assert view.has_auto_liability is False
    assert view.auto_liability.has_value() is False
    assert view.has_non_trucking_liability is True
    assert view.non_trucking_liability.amount == 1_000_000

    formatted = format_policy_limits(view)
    assert formatted["has_auto_liability"] is False
    assert formatted["liability_limit"] == ""
    assert formatted["has_non_trucking_liability"] is True
    assert formatted["non_trucking_liability_limit"] == "$1,000,000 CSL"
    assert formatted["non_trucking_liability_label"] == "Non-Trucking Liability"

    payload = COIService.build_generation_payload(policy)
    assert payload["has_auto_liability"] is False
    assert payload["liability_limit"] == ""
    assert payload["has_non_trucking_liability"] is True
    assert payload["non_trucking_liability_limit"] == "$1,000,000 CSL"
    assert payload["non_trucking_liability_label"] == "Non-Trucking Liability"

    acord = build_acord_view_from_orm_policy(policy)
    assert acord["acord_25_automobile_liability"]["liability_limit"] == ""
    assert acord["acord_25_non_trucking_liability"]["label"] == "Non-Trucking Liability"
    assert acord["acord_25_non_trucking_liability"]["limit"] == "$1,000,000 CSL"
    assert CoverageFamily.AUTO_LIABILITY not in acord["coverages_by_family"]
    assert CoverageFamily.NON_TRUCKING_LIABILITY in acord["coverages_by_family"]

    # Raw build_acord_view must also refuse to leak a stale flat liability_limit when NTL-only.
    raw_acord = build_acord_view(
        {
            "policy": {"carrier_name": "Carrier", "liability_limit": "$1,000,000"},
            "coverages": [
                {
                    "coverage_code": "BOBTAIL_LIAB",
                    "family": "non_trucking_liability",
                    "limits": {"per_occurrence": 500_000},
                }
            ],
        }
    )
    assert raw_acord["acord_25_automobile_liability"]["liability_limit"] == ""
    assert raw_acord["acord_25_non_trucking_liability"]["label"] == "Bobtail Liability"
    assert raw_acord["acord_25_non_trucking_liability"]["limit"] == "$500,000 Occ"


def _assert_ntl_in_auto_row(widgets, *, label, csl, policy_number, addl="Y"):
    """NTL / Bobtail fills the Automobile Liability row through its blank "Other" box."""
    assert widgets["auto_letter"] == "A"
    assert widgets["auto_policy"] == policy_number
    assert widgets["auto_eff"] == "01/01/2026"
    assert widgets["auto_exp"] == "01/01/2027"
    assert widgets["auto_csl"] == csl
    assert widgets["addl_auto"] == addl
    assert widgets["subr_auto"] == "N"
    assert widgets["auto_other_tick"] not in ("", "Off")
    assert widgets["auto_other_name"] == label
    # The template ships SCHEDULED AUTOS ticked; an NTL certificate clears it.
    assert widgets["auto_scheduled_tick"] in ("", "Off")


@pytest.mark.parametrize(
    ("code", "expected_label", "limit_kwargs", "expected_csl"),
    [
        ("NTL", "Non-Trucking Liability", {"combined_single_limit": 1_000_000}, "$1,000,000"),
        ("BOBTAIL_LIAB", "Bobtail Liability", {"per_occurrence": 750_000}, "$750,000 Occ"),
        (
            "UNLADEN_LIAB",
            "Unladen Liability",
            {"combined_single_limit": 1_000_000},
            "$1,000,000",
        ),
    ],
)
def test_acord_25_puts_ntl_bobtail_unladen_in_the_auto_liability_other_box(
    code, expected_label, limit_kwargs, expected_csl
):
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code=code,
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                **limit_kwargs,
            )
        ],
        policy_number="NTL-500",
    )
    payload = COIService.build_generation_payload(
        policy, overrides={"coi_type": "Additional Insured"}
    )
    widgets = _generate_unflattened_widgets(payload, _holder())

    _assert_ntl_in_auto_row(
        widgets, label=expected_label, csl=expected_csl, policy_number="NTL-500"
    )
    # NTL no longer uses the bottom Other Policy row or Remarks.
    for key in ("other_letter", "other_box", "other_limit", "other_policy", "addl_other"):
        assert widgets.get(key, "") == ""
    assert expected_label not in widgets.get("description", "")


def test_acord_25_certificate_holder_ntl_marks_addl_insd_n():
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            )
        ],
        policy_number="NTL-510",
    )
    payload = COIService.build_generation_payload(
        policy, overrides={"coi_type": "Certificate Holder"}
    )
    widgets = _generate_unflattened_widgets(payload, _holder())
    _assert_ntl_in_auto_row(
        widgets,
        label="Non-Trucking Liability",
        csl="$1,000,000",
        policy_number="NTL-510",
        addl="N",
    )


def test_acord_25_ntl_with_cargo_keeps_cargo_on_the_other_policy_row():
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            )
        ],
        policy_number="NTL-600",
    )
    payload = {
        **COIService.build_generation_payload(policy, overrides={"coi_type": "Additional Insured"}),
        "has_cargo": True,
        "cargo_limit": "100000",
        "cargo_deductible": "1000",
    }
    widgets = _generate_unflattened_widgets(payload, _holder())

    _assert_ntl_in_auto_row(
        widgets, label="Non-Trucking Liability", csl="$1,000,000", policy_number="NTL-600"
    )
    assert widgets["other_letter"] == "A"
    assert widgets["other_box"] == "Motor Truck Cargo"
    assert "$100,000 Cargo" in widgets["other_limit"]
    assert "Non-Trucking" not in widgets.get("description", "")


def test_acord_25_ntl_plus_physical_damage_standard_and_lienholder_cois():
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            ),
            _orm_coverage(
                coverage_code="COMP",
                family=CoverageFamily.PHYSICAL_DAMAGE,
                deductible=1_000,
            ),
            _orm_coverage(
                coverage_code="COLL",
                family=CoverageFamily.PHYSICAL_DAMAGE,
                deductible=2_500,
            ),
        ],
        policy_number="NTL-PD-200",
    )

    # Standard (Additional Insured) COI: NTL in the auto row, Other Policy row unused.
    std_payload = COIService.build_generation_payload(
        policy, overrides={"coi_type": "Additional Insured"}
    )
    std_widgets = _generate_unflattened_widgets(std_payload, _holder())
    _assert_ntl_in_auto_row(
        std_widgets,
        label="Non-Trucking Liability",
        csl="$1,000,000",
        policy_number="NTL-PD-200",
    )
    assert std_widgets.get("other_letter", "") == ""
    assert std_widgets.get("other_box", "") == ""

    # Lienholder COI: NTL still in the auto row, Comp/Coll keeps the Other Policy row,
    # and nothing about NTL is pushed into Remarks.
    lh_payload = COIService.build_generation_payload(policy, overrides={"coi_type": "Lienholder"})
    lh_widgets = _generate_unflattened_widgets(lh_payload, _holder())
    _assert_ntl_in_auto_row(
        lh_widgets,
        label="Non-Trucking Liability",
        csl="$1,000,000",
        policy_number="NTL-PD-200",
    )
    assert lh_widgets["other_letter"] == "A"
    assert lh_widgets["other_box"] == "Comprehensive / Collision"
    assert "Comp Ded: $1,000" in lh_widgets["other_limit"]
    assert "Coll Ded: $2,500" in lh_widgets["other_limit"]
    assert "Non-Trucking" not in lh_widgets.get("description", "")


def test_acord_25_ntl_with_primary_auto_liability_goes_to_remarks():
    """If the certificate also shows primary Auto Liability, that row keeps it."""
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            )
        ],
        policy_number="NTL-800",
    )
    payload = {
        **COIService.build_generation_payload(policy, overrides={"coi_type": "Additional Insured"}),
        "has_auto_liability": True,
        "liability_limit": "2000000",
    }
    widgets = _generate_unflattened_widgets(payload, _holder())

    assert widgets["auto_csl"] == "$2,000,000"
    assert widgets.get("auto_other_name", "") == ""
    assert widgets.get("auto_other_tick", "") in ("", "Off")
    assert widgets.get("other_box", "") == ""
    assert "Non-Trucking Liability: $1,000,000 CSL" in widgets["description"]
    assert "Policy #NTL-800" in widgets["description"]


def test_coi_validation_and_query_defaults_respect_ntl_only_policy():
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            )
        ]
    )
    payload = COIService.build_generation_payload(policy)
    errors, warnings = validate_coi_generation(payload, _holder(), "Additional Insured", [])
    assert errors == []
    assert "No coverage sections are selected." not in warnings

    # NTL without a limit blocks the certificate; no limit is ever invented.
    missing_limit_payload = {**payload, "non_trucking_liability_limit": ""}
    err2, _warn2 = validate_coi_generation(
        missing_limit_payload, _holder(), "Additional Insured", []
    )
    assert NTL_MISSING_LIMIT_ERROR in err2

    # Compose defaults must keep Primary Auto Liability unchecked even if ORM has_auto_liability=True.
    query_service = CoiQueryService(session=None)
    defaults = query_service.compose_defaults(policy, coi_type="Additional Insured")
    assert defaults.has_auto_liability is False
    assert defaults.extracted_has_auto_liability is False
    assert defaults.liability_limit == ""

    # Coverage overrides leave policy-derived NTL intact unless explicitly overridden.
    passthrough = apply_coi_coverage_overrides(
        coi_type="Additional Insured",
        coverage=CoiCoverageFormInput(has_auto_liability=False),
    )
    assert "has_non_trucking_liability" not in passthrough

    explicit = apply_coi_coverage_overrides(
        coi_type="Additional Insured",
        coverage=CoiCoverageFormInput(
            has_auto_liability=False,
            has_non_trucking_liability=True,
            non_trucking_liability_limit="$1,000,000 CSL",
            non_trucking_liability_label="Bobtail Liability",
        ),
    )
    assert explicit["has_non_trucking_liability"] is True
    assert explicit["non_trucking_liability_limit"] == "$1,000,000 CSL"
    assert explicit["non_trucking_liability_label"] == "Bobtail Liability"


def test_missing_ntl_limit_blocks_the_certificate():
    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            )
        ],
        policy_number="NTL-700",
    )
    payload = COIService.build_generation_payload(
        policy, overrides={"coi_type": "Additional Insured"}
    )

    # A valid NTL row validates cleanly.
    errors, _warnings = validate_coi_generation(payload, _holder(), "Additional Insured", [])
    assert errors == []

    # Without a limit, NTL is a blocking error, not a warning.
    for blank in ("", None, "N/A"):
        missing = {**payload, "non_trucking_liability_limit": blank}
        errors, warnings = validate_coi_generation(missing, _holder(), "Additional Insured", [])
        assert NTL_MISSING_LIMIT_ERROR in errors
        assert not any("Non-Trucking" in message for message in warnings)
        assert "NTL-700" not in " ".join(errors)

    bobtail = {
        **payload,
        "non_trucking_liability_limit": "",
        "non_trucking_liability_label": "Bobtail Liability",
    }
    errors, _ = validate_coi_generation(bobtail, _holder(), "Additional Insured", [])
    assert errors == [
        "Bobtail Liability is on the policy but has no limit. "
        "Add the limit to the policy before issuing a certificate."
    ]

    # Other missing limits keep blocking generation.
    cargo_missing = {**payload, "has_cargo": True, "cargo_limit": ""}
    errors, _ = validate_coi_generation(cargo_missing, _holder(), "Additional Insured", [])
    assert "Motor Truck Cargo is selected but cargo limit is missing." in errors


@pytest.mark.parametrize("label", ["Non-Trucking Liability", "Bobtail Liability"])
def test_flattened_certificate_fits_the_ntl_name_on_the_auto_other_line(label):
    import fitz

    policy = _orm_policy(
        [
            _orm_coverage(
                coverage_code="NTL",
                family=CoverageFamily.NON_TRUCKING_LIABILITY,
                combined_single_limit=1_000_000,
            )
        ],
        policy_number="NTL-900",
    )
    payload = {
        **COIService.build_generation_payload(policy, overrides={"coi_type": "Additional Insured"}),
        "non_trucking_liability_label": label,
    }
    pdf_bytes = COIGenerator(template_path="data/COI Example.pdf").generate_coi(payload, _holder())

    doc = fitz.open("pdf", pdf_bytes)
    try:
        page = doc[0]
        assert not list(page.widgets()), "the certificate should be flattened"
        hits = page.search_for(label, clip=fitz.Rect(53, 432, 102, 444))
    finally:
        doc.close()
    # The name sits whole inside the auto section's "Other" line (x 54-101 on the form).
    assert len(hits) == 1
    assert hits[0].x0 >= 53 and hits[0].x1 <= 102
