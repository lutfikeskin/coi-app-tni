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


def _synthetic_25_page_packet_with_late_evidence() -> bytes:
    """25-page packet where unique policy/VIN/coverage evidence sits on pages 23-25.

    - Pages 1-3 (0..2): Declarations overview (kept)
    - Pages 4-15 (3..14): Standard ISO boilerplate (12 pages, omitted)
    - Pages 16-22 (15..21): Schedules (7 pages; 4 kept, 3 omitted)
    - Page 23 (22): Declarations summary with unique policy number, insured, dates, premium (kept)
    - Page 24 (23): Endorsement / schedule with unique VIN (kept)
    - Page 25 (24): Endorsement mentioning Motor Truck Cargo (kept)
    """
    pages: list[list[str]] = [
        [
            "BUSINESS AUTO DECLARATIONS",
            "Commercial Auto Policy",
            "Carrier: Progressive Commercial",
            "Combined Single Limit Auto Liability: $1,000,000",
        ],
        [
            "BUSINESS AUTO DECLARATIONS - SCHEDULE OF COVERAGES",
            "Uninsured Motorists Bodily Injury: $1,000,000",
            "Comprehensive Deductible: $1,000  Collision Deductible: $1,000",
        ],
        [
            "COMMON POLICY DECLARATIONS",
            "Underwriter: United Financial Casualty Company",
            "NAIC: 11770",
        ],
    ]
    for idx in range(4, 16):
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
    for idx in range(1, 8):
        pages.append(
            [
                f"SCHEDULE OF COVERED AUTOS YOU OWN - PAGE {idx}",
                f"Unit #{idx}: 2024 FREIGHTLINER CASCADIA",
                "Covered Auto Symbol: 7  Stated Amount: $125,000",
                "Comp Deductible: $1,000  Coll Deductible: $1,000",
            ]
        )
    # Page 23 (index 22): Declarations item with unique policy fields
    pages.append(
        [
            "BUSINESS AUTO DECLARATIONS - POLICY SUMMARY",
            "Policy Number: CA-LATE-23001",
            "Named Insured: Late Page Carrier Corp",
            "Policy Period: 02/15/2026 to 02/15/2027",
            "Total Annual Premium: $18,250.00",
        ]
    )
    # Page 24 (index 23): Endorsement listing unique VIN
    pages.append(
        [
            "THIS ENDORSEMENT CHANGES THE POLICY. PLEASE READ IT CAREFULLY.",
            "ENDORSEMENT FOR MOTOR CARRIER POLICIES OF INSURANCE MCS-90",
            "Listed Tractor VIN: 1HGCM82633A004352",
            "Limit of Insurance: $1,000,000 Public Liability",
        ]
    )
    # Page 25 (index 24): Endorsement with Motor Truck Cargo text signal
    pages.append(
        [
            "THIS ENDORSEMENT CHANGES THE POLICY. PLEASE READ IT CAREFULLY.",
            "MOTOR TRUCK CARGO LEGAL LIABILITY ENDORSEMENT",
            "Motor Truck Cargo Limit: $100,000 Deductible: $1,000",
        ]
    )
    assert len(pages) == 25
    return _multi_page_text_pdf(pages)


def test_p05_sliced_packet_maps_field_evidence_and_grounding_to_original_pdf_pages():
    from core.application.extraction_review import _field_evidence_entry

    pdf = _synthetic_25_page_packet_with_late_evidence()
    payload = _clean_commercial_auto_payload()
    payload["policy"].update(
        {
            "policy_number": "CA-LATE-23001",
            "insured_name": "Late Page Carrier Corp",
            "effective_date": "2026-02-15",
            "expiration_date": "2027-02-15",
            "premium": "$18,250.00",
        }
    )
    # Omit CARGO_LEGAL_LIAB from coverages so coverage_signal_audit records page 25 (index 24).
    payload["coverages"] = [
        row for row in payload["coverages"] if row["coverage_code"] != "CARGO_LEGAL_LIAB"
    ]
    provider = _RecordingProvider(payload)

    result = Extractor(provider=provider).extract(pdf)
    selected_pages = result.payload["extraction_audit"]["packet_triage"]["selected_pages"]
    assert 23 in selected_pages
    assert 24 in selected_pages
    assert 25 in selected_pages
    assert len(selected_pages) == 10
    # Slice-local positions for pages 23..25 are 8..10, NOT 23..25.
    assert selected_pages.index(23) + 1 < 23

    # field_evidence must carry 1-based page numbers in the ORIGINAL uploaded PDF.
    evidence = result.payload["field_evidence"]
    assert evidence["policy_number"][0]["page_number"] == 23
    assert evidence["insured_name"][0]["page_number"] == 23
    assert evidence["premium"][0]["page_number"] == 23
    assert _field_evidence_entry("policy_number", result.payload)[0] == 23

    # field_grounding must also report 1-based original PDF page numbers.
    grounding_by_field = {
        entry["field"]: entry
        for entry in result.payload["extraction_audit"]["field_grounding"]["fields"]
    }
    assert grounding_by_field["policy_number"]["status"] == "found"
    assert grounding_by_field["policy_number"]["page_number"] == 23
    assert grounding_by_field["effective_date"]["page_number"] == 23
    assert grounding_by_field["expiration_date"]["page_number"] == 23
    assert grounding_by_field["insured_name"]["page_number"] == 23
    assert grounding_by_field["vehicles[0].vin"]["status"] == "found"
    assert grounding_by_field["vehicles[0].vin"]["page_number"] == 24

    # coverage_signal_audit page_index must reflect 0-based original PDF index (24 for page 25).
    cargo_signals = [
        entry
        for entry in result.payload["extraction_audit"].get("coverage_signal_audit", [])
        if entry.get("label") == "CARGO_LEGAL_LIAB"
    ]
    assert cargo_signals
    assert cargo_signals[0]["page_index"] == 24

    # page_dimensions reflects the original 25-page PDF.
    assert len(result.payload["page_dimensions"]) == 25


def test_p05_sliced_packet_targeted_verification_maps_page_numbers_to_original_pdf():
    pdf = _synthetic_25_page_packet_with_late_evidence()
    payload = _clean_commercial_auto_payload()
    payload["policy"].update(
        {
            "policy_number": "CA-LATE-23001",
            "insured_name": "Late Page Carrier Corp",
            "effective_date": "2026-02-15",
            "expiration_date": "2027-02-15",
            "premium": "$18,250.00",
        }
    )
    # Invalid check digit triggers targeted verification for vehicles[0].vin.
    payload["vehicles"][0]["vin"] = "1HGCM82633A004351"

    processor = PdfProcessor(pdf)
    triage = triage_packet_pages(processor, max_model_pages=10)
    slice_page_for_orig_24 = triage.selected_indices.index(23) + 1
    assert slice_page_for_orig_24 != 24

    class _VerifyingProvider(_RecordingProvider):
        def generate_structured(self, request) -> StructuredGenerationResult:
            if request.request_type == "targeted_verification":
                return StructuredGenerationResult(
                    text=json.dumps(
                        [
                            {
                                "target_id": "target-0",
                                "resolution": "CORRECTED",
                                "document_value": "1HGCM82633A004352",
                                "page_number": slice_page_for_orig_24,
                            }
                        ]
                    ),
                    usage=TokenUsage(input_tokens=50, cached_input_tokens=0, output_tokens=30),
                    model_version="fake-1",
                    finish_reason="STOP",
                )
            return super().generate_structured(request)

    provider = _VerifyingProvider(payload)
    result = Extractor(provider=provider).extract(pdf)
    verification = result.payload["verification"]
    assert verification["status"] == "corrected"
    assert verification["corrections"][0]["page_number"] == 24
    assert verification["target_results"][0]["page_number"] == 24


def test_packet_slicing_and_recount_never_open_pypdf_in_host(monkeypatch):
    pdf = _synthetic_25_page_us_packet()
    provider = _RecordingProvider(_clean_commercial_auto_payload())
    reader = pypdf.PdfReader

    def forbidden(*args, **kwargs):
        pytest.fail("The host attempted to parse an untrusted packet")

    with monkeypatch.context() as host:
        host.setattr(pypdf, "PdfReader", forbidden)
        host.setattr(pypdf, "PdfWriter", forbidden)
        # The provider double normally reparses the upload to count pages.
        host.setattr(
            provider,
            "upload_document",
            lambda data: provider.uploaded_bytes.append(data) or OpaqueDocumentReference("doc"),
        )
        Extractor(provider=provider).extract(pdf)
    assert len(reader(io.BytesIO(provider.uploaded_bytes[0])).pages) == 10


def test_slice_enforces_configured_output_byte_limit():
    from policyextract.errors import UnsafePdfError

    processor = PdfProcessor(
        _synthetic_25_page_us_packet(), config=ExtractorConfig(max_file_bytes=128)
    )
    with pytest.raises(UnsafePdfError):
        processor.create_slice([0], strict=True)


def test_slice_resource_refusal_survives_the_pipeline_without_upload(monkeypatch):
    from policyextract.errors import UnsafePdfError
    from policyextract.pdf.sandbox import UNSAFE_PDF_MESSAGE

    def refuse(self, indices):
        raise UnsafePdfError(UNSAFE_PDF_MESSAGE)

    monkeypatch.setattr(PdfProcessor, "_slice_document", refuse)
    provider = _RecordingProvider(_clean_commercial_auto_payload())
    with pytest.raises(UnsafePdfError):
        Extractor(provider=provider).extract(_synthetic_25_page_us_packet())
    assert not provider.uploaded_bytes


def test_p05_slice_failure_fails_closed_without_uploading_full_packet(monkeypatch):
    from policyextract.errors import ExtractionError

    pdf = _synthetic_25_page_us_packet()
    provider = _RecordingProvider(_clean_commercial_auto_payload())

    # Simulate failure at the sandbox boundary.
    def _boom(self, page_indices):
        raise RuntimeError("corrupt xref during slice")

    monkeypatch.setattr(PdfProcessor, "_slice_document", _boom)

    # Strict slicing raises explicitly instead of returning the full document.
    with pytest.raises(ExtractionError):
        PdfProcessor(pdf).create_slice([0, 1], strict=True)

    # Non-strict callers retain existing fallback behavior.
    assert PdfProcessor(pdf).create_slice([0, 1]) == pdf

    # Pipeline fails closed and never uploads the unsliced >10-page PDF.
    with pytest.raises(ExtractionError):
        Extractor(provider=provider).extract(pdf)
    assert provider.uploaded_bytes == []


def test_p05_runner_rejects_unsliced_bytes_returned_by_create_slice(monkeypatch):
    from policyextract.errors import ExtractionError

    pdf = _synthetic_25_page_us_packet()
    provider = _RecordingProvider(_clean_commercial_auto_payload())

    # Even if a subclass/mock returns the full 25-page PDF from create_slice,
    # the runner must verify the sliced page count against model_page_budget.
    monkeypatch.setattr(
        PdfProcessor, "create_slice", lambda self, indices, **kwargs: self.file_bytes
    )

    with pytest.raises(ExtractionError):
        Extractor(provider=provider).extract(pdf)
    assert provider.uploaded_bytes == []


def test_p05_cache_scopes_sliced_results_by_model_page_budget(tmp_path):
    from policyextract.hooks import FileResultCache

    pdf = _synthetic_25_page_us_packet()
    cache = FileResultCache(tmp_path / "cache")
    provider = _RecordingProvider(_clean_commercial_auto_payload())

    # 1. Run with max_model_pages=10 -> sliced, REVIEW with TRUNCATED_PACKET_REVIEW.
    ext_10 = Extractor(provider=provider, cache=cache, config=ExtractorConfig(max_model_pages=10))
    res_10 = ext_10.extract(pdf)
    assert provider.uploaded_page_counts == [10]
    assert res_10.disposition == Disposition.REVIEW
    assert "TRUNCATED_PACKET_REVIEW" in {f.code for f in res_10.findings}

    # 2. Repeat with max_model_pages=10 -> cache hit, REVIEW preserved.
    res_10_hit = ext_10.extract(pdf)
    assert res_10_hit.usage.provider_calls == 0
    assert provider.uploaded_page_counts == [10]
    assert res_10_hit.disposition == Disposition.REVIEW
    assert "TRUNCATED_PACKET_REVIEW" in {f.code for f in res_10_hit.findings}

    # 3. Run with higher budget max_model_pages=15 -> must MISS and upload 15 pages.
    ext_15 = Extractor(provider=provider, cache=cache, config=ExtractorConfig(max_model_pages=15))
    res_15 = ext_15.extract(pdf)
    assert res_15.usage.provider_calls > 0
    assert provider.uploaded_page_counts == [10, 15]
    assert res_15.payload["extraction_audit"]["packet_triage"]["selected_page_count"] == 15
    assert res_15.disposition == Disposition.REVIEW
    assert "TRUNCATED_PACKET_REVIEW" in {f.code for f in res_15.findings}

    # 4. Run with full budget max_model_pages=25 -> must MISS and upload all 25 pages cleanly.
    ext_25 = Extractor(provider=provider, cache=cache, config=ExtractorConfig(max_model_pages=25))
    res_25 = ext_25.extract(pdf)
    assert res_25.usage.provider_calls > 0
    assert provider.uploaded_page_counts == [10, 15, 25]
    assert "packet_triage" not in (res_25.payload.get("extraction_audit") or {})
    assert "TRUNCATED_PACKET_REVIEW" not in {f.code for f in res_25.findings}
    assert res_25.disposition == Disposition.PASS

    # 5. Normal <= max_model_pages PDF shares cache cleanly across budgets.
    short_pages = [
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
    ] + [[f"Schedule continuation page {idx}"] for idx in range(2, 6)]
    short_pdf = _multi_page_text_pdf(short_pages)
    short_provider = _RecordingProvider(_clean_commercial_auto_payload())
    short_10 = Extractor(
        provider=short_provider, cache=cache, config=ExtractorConfig(max_model_pages=10)
    )
    short_25 = Extractor(
        provider=short_provider, cache=cache, config=ExtractorConfig(max_model_pages=25)
    )
    first_short = short_10.extract(short_pdf)
    second_short = short_25.extract(short_pdf)
    assert first_short.disposition == Disposition.PASS
    assert second_short.usage.provider_calls == 0
    assert len(short_provider.uploaded_bytes) == 1
