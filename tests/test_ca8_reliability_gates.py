"""Provider-free regression tests for CA-8 reliability and silent-PASS fixes.

Covers CA-7 synthetic scenarios (C1, C2A, C2B, C2C, C3, C4, C5, C6) and core
library/evaluation hardening without calling any live AI provider.
"""

from __future__ import annotations

import io
import json
import threading
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pypdf import PdfWriter

from modules.extraction.evaluation.privacy import _public_m07_gate
from modules.extraction.evaluation.report import _quality_gate
from policyextract import Extractor
from policyextract.hooks import FileResultCache
from policyextract.model.from_payload import content_from_normalized_payload
from policyextract.pipeline.coverage_signal_audit import audit_coverage_signal_gaps
from policyextract.pipeline.extraction_evidence import evaluate_field_grounding
from policyextract.pipeline.extraction_postprocess import detect_additional_policies
from policyextract.pipeline.extraction_response import normalize_coi_result
from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from policyextract.products.commercial_auto.validators import validate_commercial_auto
from policyextract.products.commercial_auto.verification import (
    eligible_verification_targets,
    parse_and_apply_targeted_verification,
)
from policyextract.products.personal_auto.schema import PERSONAL_AUTO_POLICY_SCHEMA
from policyextract.products.personal_auto.validators import validate_personal_auto
from policyextract.providers.base import StructuredGenerationRequest
from policyextract.providers.gemini import GeminiProvider
from policyextract.routing import (
    infer_document_type_hint,
    infer_policy_type_hint,
    resolve_routing,
    routing_needs_llm_classifier,
)
from policyextract.testing import ReplayProvider, build_text_pdf
from policyextract.validation.result import (
    derive_system_review_disposition,
    derive_system_review_from_payload,
    is_known_validation_code,
)

# Valid synthetic 17-char ISO 3779 VIN (check digit '9' at index 8).
_VALID_VIN = "1FTFW1ET9DFC10312"
# Same synthetic VIN with intentionally wrong check digit ('5' instead of '9').
_BAD_CHECK_DIGIT_VIN = "1FTFW1ET5DFC10312"
# Synthetic repeating 17-char VIN (passes check digit math, fails repeating check).
_SYNTHETIC_REPEATING_VIN = "11111111111111111"


def _blank_scanned_pdf() -> bytes:
    """Create a valid 1-page PDF with no extractable text layer."""
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _StubProcessor:
    def __init__(self, text: str):
        self._text = text

    def early_page_text(self) -> str:
        return self._text

    def early_page_text_lower(self) -> str:
        return self._text.lower()


def _base_ca_payload(
    *,
    carrier_name: str | None = "Northwind Mutual",
    policy_number: str = "CA-SYNTH-1001",
    insured_name: str = "Synthetic Fleet LLC",
    premium: str | None = "$4,800",
    coverages: list[dict] | None = None,
    vehicles: list[dict] | None = None,
    additional_policies: list[dict] | None = None,
) -> dict:
    payload: dict = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "confidence": "high",
            "signals": ["text_hint"],
        },
        "policy": {
            "carrier_name": carrier_name,
            "carrier_name_confidence": "high",
            "underwriter_name": None,
            "underwriter_name_confidence": "low",
            "naic_number": "24260",
            "policy_number": policy_number,
            "policy_number_confidence": "high",
            "effective_date": "2026-01-01",
            "effective_date_confidence": "high",
            "expiration_date": "2027-01-01",
            "expiration_date_confidence": "high",
            "insured_name": insured_name,
            "insured_name_confidence": "high",
            "premium": premium,
            "premium_confidence": "high",
            "liability_limit": None,
            "liability_limit_confidence": "high",
            "cargo_limit": None,
            "cargo_limit_confidence": "low",
        },
        "compliance": {},
        "coverages": (
            coverages
            if coverages is not None
            else [
                {
                    "coverage_code": "AUTO_LIAB_CSL",
                    "display_name": "Auto Liability CSL",
                    "family": "auto_liability",
                    "limit_structure": "csl",
                    "limits": {"combined_single_limit": 1000000},
                    "deductible": None,
                    "vehicle_vin": None,
                }
            ]
        ),
        "vehicles": (
            vehicles
            if vehicles is not None
            else [
                {
                    "year": 2023,
                    "make": "FORD",
                    "model": "F-150",
                    "vin": _VALID_VIN,
                    "type": "Pickup",
                }
            ]
        ),
        "drivers": [],
    }
    if additional_policies is not None:
        payload["additional_policies"] = additional_policies
    return payload


def _finding_codes(result) -> set[str]:
    return {finding.code for finding in result.findings}


# --- Item 1: Silent-PASS Gates (P0-1) -------------------------------------------------


def test_new_validation_codes_are_registered_and_pii_free():
    expected_codes = (
        "MISSING_CARRIER_NAME",
        "EMPTY_COVERAGES",
        "VIN_CHECK_DIGIT_MISMATCH",
        "SYNTHETIC_VIN",
        "INVALID_LIMIT_ORDER",
        "UNGROUNDED_CRITICAL_FIELD",
        "COVERAGE_SIGNAL_OMISSION",
        "PREMIUM_ANOMALY",
        "SCANNED_DOCUMENT_UNGROUNDED",
    )
    for code in expected_codes:
        assert is_known_validation_code(code), f"{code} must be registered"


def test_c2a_ca_missing_carrier_empty_coverages_and_signal_omission_review():
    pdf = build_text_pdf(
        [
            "Commercial Auto Policy Declarations",
            "Policy Number CA-SYNTH-2001",
            "Named Insured Synthetic Logistics LLC",
            "Effective Date 01/01/2026 Expiration Date 01/01/2027",
            "Commercial Auto Liability Combined Single Limit $1,000,000",
            "Uninsured Motorist Coverage $100,000",
        ]
    )
    raw = _base_ca_payload(
        carrier_name=None,
        policy_number="CA-SYNTH-2001",
        insured_name="Synthetic Logistics LLC",
        coverages=[],
        vehicles=[],
    )
    provider = ReplayProvider({"universal_one_shot": [json.dumps(raw)]})
    result = Extractor(provider).extract(pdf)

    codes = _finding_codes(result)
    assert result.disposition == "REVIEW"
    assert "MISSING_CARRIER_NAME" in codes
    assert "EMPTY_COVERAGES" in codes
    assert "COVERAGE_SIGNAL_OMISSION" in codes


def test_c2b_ungrounded_critical_fields_bad_vin_synthetic_vin_and_premium_anomaly_review():
    pdf = build_text_pdf(
        [
            "Commercial Auto Policy Declarations",
            "Policy Number REAL-POLICY-9999",
            "Named Insured Real Transport Corp",
            "Effective Date 01/01/2026 Expiration Date 01/01/2027",
            "Auto Liability CSL $1,000,000",
            "Annual Premium $4,500",
        ]
    )
    raw = _base_ca_payload(
        policy_number="HALLUCINATED-0001",
        insured_name="Fabricated Entity Inc",
        premium="$1,000,000",
        vehicles=[
            {"year": 2023, "make": "FORD", "model": "F-150", "vin": _BAD_CHECK_DIGIT_VIN},
            {"year": 2022, "make": "FORD", "model": "F-250", "vin": _SYNTHETIC_REPEATING_VIN},
        ],
    )
    # Also supply an unchanged verifier response because VIN_CHECK_DIGIT_MISMATCH
    # is eligible for one targeted verification pass in Commercial Auto.
    provider = ReplayProvider(
        {
            "universal_one_shot": [json.dumps(raw)],
            "targeted_verification": [
                json.dumps(
                    [
                        {
                            "target_id": "target-0",
                            "resolution": "UNCHANGED",
                            "document_value": None,
                            "page_number": 1,
                        }
                    ]
                )
            ],
        }
    )
    result = Extractor(provider).extract(pdf)

    codes = _finding_codes(result)
    assert result.disposition == "REVIEW"
    assert "UNGROUNDED_CRITICAL_FIELD" in codes
    assert "VIN_CHECK_DIGIT_MISMATCH" in codes
    assert "SYNTHETIC_VIN" in codes
    assert "PREMIUM_ANOMALY" in codes
    # Targeted verification was invoked at most once for the bad check-digit VIN.
    verifier_calls = [
        req for req in provider.requests if req.request_type == "targeted_verification"
    ]
    assert len(verifier_calls) == 1
    # Messages never leak source PII values.
    serialized = json.dumps([f.to_dict() for f in result.findings])
    assert "HALLUCINATED-0001" not in serialized
    assert "Fabricated Entity Inc" not in serialized
    assert _BAD_CHECK_DIGIT_VIN not in serialized
    assert _SYNTHETIC_REPEATING_VIN not in serialized


def test_vin_check_digit_mismatch_skips_pre_1981_and_short_vins():
    payload = _base_ca_payload(
        vehicles=[
            {"year": 1978, "make": "FORD", "model": "F-100", "vin": _BAD_CHECK_DIGIT_VIN},
            {"year": 1975, "make": "CHEVY", "model": "C10", "vin": "CLASSIC12345"},
        ]
    )
    ca_val = validate_commercial_auto(payload)
    pa_val = validate_personal_auto(payload)

    assert "VIN_CHECK_DIGIT_MISMATCH" not in _finding_codes(ca_val)
    assert "VIN_CHECK_DIGIT_MISMATCH" not in _finding_codes(pa_val)
    # Short VIN still produces INVALID_VIN (WARNING on PA pre-1981, ERROR on CA).
    assert "INVALID_VIN" in _finding_codes(ca_val)
    assert "INVALID_VIN" in _finding_codes(pa_val)


def test_targeted_verifier_accepts_and_corrects_vin_check_digit_mismatch():
    payload = _base_ca_payload(
        vehicles=[
            {"year": 2023, "make": "FORD", "model": "F-150", "vin": _BAD_CHECK_DIGIT_VIN},
        ],
        coverages=[
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
                "deductible": None,
                "vehicle_vin": None,
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": _BAD_CHECK_DIGIT_VIN,
            },
        ],
    )
    initial = validate_commercial_auto(payload)
    targets = eligible_verification_targets(payload, initial)

    assert len(targets) == 1
    assert targets[0].code == "VIN_CHECK_DIGIT_MISMATCH"
    assert targets[0].field_path == "vehicles[0].vin"

    # A correction with another bad check digit must be rejected.
    bad_apply = parse_and_apply_targeted_verification(
        json.dumps(
            [
                {
                    "target_id": "target-0",
                    "resolution": "CORRECTED",
                    "document_value": "1FTFW1ET2DFC10312",
                    "page_number": 1,
                }
            ]
        ),
        payload,
        targets,
        page_count=1,
    )
    assert bad_apply.accepted is False

    # A valid check-digit correction updates the vehicle VIN and linked coverage VIN.
    good_apply = parse_and_apply_targeted_verification(
        json.dumps(
            [
                {
                    "target_id": "target-0",
                    "resolution": "CORRECTED",
                    "document_value": _VALID_VIN,
                    "page_number": 1,
                }
            ]
        ),
        payload,
        targets,
        page_count=1,
    )
    assert good_apply.accepted is True
    assert good_apply.payload["vehicles"][0]["vin"] == _VALID_VIN
    assert good_apply.payload["coverages"][1]["vehicle_vin"] == _VALID_VIN
    revalidated = validate_commercial_auto(good_apply.payload)
    assert revalidated.findings == ()


def test_c2c_invalid_limit_order_split_bi_and_gl_aggregate():
    # Split BI: per_person (500k) > per_accident (250k)
    bi_payload = _base_ca_payload(
        coverages=[
            {
                "coverage_code": "AUTO_LIAB_BI",
                "family": "auto_liability",
                "limit_structure": "split",
                "limits": {"per_person": 500000, "per_accident": 250000},
                "deductible": None,
                "vehicle_vin": None,
            }
        ]
    )
    bi_val = validate_commercial_auto(bi_payload)
    assert "INVALID_LIMIT_ORDER" in _finding_codes(bi_val)
    assert (
        derive_system_review_from_payload(
            {"extractable": True, "validation": bi_val.as_dict()}
        ).disposition
        == "REVIEW"
    )

    # GL Aggregate (500k) < GL Occurrence (2M)
    gl_payload = _base_ca_payload(
        coverages=[
            {
                "coverage_code": "GL_OCCURRENCE",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 2000000},
                "deductible": None,
                "vehicle_vin": None,
            },
            {
                "coverage_code": "GL_AGGREGATE",
                "family": "general_liability",
                "limit_structure": "aggregate",
                "limits": {"aggregate": 500000},
                "deductible": None,
                "vehicle_vin": None,
            },
        ]
    )
    gl_val = validate_commercial_auto(gl_payload)
    assert "INVALID_LIMIT_ORDER" in _finding_codes(gl_val)

    # Valid ordering must NOT trigger INVALID_LIMIT_ORDER.
    valid_bi = _base_ca_payload(
        coverages=[
            {
                "coverage_code": "AUTO_LIAB_BI",
                "family": "auto_liability",
                "limit_structure": "split",
                "limits": {"per_person": 250000, "per_accident": 500000},
                "deductible": None,
                "vehicle_vin": None,
            }
        ]
    )
    assert "INVALID_LIMIT_ORDER" not in _finding_codes(validate_commercial_auto(valid_bi))


def test_coverage_signal_audit_avoids_false_positives_on_um_bi_and_declined_lines():
    # UM_BI with numeric limits satisfies non-statutory non-CSL UM_CSL signal and
    # "Uninsured Motorist Bodily Injury" does not falsely require AUTO_LIAB_BI.
    signals = [
        {
            "signal_id": "um_csl:0:0",
            "expected_codes": ["UM_CSL"],
            "label": "UM_CSL",
            "matched_text": "Uninsured Motorist Bodily Injury 100,000 / 300,000",
            "page_index": 0,
            "confidence": "medium",
            "requires_limit": True,
        },
        {
            "signal_id": "auto_liab_bi:0:1",
            "expected_codes": ["AUTO_LIAB_BI"],
            "label": "AUTO_LIAB_BI",
            "matched_text": "Uninsured Motorist Bodily Injury 100,000 / 300,000",
            "page_index": 0,
            "confidence": "medium",
            "requires_limit": True,
        },
        {
            "signal_id": "comp:0:2",
            "expected_codes": ["COMP"],
            "label": "COMP",
            "matched_text": "Comprehensive - Not Covered / Rejected",
            "page_index": 0,
            "confidence": "medium",
            "requires_limit": False,
        },
    ]
    coverages = [
        {
            "coverage_code": "UM_BI",
            "limits": {"per_person": 100000, "per_accident": 300000},
            "deductible": None,
        }
    ]
    assert audit_coverage_signal_gaps(signals, coverages) == []


def test_field_grounding_matches_ordinal_dates():
    class _SinglePageProcessor:
        def get_page_count(self):
            return 1

        def extract_text(self, indices):
            return (
                "Commercial Auto Policy Declarations "
                "Policy Number CA-ORD-100 "
                "Named Insured Synthetic Fleet LLC "
                "Effective January 1st, 2026 to January 1st, 2027"
            )

    grounding = evaluate_field_grounding(
        _SinglePageProcessor(),
        {
            "policy": {
                "policy_number": "CA-ORD-100",
                "insured_name": "Synthetic Fleet LLC",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
            }
        },
    )
    by_field = {entry["field"]: entry["status"] for entry in grounding["fields"]}
    assert by_field["effective_date"] == "found"
    assert by_field["expiration_date"] == "found"


# --- Item 2: Scanned PDF + Pinned product (P0-3) -------------------------------------


def test_c3_scanned_pdf_with_pinned_product_runs_classifier_and_flags_ungrounded():
    scanned_pdf = _blank_scanned_pdf()
    raw_dec = _base_ca_payload(
        policy_number="CA-SCAN-3001",
        insured_name="Scanned Carrier Fleet LLC",
    )

    # 1. Scanned quote with pinned product MUST call classifier and stop as non-extractable.
    quote_provider = ReplayProvider(
        {
            "classification": [
                json.dumps(
                    {
                        "document_type": "quote",
                        "policy_type": "commercial_auto",
                        "confidence": "high",
                        "signals": ["visual_quote_header"],
                    }
                )
            ]
        }
    )
    quote_result = Extractor(quote_provider).extract(scanned_pdf, product="commercial_auto")
    assert [req.request_type for req in quote_provider.requests] == ["classification"]
    assert quote_result.extractable is False
    assert quote_result.routing.document_type == "quote"

    # 2. Scanned declarations with pinned product MUST call classifier and return REVIEW
    #    with SCANNED_DOCUMENT_UNGROUNDED (never silent PASS).
    dec_provider = ReplayProvider(
        {
            "classification": [
                json.dumps(
                    {
                        "document_type": "declarations_page",
                        "policy_type": "commercial_auto",
                        "confidence": "high",
                        "signals": ["visual_declarations"],
                    }
                )
            ],
            "universal_one_shot": [json.dumps(raw_dec)],
        }
    )
    dec_result = Extractor(dec_provider).extract(scanned_pdf, product="commercial_auto")
    assert [req.request_type for req in dec_provider.requests] == [
        "classification",
        "universal_one_shot",
    ]
    assert dec_result.disposition == "REVIEW"
    assert "SCANNED_DOCUMENT_UNGROUNDED" in _finding_codes(dec_result)
    assert "UNGROUNDED_CRITICAL_FIELD" not in _finding_codes(dec_result)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Commercial Auto Endorsement issued 2026-03-01", "UNGROUNDED_CRITICAL_FIELD"),
        ("x", "SCANNED_DOCUMENT_UNGROUNDED"),
        ("1234567890123456789", "SCANNED_DOCUMENT_UNGROUNDED"),
    ],
)
def test_endorsement_grounding_requires_native_evidence(text, reason):
    endorsement = {
        "parent_policy_number": "CA-ABSENT-532",
        "effective_date": "2026-03-01",
        "endorsement_type": "vehicle_add",
        "changes_summary": "Adds unit",
    }
    provider = ReplayProvider({"endorsement_summary": [json.dumps(endorsement)]})
    result = Extractor(provider).extract(
        build_text_pdf([text]), product="commercial_auto", document_type="endorsement"
    )
    assert result.disposition == "REVIEW"
    assert reason in _finding_codes(result)
    grounding = result.payload["extraction_audit"]["field_grounding"]
    assert grounding["text_available"] == (reason == "UNGROUNDED_CRITICAL_FIELD")
    if grounding["text_available"]:
        assert any(
            entry["field"] == "endorsement.parent_policy_number" and entry["status"] == "not_found"
            for entry in grounding["fields"]
        )


def test_pinned_product_with_native_declarations_hint_preserves_one_call_path():
    assert routing_needs_llm_classifier("commercial_auto", None, None, None) is True
    assert routing_needs_llm_classifier("commercial_auto", "declarations_page", None, None) is False
    assert routing_needs_llm_classifier("commercial_auto", None, None, "declarations_page") is False


# --- Item 3: Multi-policy COI & Full-policy Schema (P0-4) ----------------------------


def test_c5_multi_policy_coi_isolates_primary_policy_and_flags_review():
    raw_coi = {
        "classification": {
            "document_type": "certificate_of_insurance",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        "insured": {"name": "Multi Line Insured LLC"},
        "certificate_holder": {"name": "Cert Holder Inc"},
        "producer": {"name": "Agency Producer"},
        "policies": [
            {
                "policy_type": "commercial_auto",
                "carrier_name": "Auto Carrier A",
                "underwriter_name": None,
                "naic_number": "24260",
                "policy_number": "CA-111111",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "limits": {"liability_limit": "$1,000,000"},
            },
            {
                "policy_type": "general_liability",
                "carrier_name": "GL Carrier B",
                "underwriter_name": "GL Legal Underwriter Co",
                "naic_number": "12345",
                "policy_number": "GL-222222",
                "effective_date": "2026-02-01",
                "expiration_date": "2027-02-01",
                "limits": {"general_liability_limit": "$2,000,000"},
            },
        ],
        "coverages": [],
    }
    normalized = normalize_coi_result(raw_coi, {"policy_type": "commercial_auto"})

    # Policy summary reflects row 0 ONLY; never mixes underwriter or GL limits from row 1.
    assert normalized["policy"]["policy_number"] == "CA-111111"
    assert normalized["policy"]["carrier_name"] == "Auto Carrier A"
    assert normalized["policy"]["underwriter_name"] is None
    assert normalized["policy"]["general_liability_limit"] is None
    assert normalized["policy"]["liability_limit"] == "$1,000,000"
    assert normalized["policy"]["has_auto_liability"] is True
    assert normalized["policy"]["has_general_liability"] is False
    # Full multi-policy rows stay intact under coi_summary.policies.
    assert len(normalized["coi_summary"]["policies"]) == 2

    # End-to-end COI validation must emit MULTIPLE_POLICIES_DETECTED (never silent PASS).
    pdf = build_text_pdf(
        [
            "ACORD 25 Certificate of Liability Insurance",
            "Certificate Holder Cert Holder Inc",
            "Commercial Auto Policy Number CA-111111",
            "General Liability Policy Number GL-222222",
            "Insured Multi Line Insured LLC",
        ]
    )
    provider = ReplayProvider({"coi_summary": [json.dumps(raw_coi)]})
    result = Extractor(provider).extract(pdf)
    assert result.disposition == "REVIEW"
    assert "MULTIPLE_POLICIES_DETECTED" in _finding_codes(result)


def test_c5_full_policy_schemas_expose_additional_policies_and_trigger_review():
    assert "additional_policies" in COMMERCIAL_AUTO_FULL_POLICY_SCHEMA["properties"]
    assert "additional_policies" in PERSONAL_AUTO_POLICY_SCHEMA["properties"]
    assert "additional_policies" not in COMMERCIAL_AUTO_FULL_POLICY_SCHEMA["required"]
    assert "additional_policies" not in PERSONAL_AUTO_POLICY_SCHEMA["required"]
    # Product schemas do not share a mutable dict reference.
    assert (
        COMMERCIAL_AUTO_FULL_POLICY_SCHEMA["properties"]["additional_policies"]
        is not PERSONAL_AUTO_POLICY_SCHEMA["properties"]["additional_policies"]
    )

    raw = _base_ca_payload(
        policy_number="CA-MAIN-5001",
        insured_name="Multi Policy Fleet LLC",
        additional_policies=[
            {
                "policy_number": "GL-EXTRA-5002",
                "policy_type": "general_liability",
                "carrier_name": "Northwind Mutual",
            }
        ],
    )
    assert detect_additional_policies(raw) == {
        "sources": ["additional_policies"],
        "additional_count": 1,
    }

    pdf = build_text_pdf(
        [
            "Commercial Auto Policy Declarations",
            "Policy Number CA-MAIN-5001",
            "Named Insured Multi Policy Fleet LLC",
            "Auto Liability Combined Single Limit $1,000,000",
        ]
    )
    provider = ReplayProvider({"universal_one_shot": [json.dumps(raw)]})
    result = Extractor(provider).extract(pdf)
    assert result.disposition == "REVIEW"
    assert "MULTIPLE_POLICIES_DETECTED" in _finding_codes(result)


# --- Item 4: Routing Hijacks & Cache-Hit Consistency (P1-1, P1-2) --------------------


def test_c1_iso_cgl_declarations_recognized_by_doc_type_hint_single_call():
    text = (
        "COMMERCIAL GENERAL LIABILITY DECLARATIONS\n"
        "Policy Number CGL-1001\n"
        "Named Insured Acme Contracting LLC\n"
        "Commercial General Liability Coverage Form"
    )
    proc = _StubProcessor(text)
    assert infer_document_type_hint(proc) == "declarations_page"
    assert infer_policy_type_hint(proc) == "general_liability"

    decision = resolve_routing(
        processor=proc,
        user_policy_type=None,
        classify_fn=lambda: pytest.fail("ISO CGL declarations should skip LLM classifier"),
    )
    assert decision.skip_reason == "text_hints"
    assert decision.classification["document_type"] == "declarations_page"
    assert decision.scoped_policy_type == "general_liability"


def test_c4_umbrella_and_application_routing_hijacks_fixed():
    # Personal Auto mentioning "Umbrella discount" routes to personal_auto.
    pa_text = (
        "Automobile Policy Declarations\n"
        "Coverage for Your Car\n"
        "Discounts Applied: Multi-Car, Umbrella discount\n"
    )
    assert infer_policy_type_hint(_StubProcessor(pa_text)) == "personal_auto"

    # Business Auto Declarations mentioning "Underlying policy for Umbrella" routes to commercial_auto.
    ba_text = (
        "Business Auto Declarations\n"
        "Item Two Schedule of Coverages and Covered Autos\n"
        "Note: Underlying policy for Umbrella\n"
    )
    assert infer_policy_type_hint(_StubProcessor(ba_text)) == "commercial_auto"

    # Genuine Umbrella declarations still route to umbrella.
    umb_text = "Commercial Umbrella Policy Declarations\nUmbrella Liability Limit $5,000,000\n"
    assert infer_policy_type_hint(_StubProcessor(umb_text)) == "umbrella"

    # Generic word "application" inside declarations prose does NOT break declarations_page hint.
    dec_text = (
        "Commercial Auto Policy Declarations\n"
        "For application of deductible see endorsement CA 01 12.\n"
    )
    assert infer_document_type_hint(_StubProcessor(dec_text)) == "declarations_page"

    # Explicit insurance application still detected as application.
    app_text = "Insurance Application\nApplicant Signature: _____________\n"
    assert infer_document_type_hint(_StubProcessor(app_text)) == "application"


def test_c6_cache_hit_preserves_unscoped_review_disposition_without_flipping_to_pass(tmp_path):
    pdf = build_text_pdf(
        [
            "Policy Number CA-CACHE-6001",
            "Named Insured Cache Consistency LLC",
            "Effective Date 01/01/2026 Expiration Date 01/01/2027",
            "Auto Liability Combined Single Limit $1,000,000",
        ]
    )
    raw_dec = _base_ca_payload(
        policy_number="CA-CACHE-6001",
        insured_name="Cache Consistency LLC",
    )
    cache = FileResultCache(tmp_path / "cache")

    live_provider = ReplayProvider(
        {
            "classification": [
                json.dumps(
                    {
                        "document_type": "declarations_page",
                        "policy_type": "unknown",
                        "confidence": "low",
                        "signals": ["ambiguous"],
                    }
                )
            ],
            "universal_one_shot": [json.dumps(raw_dec)],
        }
    )
    live_result = Extractor(live_provider, cache=cache).extract(pdf)
    live_review = derive_system_review_from_payload(live_result.payload)
    assert live_result.disposition == "REVIEW"
    assert "VALIDATION_METADATA_UNAVAILABLE" in live_review.reason_codes

    # Second run served from cache MUST preserve exact disposition and reason codes.
    cache_provider = ReplayProvider({})
    cached_result = Extractor(cache_provider, cache=cache).extract(pdf)
    cached_review = derive_system_review_from_payload(cached_result.payload)
    assert cached_result.usage.provider_calls == 0
    assert cache_provider.requests == []
    assert cached_result.disposition == live_result.disposition == "REVIEW"
    assert cached_review.reason_codes == live_review.reason_codes
    assert [f.to_dict() for f in cached_result.findings] == [
        f.to_dict() for f in live_result.findings
    ]


# --- Item 5: Core Bugs & Evaluation Gate (P1-5, P0-6) --------------------------------


def test_c6_canonical_vehicle_reads_type_and_vehicle_type():
    content = content_from_normalized_payload(
        {
            "policy": {"policy_number": "CA-VEH-1"},
            "vehicles": [
                {"year": 2023, "make": "FREIGHTLINER", "type": "Tractor", "vin": _VALID_VIN},
                {"year": 2022, "make": "FORD", "vehicle_type": "Pickup", "type": "Other"},
                {"year": 2021, "make": "GREAT DANE", "vehicle_type": None, "type": "Trailer"},
            ],
        }
    )
    assert content.vehicles[0].vehicle_type == "Tractor"
    assert content.vehicles[1].vehicle_type == "Pickup"
    assert content.vehicles[2].vehicle_type == "Trailer"


def test_file_result_cache_acquires_lock_on_get_put_and_purge_without_deadlock(
    tmp_path, monkeypatch
):
    cache = FileResultCache(tmp_path / "cache")
    lock_events: list[str] = []
    real_lock = cache._lock

    class _RecordingLock:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            lock_events.append("enter")
            return self._inner.__enter__()

        def __exit__(self, exc_type, exc, tb):
            lock_events.append("exit")
            return self._inner.__exit__(exc_type, exc, tb)

    monkeypatch.setattr(cache, "_lock", lambda: _RecordingLock(real_lock()))

    cache.put("k1", {"value": 1})
    assert cache.get("k1") == {"value": 1}
    assert cache.purge_expired() == 0
    assert lock_events == ["enter", "exit", "enter", "exit", "enter", "exit"]

    # Concurrent reads/writes complete cleanly without deadlock or corruption.
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            for j in range(5):
                key = f"t-{idx % 3}"
                cache.put(key, {"worker": idx, "step": j})
                val = cache.get(key)
                assert val is None or isinstance(val, dict)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive()
    assert not errors


def test_gemini_provider_retries_by_correlation_is_bounded(monkeypatch):
    import policyextract.providers.gemini as gemini_mod

    monkeypatch.setattr(gemini_mod, "_MAX_RETRIES_BY_CORRELATION", 3)

    usage_meta = SimpleNamespace(
        prompt_token_count=10,
        cached_content_token_count=0,
        candidates_token_count=5,
        thoughts_token_count=0,
        total_token_count=15,
    )
    fake_response = SimpleNamespace(
        text='{"ok": true}',
        usage_metadata=usage_meta,
        candidates=[SimpleNamespace(finish_reason="STOP")],
        prompt_feedback=None,
        model_version="gemini-test",
        response_id="resp-1",
    )
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = fake_response

    provider = GeminiProvider(client=fake_client)
    assert isinstance(provider._retries_by_correlation, OrderedDict)

    for idx in range(5):
        provider.generate_structured(
            StructuredGenerationRequest(
                model="gemini-test",
                prompt="hi",
                response_schema={"type": "OBJECT", "properties": {}},
                correlation_id=f"corr-{idx}",
            )
        )

    assert len(provider._retries_by_correlation) == 3
    assert list(provider._retries_by_correlation.keys()) == ["corr-2", "corr-3", "corr-4"]


def test_quality_gate_fails_on_silent_critical_errors_and_missed_reviews():
    baseline = {
        "case_count": 5,
        "available_case_count": 5,
        "complete_case_set": True,
        "field_accuracy": 0.9,
        "document_accuracy": 0.8,
        "critical_error_count": 1,
        "warning_count": 0,
        "critical_scalars": {"accuracy": 0.9, "critical_error_count": 1, "warning_count": 0},
        "collections": {"accuracy": 1.0, "critical_error_count": 0, "warning_count": 0},
        "coverage": {"precision": 1.0, "recall": 1.0},
        "correction_burden": {
            "mismatch_count": 1,
            "critical_mismatch_count": 1,
            "warning_mismatch_count": 0,
            "documents_with_mismatch": 1,
            "mismatches_per_document": 0.2,
        },
        "silent_critical_error_count": 0,
        "expected_dispositions": {"labelled_count": 2, "match_count": 2, "missed_review_count": 0},
    }

    clean = _quality_gate(dict(baseline), baseline)
    assert clean["passed"] is True
    assert clean["regressions"] == []

    silent_bad = dict(baseline, silent_critical_error_count=1)
    silent_gate = _quality_gate(silent_bad, baseline)
    assert silent_gate["passed"] is False
    assert "silent_critical_error_count" in silent_gate["regressions"]

    missed_bad = dict(
        baseline,
        expected_dispositions={"labelled_count": 2, "match_count": 1, "missed_review_count": 1},
    )
    missed_gate = _quality_gate(missed_bad, baseline)
    assert missed_gate["passed"] is False
    assert "expected_dispositions.missed_review_count" in missed_gate["regressions"]

    # Public M07 gate projection retains both regression tokens cleanly without dropping them.
    public = _public_m07_gate(
        {
            "cohort": {"manifest_fingerprint": "fp", "case_count": 5},
            "baseline": {},
            "samples": [],
            "latency": {"cold": {}, "warm": {}},
            "quality": {
                "passed": False,
                "regressions": [
                    "silent_critical_error_count",
                    "expected_dispositions.missed_review_count",
                ],
            },
            "decision": {
                "passed": False,
                "reasons": [
                    "quality:silent_critical_error_count",
                    "quality:expected_dispositions.missed_review_count",
                ],
            },
            "provider_cost": {"authorized_cap_usd": 1.0, "aggregate_spent_usd": 0.0},
        }
    )
    assert public["quality"]["regressions"] == [
        "silent_critical_error_count",
        "expected_dispositions.missed_review_count",
    ]
    assert public["decision"]["reasons"] == [
        "quality:silent_critical_error_count",
        "quality:expected_dispositions.missed_review_count",
    ]


def test_coverage_signal_audit_preserves_missing_coverage_when_neighbor_line_is_rejected():
    from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals

    class _MultiLineProcessor:
        def get_page_count(self):
            return 1

        def extract_text(self, indices):
            return (
                "Bodily Injury Liability $1,000,000 (not excluded)\n"
                "Uninsured Motorist: Rejected\n"
                "Collision - Not Covered"
            )

    signals = collect_coverage_text_signals(_MultiLineProcessor(), "commercial_auto")
    warnings = audit_coverage_signal_gaps(signals, coverages=[])
    codes = {code for item in warnings for code in item.get("expected_codes") or []}
    assert "AUTO_LIAB_BI" in codes
    assert "UM_CSL" not in codes
    assert "COLL" not in codes


def test_targeted_verification_normalizes_vin_and_never_remaps_onto_duplicate_vehicle():
    other_vin = "1HGCM82633A004352"
    payload = _base_ca_payload(
        vehicles=[
            {"vin": _BAD_CHECK_DIGIT_VIN, "year": 2022, "make": "Ford", "model": "F-150"},
            {"vin": other_vin, "year": 2021, "make": "Honda", "model": "Accord"},
        ],
        coverages=[
            {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1000000}},
            {
                "coverage_code": "COMP",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": _BAD_CHECK_DIGIT_VIN,
            },
        ],
    )
    initial = validate_commercial_auto(payload)
    vin_targets = tuple(
        target
        for target in eligible_verification_targets(payload, initial)
        if target.code == "VIN_CHECK_DIGIT_MISMATCH"
    )
    assert len(vin_targets) == 1

    # Lowercase valid correction must be stored in canonical uppercase on both vehicle & coverage.
    lower_apply = parse_and_apply_targeted_verification(
        json.dumps(
            [
                {
                    "target_id": vin_targets[0].target_id,
                    "resolution": "CORRECTED",
                    "document_value": f" {_VALID_VIN.lower()} ",
                    "page_number": 1,
                }
            ]
        ),
        payload,
        vin_targets,
        page_count=1,
    )
    assert lower_apply.accepted is True
    assert lower_apply.payload["vehicles"][0]["vin"] == _VALID_VIN
    assert lower_apply.payload["coverages"][1]["vehicle_vin"] == _VALID_VIN

    # Correction matching another existing vehicle's VIN must NOT reassign vehicle[0]'s coverages.
    dup_apply = parse_and_apply_targeted_verification(
        json.dumps(
            [
                {
                    "target_id": vin_targets[0].target_id,
                    "resolution": "CORRECTED",
                    "document_value": other_vin,
                    "page_number": 1,
                }
            ]
        ),
        payload,
        vin_targets,
        page_count=1,
    )
    assert dup_apply.accepted is True
    assert dup_apply.payload["vehicles"][0]["vin"] == other_vin
    assert dup_apply.payload["coverages"][1]["vehicle_vin"] == _BAD_CHECK_DIGIT_VIN


@pytest.mark.parametrize(
    ("other_vin", "reference", "expected"),
    [
        (None, f" {_VALID_VIN[:-1].lower()} ", _VALID_VIN),
        (None, "OTHER-INVALID", "OTHER-INVALID"),
        (None, "", ""),
        (None, "N/A", "N/A"),
        (_VALID_VIN[:-1].lower(), _VALID_VIN[:-1], _VALID_VIN[:-1]),
        (_VALID_VIN, _VALID_VIN[:-1], _VALID_VIN[:-1]),
    ],
    ids=["unique", "unrelated", "blank", "placeholder", "duplicate-source", "occupied"],
)
def test_invalid_vin_correction_only_relinks_unambiguous_coverage(other_vin, reference, expected):
    payload = _base_ca_payload()
    payload["vehicles"][0]["vin"] = _VALID_VIN[:-1]
    if other_vin:
        payload["vehicles"].append({**payload["vehicles"][0], "vin": other_vin})
    payload["coverages"].append(
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limit_structure": "deductible_only",
            "limits": {},
            "deductible": 500,
            "vehicle_vin": reference,
        }
    )
    targets = [
        target
        for target in eligible_verification_targets(payload, validate_commercial_auto(payload))
        if target.code == "INVALID_VIN"
    ]
    # Correct both duplicate sources in one pass. Neither owns the shared reference.
    corrections = [
        {
            "target_id": target.target_id,
            "resolution": "CORRECTED",
            "document_value": _VALID_VIN
            if target.field_path == "vehicles[0].vin"
            else "1HGCM82633A004352",
            "page_number": 1,
        }
        for target in targets
    ]
    result = parse_and_apply_targeted_verification(
        json.dumps(corrections), payload, targets, page_count=1
    )
    assert result.accepted
    assert result.payload["vehicles"][0]["vin"] == _VALID_VIN
    assert result.payload["coverages"][1]["vehicle_vin"] == expected
    validated = validate_commercial_auto(result.payload)
    if expected == _VALID_VIN:
        assert "BROKEN_VEHICLE_REFERENCE" not in _finding_codes(validated)
        assert derive_system_review_disposition(validated).disposition == "PASS"
    elif expected and expected != "N/A":
        assert "BROKEN_VEHICLE_REFERENCE" in _finding_codes(validated)


def test_duplicate_check_digit_corrections_never_claim_shared_coverage():
    payload = _base_ca_payload(
        vehicles=[{"vin": _BAD_CHECK_DIGIT_VIN, "year": 2022} for _ in range(2)]
    )
    payload["coverages"].append(
        {
            "coverage_code": "COMP",
            "deductible": 500,
            "limits": {},
            "vehicle_vin": _BAD_CHECK_DIGIT_VIN,
        }
    )
    targets = [
        target
        for target in eligible_verification_targets(payload, validate_commercial_auto(payload))
        if target.code == "VIN_CHECK_DIGIT_MISMATCH"
    ]
    assert len(targets) == 2
    response = [
        {
            "target_id": target.target_id,
            "resolution": "CORRECTED",
            "document_value": vin,
            "page_number": 1,
        }
        for target, vin in zip(targets, (_VALID_VIN, "1HGCM82633A004352"), strict=True)
    ]
    result = parse_and_apply_targeted_verification(
        json.dumps(response), payload, targets, page_count=1
    )
    assert result.accepted
    assert result.payload["coverages"][1]["vehicle_vin"] == _BAD_CHECK_DIGIT_VIN


@pytest.mark.parametrize("reported_vin", [_BAD_CHECK_DIGIT_VIN, _VALID_VIN])
@pytest.mark.parametrize("coverage_first", [False, True])
def test_simultaneous_vin_and_schedule_corrections_preserve_assignment(
    reported_vin, coverage_first
):
    payload = _base_ca_payload(
        vehicles=[
            {"vin": _BAD_CHECK_DIGIT_VIN, "year": 2022},
            {"vin": "1HGCM82633A004352", "year": 2021},
        ]
    )
    coverage = {
        "coverage_code": "COMP",
        "limits": {},
        "deductible": 500,
        "vehicle_vin": _BAD_CHECK_DIGIT_VIN,
    }
    payload["coverages"].append({**coverage, "source_annotation": "schedule"})
    targets = eligible_verification_targets(payload, validate_commercial_auto(payload))
    assert [target.code for target in targets] == [
        "VIN_CHECK_DIGIT_MISMATCH",
        "COVERAGE_SOURCE_CHECK",
    ]
    response = [
        {
            "target_id": targets[0].target_id,
            "resolution": "CORRECTED",
            "document_value": _VALID_VIN,
            "coverage_rows": None,
            "page_number": 1,
        },
        {
            "target_id": targets[1].target_id,
            "resolution": "CORRECTED",
            "document_value": None,
            "coverage_rows": [{**coverage, "vehicle_vin": reported_vin, "deductible": 1000}],
            "page_number": 1,
        },
    ]
    if coverage_first:
        response.reverse()
    result = parse_and_apply_targeted_verification(
        json.dumps(response), payload, targets, page_count=1
    )
    assert result.accepted
    assert result.payload["vehicles"][0]["vin"] == _VALID_VIN
    row = result.payload["coverages"][1]
    assert row["vehicle_vin"] == _VALID_VIN
    assert row["deductible"] == 1000
    assert row["source_annotation"] == "schedule"
    assert payload["coverages"][1]["vehicle_vin"] == _BAD_CHECK_DIGIT_VIN


def test_singular_underlying_policy_excess_document_is_blocked_from_business_auto():
    excess_doc = _StubProcessor(
        "Excess Policy Schedule\nUnderlying Policy: Business Auto Declarations\n"
        "Limit of Liability $5,000,000"
    )
    assert infer_policy_type_hint(excess_doc) is None

    ba_doc = _StubProcessor(
        "Business Auto Declarations\nCovered Autos Liability $1,000,000\n"
        "Note: Underlying policy for Umbrella"
    )
    assert infer_policy_type_hint(ba_doc) == "commercial_auto"


def test_same_line_later_coverage_rejection_does_not_suppress_earlier_coverage():
    from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals

    class _SameLineMultiColumnProcessor:
        def get_page_count(self):
            return 1

        def extract_text(self, indices):
            return (
                "Comprehensive $500 deductible Collision rejected\n"
                "Uninsured Motorist Bodily Injury: Rejected"
            )

    signals = collect_coverage_text_signals(_SameLineMultiColumnProcessor(), "commercial_auto")
    warnings = audit_coverage_signal_gaps(signals, coverages=[])
    codes = {code for item in warnings for code in item.get("expected_codes") or []}
    assert "COMP" in codes
    assert "COLL" not in codes
    assert "UM_CSL" not in codes


def test_declined_first_vehicle_does_not_suppress_purchased_later_vehicle_coverage():
    from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals

    class _MultiVehicleProcessor:
        def get_page_count(self):
            return 1

        def extract_text(self, indices):
            return (
                "Vehicle 1 Comprehensive rejected\n"
                "Vehicle 2 Comprehensive $500 deductible\n"
                "Vehicle 1 Collision rejected\n"
                "Vehicle 2 Collision not covered"
            )

    signals = collect_coverage_text_signals(_MultiVehicleProcessor(), "commercial_auto")
    warnings = audit_coverage_signal_gaps(signals, coverages=[])
    codes = {code for item in warnings for code in item.get("expected_codes") or []}
    assert "COMP" in codes
    assert "COLL" not in codes


def test_um_bi_before_later_primary_bi_does_not_suppress_auto_liab_bi_signal():
    from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals

    class _UmBeforeBiProcessor:
        def get_page_count(self):
            return 1

        def extract_text(self, indices):
            filler = " " * 120
            return (
                "Uninsured Motorist Bodily Injury 100,000 / 300,000\n"
                f"Policy Notes:{filler}\n"
                "Bodily Injury Liability 1,000,000"
            )

    signals = collect_coverage_text_signals(_UmBeforeBiProcessor(), "commercial_auto")
    coverages = [
        {
            "coverage_code": "UM_BI",
            "limits": {"per_person": 100000, "per_accident": 300000},
            "deductible": None,
        }
    ]
    warnings = audit_coverage_signal_gaps(signals, coverages)
    codes = {code for item in warnings for code in item.get("expected_codes") or []}
    assert "AUTO_LIAB_BI" in codes
    assert "UM_CSL" not in codes


def test_deductible_waiver_is_not_treated_as_declined_coverage():
    from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals

    class _GlassWaiverProcessor:
        def get_page_count(self):
            return 1

        def extract_text(self, indices):
            return (
                "Comprehensive $500 deductible (deductible waived for glass repair)\n"
                "Collision waived"
            )

    signals = collect_coverage_text_signals(_GlassWaiverProcessor(), "commercial_auto")
    warnings = audit_coverage_signal_gaps(signals, coverages=[])
    codes = {code for item in warnings for code in item.get("expected_codes") or []}
    assert "COMP" in codes
    assert "COLL" not in codes


@pytest.mark.parametrize(
    ("clause", "declined"),
    [
        ("waived for glass repair - REJECTED", True),
        ("waived for glass repair - DECLINED", True),
        ("waived on glass repair - REJECTED", True),
        ("waived if glass repaired - DECLINED", True),
        ("waived for glass repair", False),
        ("waived for glass repair - not rejected", False),
        ("deductible waived for glass", False),
        ("waived for glass repair Comprehensive rejected", False),
    ],
)
def test_collision_waiver_preserves_only_own_explicit_decline(clause, declined):
    from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals

    processor = SimpleNamespace(
        get_page_count=lambda: 1, extract_text=lambda _: f"Collision {clause}"
    )
    signals = collect_coverage_text_signals(processor, "commercial_auto")
    collision = next(signal for signal in signals if signal["label"] == "COLL")
    assert collision["declined_in_source"] is declined
    payload = _base_ca_payload()
    payload["extraction_audit"] = {
        "coverage_signal_audit": audit_coverage_signal_gaps(signals, payload["coverages"])
    }
    validated = validate_commercial_auto(payload)
    assert ("COVERAGE_SIGNAL_OMISSION" in _finding_codes(validated)) is not declined
    assert derive_system_review_disposition(validated).disposition == (
        "PASS" if declined else "REVIEW"
    )


def test_abbreviated_um_and_uim_csl_signals_are_not_satisfied_by_split_bi_rows():
    signals = [
        {
            "signal_id": "um_csl:0:0",
            "expected_codes": ["UM_CSL"],
            "label": "UM_CSL",
            "matched_text": "UM CSL $1,000,000",
            "page_index": 0,
            "confidence": "medium",
            "requires_limit": True,
        },
        {
            "signal_id": "uim_csl:0:1",
            "expected_codes": ["UIM_CSL"],
            "label": "UIM_CSL",
            "matched_text": "UIM Combined Single Limit $1,000,000",
            "page_index": 0,
            "confidence": "medium",
            "requires_limit": True,
        },
    ]
    coverages = [
        {
            "coverage_code": "UM_BI",
            "limits": {"per_person": 100000, "per_accident": 300000},
            "deductible": None,
        },
        {
            "coverage_code": "UIM_BI",
            "limits": {"per_person": 100000, "per_accident": 300000},
            "deductible": None,
        },
    ]
    warnings = audit_coverage_signal_gaps(signals, coverages)
    codes = {code for item in warnings for code in item.get("expected_codes") or []}
    assert codes == {"UM_CSL", "UIM_CSL"}


def test_later_explicit_um_csl_on_same_page_beats_earlier_generic_um_heading():
    from policyextract.pipeline.coverage_signal_audit import collect_coverage_text_signals

    class _GenericHeaderThenCslProcessor:
        def get_page_count(self):
            return 1

        def extract_text(self, indices):
            filler = "Schedule details " * 10
            return f"Uninsured Motorist Coverage\n{filler}\nUninsured Motorist CSL $1,000,000"

    signals = collect_coverage_text_signals(_GenericHeaderThenCslProcessor(), "commercial_auto")
    coverages = [
        {
            "coverage_code": "UM_BI",
            "limits": {"per_person": 100000, "per_accident": 300000},
            "deductible": None,
        }
    ]
    warnings = audit_coverage_signal_gaps(signals, coverages)
    codes = {code for item in warnings for code in item.get("expected_codes") or []}
    assert "UM_CSL" in codes


def test_repaired_statutory_coverage_clears_stale_coverage_signal_omission():
    # Pre-verification audit recorded a missing statutory UM_CSL signal when the
    # original extraction had guessed numeric limits; after targeted verification
    # replaces it with an amountless statutory UM_BI row, validation must clear
    # COVERAGE_SIGNAL_OMISSION instead of keeping a stale REVIEW finding.
    payload = _base_ca_payload(
        coverages=[
            {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1000000}},
            {
                "coverage_code": "UM_BI",
                "limits": {},
                "deductible": None,
                "limit_descriptor": "Statutory",
            },
        ]
    )
    payload["extraction_audit"] = {
        "field_grounding": {"text_available": True, "fields": []},
        "coverage_signal_audit": [
            {
                "severity": "warning",
                "reason": "missing_coverage",
                "signal_id": "um_csl:0:0",
                "label": "UM_CSL",
                "expected_codes": ["UM_CSL"],
                "matched_text": "Uninsured Motorist Statutory",
                "page_index": 0,
                "confidence": "medium",
            }
        ],
    }
    validated = validate_commercial_auto(payload)
    assert "COVERAGE_SIGNAL_OMISSION" not in _finding_codes(validated)

    # An unrepaired missing_limit omission still triggers COVERAGE_SIGNAL_OMISSION.
    payload["extraction_audit"]["coverage_signal_audit"].append(
        {
            "severity": "warning",
            "reason": "missing_limit",
            "signal_id": "auto_liab_csl:0:1",
            "label": "AUTO_LIAB_CSL",
            "expected_codes": ["AUTO_LIAB_CSL"],
            "matched_text": "Auto Liability $1,000,000",
            "page_index": 0,
            "confidence": "medium",
        }
    )
    # AUTO_LIAB_CSL already has a limit -> still resolved; COMP missing -> still flagged.
    payload["extraction_audit"]["coverage_signal_audit"].append(
        {
            "severity": "warning",
            "reason": "missing_coverage",
            "signal_id": "comp:0:2",
            "label": "COMP",
            "expected_codes": ["COMP"],
            "matched_text": "Comprehensive $500 deductible",
            "page_index": 0,
            "confidence": "medium",
        }
    )
    revalidated = validate_commercial_auto(payload)
    omission_findings = [f for f in revalidated.findings if f.code == "COVERAGE_SIGNAL_OMISSION"]
    assert len(omission_findings) == 1
    assert omission_findings[0].field_path == "extraction_audit.coverage_signal_audit[2]"
