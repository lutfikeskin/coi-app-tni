"""Provider-free regression tests for CA-11 (P0-5: >10-page US policy packets)."""

from __future__ import annotations

import io
import json

import pypdf
import pytest

from core.application.errors import UnsupportedMediaError as AppUnsupportedMediaError
from core.application.pdf_upload import DEFAULT_MAX_PDF_PAGES, validate_pdf_structure
from policyextract import Disposition, Extractor, ExtractorConfig, PageLimitExceeded
from policyextract.pdf.ops import PdfProcessor
from policyextract.pdf.packet_triage import triage_packet_pages
from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
    TokenUsage,
)
from policyextract.testing import build_text_pdf
from policyextract.validation import derive_system_review_disposition
from web.presenters.process_policies_decision import SYSTEM_REASON_LABELS


def _multi_page_text_pdf(pages_lines: list[list[str]]) -> bytes:
    """Build a multi-page native-text PDF with deterministic text on each page."""
    writer = pypdf.PdfWriter()
    for lines in pages_lines:
        if lines:
            one_page = pypdf.PdfReader(io.BytesIO(build_text_pdf(lines)))
            writer.add_page(one_page.pages[0])
        else:
            writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _synthetic_25_page_us_packet() -> bytes:
    """25-page US Commercial Auto packet:
    - Pages 1-4 (0..3): Declarations
    - Pages 5-12 (4..11): Vehicle / Coverage Schedules
    - Pages 13-22 (12..21): Standard ISO boilerplate form text & conditions
    - Pages 23-25 (22..24): Limit-changing endorsements
    """
    pages: list[list[str]] = []
    # Pages 1-4: Declarations
    pages.append(
        [
            "BUSINESS AUTO DECLARATIONS",
            "Commercial Auto Policy",
            "Policy Number: CA-PKT-25001",
            "Named Insured: Summit Freight Logistics LLC",
            "Carrier: Progressive Commercial",
            "Policy Period: 01/01/2026 to 01/01/2027",
            "Total Annual Premium: $14,500.00",
        ]
    )
    pages.append(
        [
            "BUSINESS AUTO DECLARATIONS - SCHEDULE OF COVERAGES",
            "Policy Number: CA-PKT-25001",
            "Combined Single Limit Auto Liability: $1,000,000",
            "Motor Truck Cargo Limit: $100,000 Deductible: $1,000",
        ]
    )
    pages.append(
        [
            "COMMERCIAL AUTO DECLARATIONS - ITEM TWO",
            "Policy Number: CA-PKT-25001",
            "Uninsured Motorists Bodily Injury: $1,000,000",
            "Physical Damage Comprehensive Deductible: $1,000",
            "Physical Damage Collision Deductible: $1,000",
        ]
    )
    pages.append(
        [
            "COMMON POLICY DECLARATIONS",
            "Policy Number: CA-PKT-25001",
            "Named Insured: Summit Freight Logistics LLC",
            "Underwriter: United Financial Casualty Company",
            "NAIC: 11770",
        ]
    )
    # Pages 5-12: Vehicle / Driver Schedules
    for idx in range(1, 9):
        pages.append(
            [
                f"SCHEDULE OF COVERED AUTOS YOU OWN - PAGE {idx}",
                f"Unit #{idx}: 2024 FREIGHTLINER CASCADIA",
                f"VIN: 1FUJHHDR{idx}RLAA000{idx}",
                "Covered Auto Symbol: 7  Stated Amount: $125,000",
                "Comp Deductible: $1,000  Coll Deductible: $1,000",
            ]
        )
    # Pages 13-22: Standard boilerplate policy form text & notices
    for idx in range(1, 11):
        pages.append(
            [
                "COMMERCIAL AUTO COVERAGE FORM CA 00 01",
                f"SECTION II - COVERED AUTOS LIABILITY COVERAGE (PAGE {idx})",
                "Various provisions in this policy restrict coverage.",
                "Read the entire policy carefully to determine rights and duties.",
                "COMMON POLICY CONDITIONS AND DEFINITIONS",
                "Nuclear Energy Liability Exclusion and general terms apply.",
            ]
        )
    # Pages 23-25: Limit-changing endorsements
    pages.append(
        [
            "THIS ENDORSEMENT CHANGES THE POLICY. PLEASE READ IT CAREFULLY.",
            "ENDORSEMENT FOR MOTOR CARRIER POLICIES OF INSURANCE MCS-90",
            "Policy Number: CA-PKT-25001",
            "Limit of Insurance: $1,000,000 Public Liability",
        ]
    )
    pages.append(
        [
            "THIS ENDORSEMENT CHANGES THE POLICY. PLEASE READ IT CAREFULLY.",
            "FORM CA 99 48 POLLUTION LIABILITY - BROADENED COVERAGE",
            "Change in Limits: $1,000,000 per accident",
        ]
    )
    pages.append(
        [
            "THIS ENDORSEMENT CHANGES THE POLICY. PLEASE READ IT CAREFULLY.",
            "ADDITIONAL INSURED AND WAIVER OF SUBROGATION ENDORSEMENT",
            "Primary and Noncontributory applies where required by contract.",
        ]
    )
    assert len(pages) == 25
    return _multi_page_text_pdf(pages)


class _RecordingProvider:
    """Minimal provider double that records uploaded PDF bytes and returns a clean payload."""

    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.uploaded_bytes: list[bytes] = []
        self.uploaded_page_counts: list[int] = []

    def upload_document(self, file_bytes: bytes):
        self.uploaded_bytes.append(file_bytes)
        self.uploaded_page_counts.append(len(pypdf.PdfReader(io.BytesIO(file_bytes)).pages))
        return OpaqueDocumentReference(f"doc-{len(self.uploaded_bytes)}")

    def delete_document(self, document) -> None:
        return None

    def generate_structured(self, request) -> StructuredGenerationResult:
        if request.request_type == "classification":
            text = json.dumps(
                {
                    "document_type": "declarations_page",
                    "policy_type": "commercial_auto",
                    "confidence": "high",
                    "signals": ["commercial auto declarations"],
                }
            )
        else:
            text = json.dumps(self.payload)
        return StructuredGenerationResult(
            text=text,
            usage=TokenUsage(input_tokens=100, cached_input_tokens=0, output_tokens=50),
            model_version="fake-1",
            finish_reason="STOP",
        )

    def last_call_retries(self) -> int:
        return 0

    def retries_for(self, correlation_id: str) -> int:
        return 0


def _clean_commercial_auto_payload() -> dict:
    return {
        "policy": {
            "policy_number": "CA-PKT-25001",
            "insured_name": "Summit Freight Logistics LLC",
            "carrier_name": "Progressive Commercial",
            "underwriter_name": "United Financial Casualty Company",
            "naic_number": "11770",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "premium": "$14,500.00",
        },
        "compliance": {
            "mcs90": "YES",
        },
        "vehicles": [
            {
                "year": 2024,
                "make": "FREIGHTLINER",
                "model": "CASCADIA",
                "vin": "1HGCM82633A004352",
                "vehicle_type": "tractor",
            }
        ],
        "drivers": [],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "type": "Auto Liability",
                "limits": {"combined_single_limit": 1000000},
                "deductible": None,
            },
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "family": "cargo",
                "type": "Motor Truck Cargo",
                "limits": {"per_occurrence": 100000},
                "deductible": 1000,
            },
            {
                "coverage_code": "UM_BI",
                "family": "uninsured_motorist",
                "type": "Uninsured Motorists Bodily Injury",
                "limits": {"combined_single_limit": 1000000},
                "deductible": None,
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "type": "Comprehensive",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": "1HGCM82633A004352",
            },
            {
                "coverage_code": "COLL",
                "family": "physical_damage",
                "type": "Collision",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": "1HGCM82633A004352",
            },
        ],
    }


def test_p05_default_config_accepts_up_to_50_pages_with_10_page_model_budget():
    config = ExtractorConfig()
    assert DEFAULT_MAX_PDF_PAGES == 50
    assert config.max_pages == 50
    assert config.max_model_pages == 10
    assert "TRUNCATED_PACKET_REVIEW" in SYSTEM_REASON_LABELS


def test_p05_triage_selects_declarations_endorsements_and_schedules_over_boilerplate():
    pdf = _synthetic_25_page_us_packet()
    processor = PdfProcessor(pdf)
    triage = triage_packet_pages(processor, max_model_pages=10)

    assert triage.original_page_count == 25
    assert triage.sliced is True
    assert triage.selection_mode == "native_triage"
    assert len(triage.selected_indices) == 10
    assert len(triage.omitted_indices) == 15
    assert list(triage.selected_indices) == sorted(triage.selected_indices)

    selected_1based = set(triage.audit_metadata()["selected_pages"])
    # All 4 Declarations pages (1..4) and all 3 limit-changing Endorsement pages (23..25) kept.
    assert {1, 2, 3, 4}.issubset(selected_1based)
    assert {23, 24, 25}.issubset(selected_1based)
    # Zero boilerplate form pages (13..22) selected when schedules (5..12) exist.
    assert selected_1based.isdisjoint(set(range(13, 23)))
    assert len(selected_1based & set(range(5, 13))) == 3


def test_p05_25_page_packet_extracts_within_budget_and_flags_truncated_packet_review(tmp_path):
    pdf = _synthetic_25_page_us_packet()
    provider = _RecordingProvider(_clean_commercial_auto_payload())
    from policyextract.hooks import FileResultCache

    cache = FileResultCache(tmp_path / "cache")
    extractor = Extractor(provider=provider, cache=cache)

    result = extractor.extract(pdf)
    finding_codes = {f.code for f in result.findings}
    assert result.disposition == Disposition.REVIEW
    assert "TRUNCATED_PACKET_REVIEW" in finding_codes
    assert provider.uploaded_page_counts == [10]

    audit = result.payload["extraction_audit"]
    assert "packet_pages_omitted" in (audit.get("quality_flags") or [])
    assert audit["packet_triage"]["original_page_count"] == 25
    assert audit["packet_triage"]["selected_page_count"] == 10
    assert audit["packet_triage"]["omitted_page_count"] == 15
    assert audit["packet_triage"]["selection_mode"] == "native_triage"

    # Cache hit must preserve TRUNCATED_PACKET_REVIEW (never drift REVIEW -> PASS).
    cached = extractor.extract(pdf)
    assert cached.usage.provider_calls == 0
    assert cached.disposition == Disposition.REVIEW
    assert "TRUNCATED_PACKET_REVIEW" in {f.code for f in cached.findings}
    assert len(provider.uploaded_bytes) == 1

    # Shared web disposition helper agrees.
    web_review = derive_system_review_disposition(cached.payload)
    assert web_review.disposition == "REVIEW"
    assert "TRUNCATED_PACKET_REVIEW" in web_review.reason_codes


def test_p05_scanned_over_10_page_packet_flags_both_scanned_and_truncated():
    scanned_15 = _multi_page_text_pdf([[] for _ in range(15)])
    provider = _RecordingProvider(_clean_commercial_auto_payload())
    extractor = Extractor(provider=provider)

    result = extractor.extract(scanned_15)
    finding_codes = {f.code for f in result.findings}
    assert provider.uploaded_page_counts == [10]
    assert result.disposition == Disposition.REVIEW
    assert "TRUNCATED_PACKET_REVIEW" in finding_codes
    assert "SCANNED_DOCUMENT_UNGROUNDED" in finding_codes
    assert result.payload["extraction_audit"]["packet_triage"]["selection_mode"] == (
        "scanned_leading_pages"
    )


def test_p05_over_50_page_pdf_still_raises_page_limit_exceeded():
    oversize_51 = _multi_page_text_pdf([[] for _ in range(51)])
    provider = _RecordingProvider(_clean_commercial_auto_payload())
    extractor = Extractor(provider=provider)

    with pytest.raises(PageLimitExceeded, match="contains 51 pages.*maximum is 50 pages"):
        extractor.extract(oversize_51)
    assert provider.uploaded_bytes == []

    with pytest.raises(AppUnsupportedMediaError, match="contains 51 pages.*maximum is 50 pages"):
        validate_pdf_structure(oversize_51)


def test_p05_ten_page_packet_stays_unsliced_without_truncated_review():
    pages = [
        [
            "BUSINESS AUTO DECLARATIONS",
            "Commercial Auto Policy",
            "Policy Number: CA-PKT-25001",
            "Named Insured: Summit Freight Logistics LLC",
            "Carrier: Progressive Commercial",
            "Policy Period: 01/01/2026 to 01/01/2027",
            "Total Annual Premium: $14,500.00",
            "Combined Single Limit Auto Liability: $1,000,000",
            "Motor Truck Cargo Limit: $100,000 Deductible: $1,000",
            "Uninsured Motorists Bodily Injury: $1,000,000",
            "Comprehensive Deductible: $1,000  Collision Deductible: $1,000",
        ]
    ] + [[f"Schedule continuation page {idx}"] for idx in range(2, 11)]
    pdf = _multi_page_text_pdf(pages)
    provider = _RecordingProvider(_clean_commercial_auto_payload())
    extractor = Extractor(provider=provider)

    result = extractor.extract(pdf)
    assert provider.uploaded_bytes == [pdf]
    assert provider.uploaded_page_counts == [10]
    assert "TRUNCATED_PACKET_REVIEW" not in {f.code for f in result.findings}
    assert "packet_triage" not in (result.payload.get("extraction_audit") or {})
    assert result.disposition == Disposition.PASS


def test_p05_cover_letter_plus_late_declarations_still_routes_without_llm_classifier():
    pages: list[list[str]] = [
        [
            "IMPORTANT NOTICE TO POLICYHOLDERS",
            "Thank you for insuring with us. Please keep this packet for your records.",
            "Privacy Notice and Table of Contents",
        ]
    ]
    pages.append(
        [
            "BUSINESS AUTO DECLARATIONS",
            "Commercial Auto Policy",
            "Policy Number: CA-PKT-25001",
            "Named Insured: Summit Freight Logistics LLC",
            "Carrier: Progressive Commercial",
            "Policy Period: 01/01/2026 to 01/01/2027",
            "Total Annual Premium: $14,500.00",
            "Combined Single Limit Auto Liability: $1,000,000",
        ]
    )
    for idx in range(3, 14):
        pages.append(
            [
                "COMMERCIAL AUTO COVERAGE FORM CA 00 01",
                f"SECTION III - CONDITIONS PAGE {idx}",
                "Common policy conditions and definitions.",
            ]
        )
    pages.append(
        [
            "THIS ENDORSEMENT CHANGES THE POLICY. PLEASE READ IT CAREFULLY.",
            "ENDORSEMENT FOR MOTOR CARRIER POLICIES OF INSURANCE MCS-90",
            "Limit of Insurance: $1,000,000",
        ]
    )
    pdf = _multi_page_text_pdf(pages)
    processor = PdfProcessor(pdf)
    triage = triage_packet_pages(processor, max_model_pages=10)
    selected_1based = triage.audit_metadata()["selected_pages"]
    assert 2 in selected_1based
    assert 14 in selected_1based
    assert len(selected_1based) == 10

    provider = _RecordingProvider(_clean_commercial_auto_payload())
    result = Extractor(provider=provider).extract(pdf)
    assert result.disposition == Disposition.REVIEW
    assert "TRUNCATED_PACKET_REVIEW" in {f.code for f in result.findings}
    assert provider.uploaded_page_counts == [10]
