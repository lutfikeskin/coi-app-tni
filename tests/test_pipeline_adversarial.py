"""Adversarial regression tests for pipeline, routing, normalization, and validation fixes.

Covers B2, B3, B4, H1, H5, M1, M2, L1, L2, and L5 on both fresh and cached runs
using provider-free synthetic PDFs and real ``FileResultCache`` round-trips.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from policyextract.hooks import FileResultCache, InMemoryBudgetMeter
from policyextract.ontology.normalization import enrich_coverage_from_registry
from policyextract.pipeline import cache_version
from policyextract.pipeline.extraction_assembly import assemble_extraction_result
from policyextract.pipeline.extraction_postprocess import apply_parsed_extraction
from policyextract.pipeline.extraction_types import ExtractionContext
from policyextract.pipeline.runner import ExtractionPipeline
from policyextract.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from policyextract.products.commercial_auto.validators import validate_commercial_auto
from policyextract.products.commercial_auto.verification import (
    MAX_VERIFICATION_TARGETS,
    TARGETED_VERIFICATION_REQUEST_TYPE,
)
from policyextract.products.personal_auto.validators import validate_personal_auto
from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
    TokenUsage,
)
from policyextract.testing.synthetic_pdf import build_text_pdf
from policyextract.validation import derive_system_review_from_payload

VALID_VIN = "1HGCM82633A004352"
VALID_VIN_2 = "2T1BURHE5JC000001"


class _ScriptedProvider:
    """Offline provider returning scripted responses by request_type (or FIFO)."""

    def __init__(self, responses: list[StructuredGenerationResult]):
        self._responses = list(responses)
        self.requests = []

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        return OpaqueDocumentReference("synthetic-doc-ref")

    def delete_document(self, document: OpaqueDocumentReference) -> None:
        return None

    def retries_for(self, correlation_id: str) -> int:
        return 0

    def last_call_retries(self) -> int:
        return 0

    def generate_structured(self, request) -> StructuredGenerationResult:
        self.requests.append(request)
        if not self._responses:
            raise AssertionError(
                f"Unexpected provider call for request_type={request.request_type}"
            )
        return self._responses.pop(0)


class _StubPdfProcessor:
    def __init__(self, pages: list[str]):
        self._pages = pages

    def get_dimensions(self):
        return [{"width": 612.0, "height": 792.0} for _ in self._pages]

    def get_page_count(self):
        return len(self._pages)

    def extract_text(self, page_indices):
        return "\n".join(self._pages[i] for i in page_indices if 0 <= i < len(self._pages))


def _clean_ca_dec_payload(**overrides) -> dict:
    payload = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "confidence": "high",
            "signals": ["Commercial Auto Declarations"],
        },
        "policy": {
            "carrier_name": "Example Mutual",
            "naic_number": "12345",
            "policy_number": "CA-ADV-1001",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Synthetic Carrier LLC",
        },
        "compliance": {},
        "vehicles": [
            {
                "year": 2022,
                "make": "Freightliner",
                "model": "Cascadia",
                "vin": VALID_VIN,
                "type": "Tractor",
            }
        ],
        "drivers": [{"full_name": "Alex Driver"}],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1_000_000},
                "deductible": None,
                "vehicle_vin": None,
            }
        ],
    }
    payload.update(overrides)
    return payload


def _ca_dec_pdf() -> bytes:
    return build_text_pdf(
        [
            "COMMERCIAL AUTO POLICY DECLARATIONS",
            "Example Mutual Insurance Company",
            "Policy Number CA-ADV-1001",
            "Named Insured Synthetic Carrier LLC",
            "Policy Period 2026-01-01 to 2027-01-01",
            f"VIN {VALID_VIN}",
        ]
    )


# --- B2: Unresolved verifier & target-selection/overflow exceptions -----------------


def test_b2_explicit_unresolved_verifier_returns_review_on_fresh_and_cached(tmp_path):
    """Ambiguous UM_BI limit with explicit UNRESOLVED must REVIEW (not PASS) fresh and cached."""
    raw = _clean_ca_dec_payload()
    raw["coverages"].append(
        {
            "coverage_code": "UM_BI",
            "family": "uninsured_motorist",
            "limit_structure": "split",
            "limits": {"per_accident": 85_000},
            "deductible": None,
            "vehicle_vin": None,
            "limit_descriptor": "See State Forms",
        }
    )
    verifier_reply = [
        {
            "target_id": "target-0",
            "resolution": "UNRESOLVED",
            "document_value": None,
            "page_number": 1,
            "coverage_rows": None,
        }
    ]
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(raw),
                usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                finish_reason="STOP",
            ),
            StructuredGenerationResult(
                text=json.dumps(verifier_reply),
                usage=TokenUsage(input_tokens=50, output_tokens=20, total_tokens=70),
                finish_reason="STOP",
            ),
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    fresh, fresh_usage, fresh_err = pipeline.run(pdf_bytes)
    assert fresh_err is None
    assert fresh_usage["source"] == "api"
    assert [req.request_type for req in provider.requests] == [
        "universal_one_shot",
        TARGETED_VERIFICATION_REQUEST_TYPE,
    ]
    assert fresh["verification"]["call_count"] == 1
    assert fresh["verification"]["unresolved_count"] == 1
    assert "unresolved_targets" in fresh["extraction_audit"]["verification_incomplete"]
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in fresh_review.reason_codes

    # Direct validator / hydration re-check also preserves REVIEW.
    hydrated_review = derive_system_review_from_payload(
        {"extractable": True, "validation": validate_commercial_auto(fresh).as_dict()}
    )
    assert hydrated_review.disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in hydrated_review.reason_codes

    # Cached run must NOT call the provider and must preserve REVIEW.
    cached, cached_usage, cached_err = pipeline.run(pdf_bytes)
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 2
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in cached_review.reason_codes


def test_b2_mixed_corrected_and_unresolved_verifier_returns_review_fresh_and_cached(tmp_path):
    """Mixed CORRECTED + UNRESOLVED must emit VERIFICATION_INCOMPLETE (REVIEW) fresh & cached."""
    raw = _clean_ca_dec_payload()
    raw["vehicles"][0]["vin"] = "BAD-VIN-999"
    raw["coverages"].append(
        {
            "coverage_code": "UM_BI",
            "family": "uninsured_motorist",
            "limit_structure": "split",
            "limits": {"per_accident": 85_000},
            "deductible": None,
            "vehicle_vin": None,
            "limit_descriptor": "See State Forms",
        }
    )
    verifier_reply = [
        {
            "target_id": "target-0",
            "resolution": "CORRECTED",
            "document_value": VALID_VIN,
            "page_number": 1,
            "coverage_rows": None,
        },
        {
            "target_id": "target-1",
            "resolution": "UNRESOLVED",
            "document_value": None,
            "page_number": 1,
            "coverage_rows": None,
        },
    ]
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(raw),
                usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                finish_reason="STOP",
            ),
            StructuredGenerationResult(
                text=json.dumps(verifier_reply),
                usage=TokenUsage(input_tokens=50, output_tokens=20, total_tokens=70),
                finish_reason="STOP",
            ),
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    fresh, _, fresh_err = pipeline.run(pdf_bytes)
    assert fresh_err is None
    assert fresh["vehicles"][0]["vin"] == VALID_VIN
    assert fresh["verification"]["status"] == "corrected"
    assert fresh["verification"]["corrected_count"] == 1
    assert fresh["verification"]["unresolved_count"] == 1
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(pdf_bytes)
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in cached_review.reason_codes


def test_b2_target_selection_exception_emits_verification_incomplete_fresh_and_cached(tmp_path):
    """Exceptions during verification target selection must flag VERIFICATION_INCOMPLETE."""

    class ExplodingTargetsProfile:
        policy_type = "commercial_auto"

        def compact_registry_json(self):
            return COMMERCIAL_AUTO_PROFILE.compact_registry_json()

        def response_schema(self, goal):
            return COMMERCIAL_AUTO_PROFILE.response_schema(goal)

        def build_prompt(self, goal, **kwargs):
            return COMMERCIAL_AUTO_PROFILE.build_prompt(goal, **kwargs)

        def validate_result(self, final_result, context=None, processor=None):
            return COMMERCIAL_AUTO_PROFILE.validate_result(final_result, context, processor)

        def verification_targets(self, final_result, validation):
            raise RuntimeError("selector exploded")

        def verification_metadata(self, targets, **kwargs):
            return COMMERCIAL_AUTO_PROFILE.verification_metadata(targets, **kwargs)

        def cached_verification_metadata(self, existing):
            return COMMERCIAL_AUTO_PROFILE.cached_verification_metadata(existing)

    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(_clean_ca_dec_payload()),
                usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                finish_reason="STOP",
            )
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    with patch(
        "policyextract.pipeline.runner.get_product_profile",
        return_value=ExplodingTargetsProfile(),
    ):
        fresh, _, fresh_err = pipeline.run(pdf_bytes)
        cached, cached_usage, cached_err = pipeline.run(pdf_bytes)

    assert fresh_err is None
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 1
    assert "target_selection_failed" in fresh["extraction_audit"]["verification_incomplete"]
    assert fresh["verification"]["status"] == "unusable_output"
    assert derive_system_review_from_payload(fresh).disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in derive_system_review_from_payload(fresh).reason_codes
    assert derive_system_review_from_payload(cached).disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in derive_system_review_from_payload(cached).reason_codes


def test_b2_overflow_detection_exception_emits_verification_incomplete_fresh_and_cached(tmp_path):
    """Exceptions during overflow detection at target cap must emit VERIFICATION_INCOMPLETE."""
    bad_vins = [f"BAD-VIN-{i:02d}" for i in range(MAX_VERIFICATION_TARGETS)]
    fixed_vins = [f"1HGCM82633A{i:06d}" for i in range(MAX_VERIFICATION_TARGETS)]
    raw = _clean_ca_dec_payload()
    raw["vehicles"] = [
        {"year": 2022, "make": "Ford", "model": "F-550", "vin": vin} for vin in bad_vins
    ]
    verifier_reply = [
        {
            "target_id": f"target-{i}",
            "resolution": "CORRECTED",
            "document_value": fixed_vins[i],
            "page_number": 1,
        }
        for i in range(MAX_VERIFICATION_TARGETS)
    ]

    class ExplodingOverflowProfile:
        policy_type = "commercial_auto"

        def __init__(self):
            self.target_calls = 0

        def compact_registry_json(self):
            return COMMERCIAL_AUTO_PROFILE.compact_registry_json()

        def response_schema(self, goal):
            return COMMERCIAL_AUTO_PROFILE.response_schema(goal)

        def build_prompt(self, goal, **kwargs):
            return COMMERCIAL_AUTO_PROFILE.build_prompt(goal, **kwargs)

        def validate_result(self, final_result, context=None, processor=None):
            return COMMERCIAL_AUTO_PROFILE.validate_result(final_result, context, processor)

        def verification_targets(self, final_result, validation):
            self.target_calls += 1
            if self.target_calls == 2:
                raise RuntimeError("overflow check failed")
            return COMMERCIAL_AUTO_PROFILE.verification_targets(final_result, validation)

        build_targeted_verification_request = (
            COMMERCIAL_AUTO_PROFILE.build_targeted_verification_request
        )
        apply_targeted_verification = COMMERCIAL_AUTO_PROFILE.apply_targeted_verification
        verification_metadata = COMMERCIAL_AUTO_PROFILE.verification_metadata
        cached_verification_metadata = COMMERCIAL_AUTO_PROFILE.cached_verification_metadata

    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP"),
            StructuredGenerationResult(text=json.dumps(verifier_reply), finish_reason="STOP"),
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    with patch(
        "policyextract.pipeline.runner.get_product_profile",
        return_value=ExplodingOverflowProfile(),
    ):
        fresh, _, fresh_err = pipeline.run(pdf_bytes)
        cached, cached_usage, cached_err = pipeline.run(pdf_bytes)

    assert fresh_err is None
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert "target_cap_check_failed" in fresh["extraction_audit"]["verification_incomplete"]
    assert derive_system_review_from_payload(fresh).disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in derive_system_review_from_payload(fresh).reason_codes
    assert derive_system_review_from_payload(cached).disposition == "REVIEW"
    assert "VERIFICATION_INCOMPLETE" in derive_system_review_from_payload(cached).reason_codes


# --- B3: Contradictory liability limits recorded & flagged --------------------------


def test_b3_conflicting_csl_and_split_bi_pd_returns_review_fresh_and_cached(tmp_path):
    """CSL + split BI + PD must preserve conflict audit and return REVIEW fresh and cached."""
    raw = _clean_ca_dec_payload()
    raw["coverages"].extend(
        [
            {
                "coverage_code": "AUTO_LIAB_BI",
                "family": "auto_liability",
                "limit_structure": "split",
                "limits": {"per_person": 100_000, "per_accident": 300_000},
                "deductible": None,
                "vehicle_vin": None,
            },
            {
                "coverage_code": "AUTO_LIAB_PD",
                "family": "auto_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 100_000},
                "deductible": None,
                "vehicle_vin": None,
            },
        ]
    )
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(raw),
                usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                finish_reason="STOP",
            )
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    fresh, _, fresh_err = pipeline.run(pdf_bytes)
    assert fresh_err is None
    conflicts = fresh["extraction_audit"]["liability_conflicts"]
    assert len(conflicts) == 1
    assert conflicts[0]["reason"] == "csl_and_split_conflict"
    assert conflicts[0]["retained_codes"] == ["AUTO_LIAB_CSL"]
    assert conflicts[0]["conflicting_codes"] == ["AUTO_LIAB_BI", "AUTO_LIAB_PD"]
    assert conflicts[0]["pruned_count"] == 2
    assert "CA-ADV-1001" not in str(conflicts)
    assert [c["coverage_code"] for c in fresh["coverages"]] == ["AUTO_LIAB_CSL"]
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "CONFLICTING_LIABILITY_LIMITS" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(pdf_bytes)
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 1
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "CONFLICTING_LIABILITY_LIMITS" in cached_review.reason_codes


def test_b3_second_assembly_call_site_records_conflict_and_legitimate_cases_stay_pass(monkeypatch):
    """Second apply_auto_liability_rules call site records repair-added conflicts; clean stays PASS."""

    # Case 1: repair injects split BI alongside extracted CSL (hits line 551 call site).
    def _inject_split(final, *_args, **_kwargs):
        final["coverages"].append(
            {
                "coverage_code": "AUTO_LIAB_BI",
                "family": "auto_liability",
                "limit_structure": "split",
                "limits": {"per_person": 250_000, "per_accident": 500_000},
            }
        )

    monkeypatch.setattr(
        "policyextract.pipeline.extraction_assembly.apply_legacy_repairs",
        _inject_split,
    )
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="b3-site2")
    ctx.classification = {"document_type": "declarations_page", "policy_type": "commercial_auto"}
    ctx.extracted_data = {
        "policy": _clean_ca_dec_payload()["policy"],
        "vehicles": [{"vin": VALID_VIN, "year": 2022}],
        "drivers": [],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1_000_000},
            }
        ],
    }
    assembled = assemble_extraction_result(ctx, _StubPdfProcessor([""]))
    assert len(assembled["extraction_audit"]["liability_conflicts"]) == 1
    review = derive_system_review_from_payload(
        {"extractable": True, "validation": validate_commercial_auto(assembled).as_dict()}
    )
    assert review.disposition == "REVIEW"
    assert "CONFLICTING_LIABILITY_LIMITS" in review.reason_codes

    # Case 2: legitimate split BI + PD + HIRED_AUTO (csl) has NO conflict and stays PASS.
    monkeypatch.undo()
    ctx_clean = ExtractionContext(file_bytes=b"%PDF", file_hash="b3-clean")
    ctx_clean.classification = {
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
    }
    ctx_clean.extracted_data = {
        "policy": _clean_ca_dec_payload()["policy"],
        "vehicles": [{"vin": VALID_VIN, "year": 2022}],
        "drivers": [],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_BI",
                "family": "auto_liability",
                "limit_structure": "split",
                "limits": {"per_person": 100_000, "per_accident": 300_000},
            },
            {
                "coverage_code": "AUTO_LIAB_PD",
                "family": "auto_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 100_000},
            },
            {
                "coverage_code": "HIRED_AUTO",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1_000_000},
            },
        ],
    }
    clean_assembled = assemble_extraction_result(ctx_clean, _StubPdfProcessor([""]))
    assert "liability_conflicts" not in clean_assembled["extraction_audit"]
    clean_review = derive_system_review_from_payload(
        {"extractable": True, "validation": validate_commercial_auto(clean_assembled).as_dict()}
    )
    assert clean_review.disposition == "PASS"


# --- B4: Classification evidence preserved across fresh & cached runs ---------------


def test_b4_case1_manual_endorsement_with_model_quote_preserves_review_on_cache_hit(tmp_path):
    """Manual endorsement + model classification quote MUST stay REVIEW on fresh AND cached run."""
    pdf_bytes = build_text_pdf(
        [
            "COMMERCIAL AUTO ENDORSEMENT",
            "Form CA 99 10",
            "Policy Number CA-END-900",
        ]
    )
    endorsement_response = {
        "classification": {
            "document_type": "quote",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        "parent_policy_number": "CA-END-900",
        "endorsement_type": "vehicle_add",
        "endorsement_form_number": "CA 99 10",
        "effective_date": "2026-03-01",
        "changes_summary": "Adds unit",
    }
    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(endorsement_response), finish_reason="STOP")]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)

    fresh, fresh_usage, fresh_err = pipeline.run(
        pdf_bytes,
        user_policy_type="commercial_auto",
        user_document_type="endorsement",
    )
    assert fresh_err is None
    assert fresh_usage["source"] == "api"
    assert "extraction_audit" in fresh
    assert fresh["extraction_audit"]["classification_warnings"]
    assert fresh["extraction_audit"]["classifier_disagreements"]
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in fresh_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(
        pdf_bytes,
        user_policy_type="commercial_auto",
        user_document_type="endorsement",
    )
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 1
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert cached_review.reason_codes == fresh_review.reason_codes


def test_b4_case1b_manual_endorsement_with_routing_classifier_quote_stays_review_cached(tmp_path):
    """Routing classifier quote + endorsement without model classification stays REVIEW cached."""
    neutral_pdf = build_text_pdf(
        [
            "Example Mutual Insurance Company",
            "Policy Number CA-END-901",
            "Effective 2026-03-01",
        ]
    )
    classifier_reply = {
        "document_type": "quote",
        "policy_type": "commercial_auto",
        "confidence": "high",
        "signals": ["quote"],
    }
    endorsement_reply = {
        "parent_policy_number": "CA-END-901",
        "endorsement_type": "vehicle_add",
        "endorsement_form_number": "CA 99 10",
        "effective_date": "2026-03-01",
        "changes_summary": "Adds tractor",
    }
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(text=json.dumps(classifier_reply), finish_reason="STOP"),
            StructuredGenerationResult(text=json.dumps(endorsement_reply), finish_reason="STOP"),
        ]
    )
    cache = FileResultCache(tmp_path / "cache-end-routing")
    pipeline = ExtractionPipeline(provider, cache=cache)

    fresh, _, fresh_err = pipeline.run(neutral_pdf, user_document_type="endorsement")
    assert fresh_err is None
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in fresh_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(neutral_pdf, user_document_type="endorsement")
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 2
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert cached_review.reason_codes == fresh_review.reason_codes


def test_b4_case2_classifier_unexpected_finish_returns_review_fresh_and_cached(tmp_path):
    """Classifier finish_reason=OTHER must emit PROVIDER_FINISH_REASON_UNEXPECTED fresh & cached."""
    neutral_pdf = build_text_pdf(
        [
            "Example Mutual Insurance Company",
            "Policy Number CA-ADV-1001",
            "Named Insured Synthetic Carrier LLC",
            f"VIN {VALID_VIN}",
        ]
    )
    classifier_json = {
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
        "confidence": "high",
        "signals": ["auto"],
    }
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(classifier_json),
                usage=TokenUsage(input_tokens=40, output_tokens=15, total_tokens=55),
                finish_reason="OTHER",
            ),
            StructuredGenerationResult(
                text=json.dumps(_clean_ca_dec_payload()),
                usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                finish_reason="STOP",
            ),
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)

    fresh, fresh_usage, fresh_err = pipeline.run(neutral_pdf)
    assert fresh_err is None
    assert fresh_usage["source"] == "api"
    assert fresh["extraction_audit"]["classifier_finish_reason"] == "OTHER"
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "PROVIDER_FINISH_REASON_UNEXPECTED" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(neutral_pdf)
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 2
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "PROVIDER_FINISH_REASON_UNEXPECTED" in cached_review.reason_codes


def test_b4_case3_manual_declarations_over_unknown_returns_review_fresh_and_cached(tmp_path):
    """Manual declarations overriding model/classifier unknown MUST REVIEW on fresh & cached runs."""
    raw = _clean_ca_dec_payload()
    raw["classification"] = {
        "document_type": "unknown",
        "policy_type": "commercial_auto",
        "confidence": "low",
        "signals": [],
    }
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(raw),
                usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                finish_reason="STOP",
            )
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    fresh, _, fresh_err = pipeline.run(
        pdf_bytes,
        user_policy_type="commercial_auto",
        user_document_type="declarations_page",
    )
    assert fresh_err is None
    assert fresh["classification"]["document_type"] == "declarations_page"
    assert fresh["classification"]["model_document_type"] == "unknown"
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in fresh_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(
        pdf_bytes,
        user_policy_type="commercial_auto",
        user_document_type="declarations_page",
    )
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 1
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in cached_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in cached_review.reason_codes


def test_b4_case3b_manual_declarations_over_routing_classifier_unknown_stays_review_cached(
    tmp_path,
):
    """Manual declarations over routing classifier unknown MUST REVIEW on fresh and cached runs."""
    neutral_pdf = build_text_pdf(
        [
            "Example Mutual Insurance Company",
            "Policy Number CA-ADV-1001",
            f"VIN {VALID_VIN}",
        ]
    )
    classifier_reply = {
        "document_type": "unknown",
        "policy_type": "commercial_auto",
        "confidence": "low",
        "signals": [],
    }
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(text=json.dumps(classifier_reply), finish_reason="STOP"),
            StructuredGenerationResult(
                text=json.dumps(_clean_ca_dec_payload()), finish_reason="STOP"
            ),
        ]
    )
    cache = FileResultCache(tmp_path / "cache-unknown-routing")
    pipeline = ExtractionPipeline(provider, cache=cache)

    fresh, _, fresh_err = pipeline.run(neutral_pdf, user_document_type="declarations_page")
    assert fresh_err is None
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in fresh_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(
        neutral_pdf, user_document_type="declarations_page"
    )
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 2
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in cached_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in cached_review.reason_codes


@pytest.mark.parametrize("user_policy_type", ["commercial_auto", None])
def test_b4_case4_manual_declarations_over_quote_text_hint_returns_review_fresh_and_cached(
    tmp_path, user_policy_type
):
    """Manual declarations overriding explicit quote text hint MUST REVIEW fresh and cached."""
    quote_pdf = build_text_pdf(
        [
            "COMMERCIAL AUTO INSURANCE QUOTATION",
            "THIS IS A QUOTE - THIS IS NOT A BINDER",
            "Example Mutual Insurance Company",
            "Policy Number CA-ADV-1001",
            f"VIN {VALID_VIN}",
        ]
    )
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(_clean_ca_dec_payload()),
                usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                finish_reason="STOP",
            )
        ]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)

    fresh, _, fresh_err = pipeline.run(
        quote_pdf,
        user_policy_type=user_policy_type,
        user_document_type="declarations_page",
    )
    assert fresh_err is None
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in fresh_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(
        quote_pdf,
        user_policy_type=user_policy_type,
        user_document_type="declarations_page",
    )
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    assert len(provider.requests) == 1
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "CLASSIFIER_DISAGREEMENT" in cached_review.reason_codes
    assert "AMBIGUOUS_DOCUMENT_TYPE" in cached_review.reason_codes


# --- H1: Malformed COI containers & nested policy row types -------------------------


def _clean_coi_payload(**overrides) -> dict:
    payload = {
        "classification": {
            "document_type": "certificate_of_insurance",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        "certificate_holder": {"name": "Brokerage LLC", "address": "100 Main St"},
        "insured": {"name": "Synthetic Carrier LLC", "address": "200 Oak St Chicago, IL 60601"},
        "producer": {"name": "Agency Inc"},
        "policies": [
            {
                "policy_type": "commercial_auto",
                "carrier_name": "Example Mutual",
                "naic_number": "12345",
                "policy_number": "CA-COI-100",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "insured_name": "Synthetic Carrier LLC",
                "limits": {"liability_limit": "$1,000,000"},
            }
        ],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1_000_000},
                "deductible": None,
                "vehicle_vin": None,
            }
        ],
        "vehicles": [],
        "drivers": [],
    }
    payload.update(overrides)
    return payload


def _coi_pdf() -> bytes:
    return build_text_pdf(
        [
            "ACORD 25 CERTIFICATE OF LIABILITY INSURANCE",
            "THIS CERTIFICATE IS ISSUED AS A MATTER OF INFORMATION",
            "Insured Synthetic Carrier LLC",
            "Commercial Auto Policy CA-COI-100",
            "Certificate Holder Brokerage LLC",
        ]
    )


def test_h1_malformed_coi_vehicles_and_drivers_containers_return_review_fresh_and_cached(tmp_path):
    """Non-list vehicles/drivers on COI must emit MALFORMED_EXTRACTION_ROW (REVIEW), never PASS."""
    raw = _clean_coi_payload(
        vehicles="SECRET_VIN_STRING_CONTAINER",
        drivers={"full_name": "SECRET_DRIVER_NAME"},
    )
    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP")]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _coi_pdf()

    fresh, _, fresh_err = pipeline.run(pdf_bytes)
    assert fresh_err is None
    malformed = fresh["extraction_audit"]["malformed_rows"]
    assert {(row["section"], row["reason"]) for row in malformed} >= {
        ("vehicles", "invalid_section_type"),
        ("drivers", "invalid_section_type"),
    }
    assert "SECRET_VIN_STRING_CONTAINER" not in str(malformed)
    assert "SECRET_DRIVER_NAME" not in str(malformed)
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "MALFORMED_EXTRACTION_ROW" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(pdf_bytes)
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "MALFORMED_EXTRACTION_ROW" in cached_review.reason_codes


def test_h1_malformed_coi_policy_string_limits_returns_review_fresh_and_cached(tmp_path):
    """Non-mapping string limits on COI policy row must emit MALFORMED_EXTRACTION_ROW (REVIEW)."""
    raw = _clean_coi_payload()
    raw["policies"][0]["limits"] = "$1,000,000 CSL SECRET-LIMIT-NOTE"
    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP")]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _coi_pdf()

    fresh, _, fresh_err = pipeline.run(pdf_bytes)
    assert fresh_err is None
    malformed = fresh["extraction_audit"]["malformed_rows"]
    assert {"section": "coi_summary.policies", "index": 0, "reason": "invalid_field_type"} in (
        malformed
    )
    assert "SECRET-LIMIT-NOTE" not in str(malformed)
    assert fresh["coi_summary"]["policies"][0]["limits"] == {}
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "MALFORMED_EXTRACTION_ROW" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(pdf_bytes)
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "MALFORMED_EXTRACTION_ROW" in cached_review.reason_codes


def test_h1_malformed_coi_nested_list_and_scalar_field_types_do_not_crash(tmp_path):
    """Nested lists/dicts inside COI policy limits or scalar fields isolate cleanly to REVIEW."""
    raw = _clean_coi_payload()
    raw["policies"][0]["limits"] = {"liability_limit": ["$1,000,000"]}
    raw["policies"][0]["carrier_name"] = {"nested": "bad"}
    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP")]
    )
    pipeline = ExtractionPipeline(provider, cache=FileResultCache(tmp_path / "cache-coi-nested"))
    fresh, _, err = pipeline.run(_coi_pdf())
    assert err is None
    assert {"section": "coi_summary.policies", "index": 0, "reason": "invalid_field_type"} in (
        fresh["extraction_audit"]["malformed_rows"]
    )
    review = derive_system_review_from_payload(fresh)
    assert review.disposition == "REVIEW"
    assert "MALFORMED_EXTRACTION_ROW" in review.reason_codes


# --- H5: Unknown coverage_code must never be logged verbatim at DEBUG ---------------


def test_h5_unknown_coverage_code_never_logged_verbatim_at_debug(caplog):
    """Synthetic unknown coverage_code marker must NEVER appear in DEBUG log records."""
    marker = "SENSITIVE-COV-MARKER-999"
    with caplog.at_level(logging.DEBUG, logger="policyextract"):
        enriched = enrich_coverage_from_registry({"coverage_code": marker}, row_index=3)
        ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="h5-hash")
        ctx.classification = {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
        }
        ctx.extracted_data = {
            "policy": _clean_ca_dec_payload()["policy"],
            "vehicles": [],
            "drivers": [],
            "coverages": [{"coverage_code": marker, "limits": {}}],
        }
        assemble_extraction_result(ctx, _StubPdfProcessor([""]))

    assert enriched["coverage_code"] == marker
    assert any("unknown_coverage_code" in rec.getMessage() for rec in caplog.records)
    for rec in caplog.records:
        assert marker not in rec.getMessage()
        assert marker not in str(rec.args)


# --- M1: Unmapped rejection reasons emit UNMAPPED_REJECTION_REASON ------------------


def test_m1_unmapped_rejection_reason_returns_review():
    payload = _clean_ca_dec_payload()
    payload["extraction_audit"] = {
        "rejected_coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "reason": "brand_new_unmapped_reason:SECRET-M1-VALUE",
            }
        ]
    }
    ca_validation = validate_commercial_auto(payload)
    ca_review = derive_system_review_from_payload(
        {"extractable": True, "validation": ca_validation.as_dict()}
    )
    assert ca_review.disposition == "REVIEW"
    assert ca_review.reason_codes == ("UNMAPPED_REJECTION_REASON",)
    assert "SECRET-M1-VALUE" not in str(ca_validation.as_dict())

    pa_payload = {
        **payload,
        "classification": {"document_type": "declarations_page", "policy_type": "personal_auto"},
    }
    pa_validation = validate_personal_auto(pa_payload)
    pa_review = derive_system_review_from_payload(
        {"extractable": True, "validation": pa_validation.as_dict()}
    )
    assert pa_review.disposition == "REVIEW"
    assert pa_review.reason_codes == ("UNMAPPED_REJECTION_REASON",)


# --- M2: Multiple-policy evidence on full_policy emits MULTIPLE_POLICIES_DETECTED ---


def test_m2_full_policy_with_additional_distinct_policy_returns_review_fresh_and_cached(tmp_path):
    """Full-policy with second distinct policy in additional_policies must REVIEW fresh & cached."""
    raw = _clean_ca_dec_payload(
        additional_policies=[
            {
                "policy_number": "CA-SECOND-9999",
                "carrier_name": "Other Mutual",
                "policy_type": "general_liability",
            }
        ]
    )
    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP")]
    )
    cache = FileResultCache(tmp_path / "cache")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    fresh, _, fresh_err = pipeline.run(pdf_bytes)
    assert fresh_err is None
    audit_multi = fresh["extraction_audit"]["multiple_policies_detected"]
    assert audit_multi == {"sources": ["additional_policies"], "additional_count": 1}
    assert "CA-SECOND-9999" not in str(audit_multi)
    assert "Other Mutual" not in str(audit_multi)
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "MULTIPLE_POLICIES_DETECTED" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(pdf_bytes)
    assert cached_err is None
    assert cached_usage["source"] == "cache"
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "MULTIPLE_POLICIES_DETECTED" in cached_review.reason_codes


def test_m2_legitimate_coi_multi_coverage_and_duplicate_primary_policy_stay_pass(tmp_path):
    """Legitimate multi-coverage COI and non-distinct additional_policies echo stay PASS."""
    coi_raw = _clean_coi_payload()
    coi_raw["coverages"].append(
        {
            "coverage_code": "UM_CSL",
            "family": "uninsured_motorist",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 100_000},
            "deductible": None,
            "vehicle_vin": None,
        }
    )
    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(coi_raw), finish_reason="STOP")]
    )
    pipeline = ExtractionPipeline(provider, cache=FileResultCache(tmp_path / "cache-coi"))
    coi_data, _, coi_err = pipeline.run(_coi_pdf())
    assert coi_err is None
    assert "multiple_policies_detected" not in coi_data["extraction_audit"]
    assert derive_system_review_from_payload(coi_data).disposition == "PASS"

    # Full-policy echoing the exact same primary policy_number is not a second distinct policy.
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="m2-same")
    ctx.classification = {"document_type": "declarations_page", "policy_type": "commercial_auto"}
    same_raw = _clean_ca_dec_payload(additional_policies=[{"policy_number": "CA-ADV-1001"}])
    assert apply_parsed_extraction(same_raw, ctx, "full_policy") is None
    assembled = assemble_extraction_result(ctx, _StubPdfProcessor([""]))
    assert "multiple_policies_detected" not in assembled["extraction_audit"]
    assert (
        derive_system_review_from_payload(
            {"extractable": True, "validation": validate_commercial_auto(assembled).as_dict()}
        ).disposition
        == "PASS"
    )


# --- L1: Runner fallback preserves usage_unavailable reserved cost ------------------


def test_l1_runner_preserves_usage_unavailable_reserved_cost_without_double_counting():
    """When response.usage is None, runner preserves meter reserved cost in usage_metadata."""
    meter = InMemoryBudgetMeter(
        daily_limit_usd=5.0,
        cost_per_call_usd=0.10,
        pricing={"default": {"input": 1e-6, "output": 2e-6, "cached_input": 1e-7}},
    )
    neutral_pdf = build_text_pdf(
        [
            "Example Mutual Insurance Company",
            "Policy Number CA-ADV-1001",
            f"VIN {VALID_VIN}",
        ]
    )
    classifier_json = {
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(classifier_json),
                usage=TokenUsage(input_tokens=1_000, output_tokens=500, total_tokens=1_500),
                finish_reason="STOP",
            ),
            StructuredGenerationResult(
                text=json.dumps(_clean_ca_dec_payload()),
                usage=None,
                finish_reason="STOP",
            ),
        ]
    )
    pipeline = ExtractionPipeline(provider, usage_meter=meter)
    data, usage, err = pipeline.run(neutral_pdf)

    assert err is None
    assert data is not None
    expected_classifier_cost = 1_000 * 1e-6 + 500 * 2e-6
    assert usage["usage_unavailable_calls"] == 1
    assert usage["usage_unavailable_cost"] == pytest.approx(0.10)
    assert usage["cost"] == pytest.approx(expected_classifier_cost + 0.10)


def test_l1_runner_preserves_usage_unavailable_reserved_cost_with_database_meter(mock_db_session):
    """DatabaseUsageMeter reserved_cost is preserved on fallback ExtractionRun when usage=None."""
    from core.application.usage_service import UsageService
    from core.database import ExtractionRun
    from modules.extraction.host_hooks import DatabaseRunObserver, DatabaseUsageMeter

    meter = DatabaseUsageMeter(UsageService(mock_db_session), reserved_cost=0.10)
    observer = DatabaseRunObserver(mock_db_session)
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(
                text=json.dumps(_clean_ca_dec_payload()),
                usage=None,
                finish_reason="STOP",
            )
        ]
    )
    pipeline = ExtractionPipeline(provider, usage_meter=meter, observer=observer)
    data, usage, err = pipeline.run(_ca_dec_pdf())

    assert err is None
    assert usage["usage_unavailable_calls"] == 1
    assert usage["usage_unavailable_cost"] == pytest.approx(0.10)
    assert usage["cost"] == pytest.approx(0.10)
    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved is not None
    assert saved.cost == pytest.approx(0.10)


# --- L5: cache_version includes policyextract/providers/base.py ---------------------


def test_l5_cache_version_includes_providers_base_and_rotates_on_change(monkeypatch, tmp_path):
    """policyextract/providers/base.py must be hashed in _compute_cache_version()."""
    from policyextract.providers import base as providers_base

    base_path = Path(providers_base.__file__).resolve()
    assert base_path in {path.resolve() for path in cache_version._ASSEMBLY_HASH_FILES}

    before = cache_version._compute_cache_version()
    mutated_base = tmp_path / "base.py"
    mutated_base.write_text(
        base_path.read_text(encoding="utf-8") + "\n# rotation probe\n",
        encoding="utf-8",
    )
    replaced_files = tuple(
        mutated_base if path.resolve() == base_path else path
        for path in cache_version._ASSEMBLY_HASH_FILES
    )
    monkeypatch.setattr(cache_version, "_ASSEMBLY_HASH_FILES", replaced_files)
    assert cache_version._compute_cache_version() != before


def test_b4_auto_detect_application_hint_overwritten_by_model_declarations_stays_review_fresh_and_cached(
    tmp_path,
):
    """Auto-detect application text hint cannot be silently upgraded to declarations_page PASS."""
    app_pdf = build_text_pdf(
        [
            "COMMERCIAL AUTO APPLICATION FOR INSURANCE",
            "Applicant Signature",
            "Example Mutual Insurance Company",
            "Policy Number CA-APP-001",
            "Named Insured Example Trucking LLC",
            "Policy Period 2026-01-01 to 2027-01-01",
            "Combined Single Limit 1,000,000",
            f"VIN {VALID_VIN}",
        ]
    )
    payload = _clean_ca_dec_payload()
    payload["classification"] = {
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(payload), finish_reason="STOP")]
    )
    cache = FileResultCache(tmp_path / "cache-b4-app")
    pipeline = ExtractionPipeline(provider, cache=cache)

    fresh, _usage, err = pipeline.run(app_pdf)
    assert err is None and fresh is not None
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "AMBIGUOUS_DOCUMENT_TYPE" in fresh_review.reason_codes
    assert "CLASSIFIER_DISAGREEMENT" in fresh_review.reason_codes
    assert fresh["classification"].get("routing_document_type") == "application"
    assert "document_type_disagreement:application" in fresh["classification"].get("signals", [])

    cached_pipeline = ExtractionPipeline(_ScriptedProvider([]), cache=cache)
    cached, cached_usage, cached_err = cached_pipeline.run(app_pdf)
    assert cached_err is None and cached is not None
    assert cached_usage["source"] == "cache"
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "AMBIGUOUS_DOCUMENT_TYPE" in cached_review.reason_codes
    assert "CLASSIFIER_DISAGREEMENT" in cached_review.reason_codes


def test_b4_auto_detect_classifier_unknown_overwritten_by_model_declarations_stays_review_fresh_and_cached(
    tmp_path,
):
    """Auto-detect LLM classifier 'unknown' document_type cannot silently become PASS."""
    neutral_pdf = build_text_pdf(
        [
            "Example Mutual Insurance Company",
            "Policy Number CA-UNK-001",
            "Named Insured Example Trucking LLC",
            "Policy Period 2026-01-01 to 2027-01-01",
            "Combined Single Limit 1,000,000",
            f"VIN {VALID_VIN}",
        ]
    )
    classifier_json = {
        "document_type": "unknown",
        "policy_type": "commercial_auto",
        "confidence": "medium",
    }
    payload = _clean_ca_dec_payload()
    payload["classification"] = {
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
        "confidence": "high",
    }
    provider = _ScriptedProvider(
        [
            StructuredGenerationResult(text=json.dumps(classifier_json), finish_reason="STOP"),
            StructuredGenerationResult(text=json.dumps(payload), finish_reason="STOP"),
        ]
    )
    cache = FileResultCache(tmp_path / "cache-b4-unk")
    pipeline = ExtractionPipeline(provider, cache=cache)

    fresh, _usage, err = pipeline.run(neutral_pdf)
    assert err is None and fresh is not None
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "AMBIGUOUS_DOCUMENT_TYPE" in fresh_review.reason_codes
    assert "CLASSIFIER_DISAGREEMENT" in fresh_review.reason_codes
    assert fresh["classification"].get("routing_document_type") == "unknown"
    assert "document_type_disagreement:unknown" in fresh["classification"].get("signals", [])

    cached_pipeline = ExtractionPipeline(_ScriptedProvider([]), cache=cache)
    cached, cached_usage, cached_err = cached_pipeline.run(neutral_pdf)
    assert cached_err is None and cached is not None
    assert cached_usage["source"] == "cache"
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "AMBIGUOUS_DOCUMENT_TYPE" in cached_review.reason_codes
    assert "CLASSIFIER_DISAGREEMENT" in cached_review.reason_codes


# --- CA-1: Same-number additional policy conflict detection ----------------------


@pytest.mark.parametrize(
    ("case_id", "overrides"),
    [
        ("diff_carrier", {"carrier_name": "Other Mutual Insurance"}),
        ("diff_naic", {"naic_number": "99999"}),
        ("diff_underwriter", {"underwriter_name": "Different Underwriter Corp"}),
        ("diff_dates", {"effective_date": "2027-01-01", "expiration_date": "2028-01-01"}),
        ("diff_policy_type", {"policy_type": "general_liability"}),
    ],
)
def test_ca1_same_number_additional_policy_conflict_flags_review_fresh_and_cached(
    tmp_path, case_id, overrides
):
    """Same policy_number with conflicting insurer/NAIC/period/type must REVIEW fresh & cached."""
    raw = _clean_ca_dec_payload()
    alt = dict(raw["policy"])
    alt.update(overrides)
    raw["additional_policies"] = [alt]

    provider = _ScriptedProvider(
        [StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP")]
    )
    cache = FileResultCache(tmp_path / f"cache-ca1-multi-{case_id}")
    pipeline = ExtractionPipeline(provider, cache=cache)
    pdf_bytes = _ca_dec_pdf()

    fresh, _, fresh_err = pipeline.run(pdf_bytes)
    assert fresh_err is None and fresh is not None
    audit_multi = fresh["extraction_audit"]["multiple_policies_detected"]
    assert audit_multi == {"sources": ["additional_policies"], "additional_count": 1}
    # Ensure no PII / policy values leaked into the audit marker.
    assert "Other Mutual Insurance" not in str(audit_multi)
    assert "CA-ADV-1001" not in str(audit_multi)
    fresh_review = derive_system_review_from_payload(fresh)
    assert fresh_review.disposition == "REVIEW"
    assert "MULTIPLE_POLICIES_DETECTED" in fresh_review.reason_codes

    cached, cached_usage, cached_err = pipeline.run(pdf_bytes)
    assert cached_err is None and cached is not None
    assert cached_usage["source"] == "cache"
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review.disposition == "REVIEW"
    assert "MULTIPLE_POLICIES_DETECTED" in cached_review.reason_codes


def test_ca1_same_number_exact_and_date_format_echoes_remain_pass(tmp_path):
    """Exact echo and equivalent date-format echo of primary policy stay PASS."""
    for idx, echo_overrides in enumerate(
        (
            {},
            {"effective_date": "01/01/2026", "expiration_date": "01/01/2027"},
        )
    ):
        raw = _clean_ca_dec_payload()
        alt = dict(raw["policy"])
        alt.update(echo_overrides)
        raw["additional_policies"] = [alt]
        provider = _ScriptedProvider(
            [StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP")]
        )
        pipeline = ExtractionPipeline(provider, cache=FileResultCache(tmp_path / f"echo-{idx}"))
        fresh, _, err = pipeline.run(_ca_dec_pdf())
        assert err is None and fresh is not None
        assert "multiple_policies_detected" not in fresh["extraction_audit"]
        assert derive_system_review_from_payload(fresh).disposition == "PASS"
