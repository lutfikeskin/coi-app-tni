"""Provider-free unit tests for field evidence and observe-only grounding."""

from __future__ import annotations

import pytest

from policyextract.pipeline.extraction_evidence import (
    FieldEvidence,
    build_field_evidence,
    evaluate_field_grounding,
)
from policyextract.products.commercial_auto.validators import validate_commercial_auto
from policyextract.validation import derive_system_review_disposition


class _StubPdfProcessor:
    def __init__(self, pages: list[str]):
        self._pages = pages

    def get_page_count(self) -> int:
        return len(self._pages)

    def extract_text(self, page_indices: list[int]) -> str:
        return "\n".join(
            self._pages[index] for index in page_indices if 0 <= index < len(self._pages)
        )


def _base_result(**policy_overrides):
    policy = {
        "carrier_name": "Example Mutual Insurance Company",
        "policy_number": "CA-0000001",
        "effective_date": "2026-01-05",
        "expiration_date": "2027-01-05",
        "insured_name": "Example Trucking LLC",
        "naic_number": "12345",
        "premium": "$2,500.00",
    }
    policy.update(policy_overrides)
    return {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
        },
        "policy": policy,
        "vehicles": [{"vin": "1HGCM82633A004352", "year": 2022}],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
            }
        ],
        "extraction_audit": {"rejected_coverages": []},
    }


def test_build_field_evidence_preserves_exact_matches_and_attaches_grounding():
    processor = _StubPdfProcessor(
        [
            (
                "COMMERCIAL AUTO DECLARATIONS\n"
                "Example Mutual Insurance Company NAIC 12345\n"
                "Policy Number: CA-0000001\n"
                "Named Insured: Example Trucking LLC\n"
                "Policy Period: 01/05/2026 to 01/05/2027\n"
                "Total Premium $2,500.00\n"
            ),
            "SCHEDULE OF VEHICLES\nUnit 1 VIN: 1HGCM82633A004352\n",
        ]
    )
    result = _base_result()

    evidence = build_field_evidence(processor, result)

    # Existing exact-match evidence structure stays intact.
    assert evidence["policy_number"][0]["source"] == "local_exact_match"
    assert evidence["policy_number"][0]["page_number"] == 1
    assert "Total Premium $2,500.00" in evidence["premium"][0]["matched_text"]

    # Grounding metadata is attached observe-only without echoing raw values.
    grounding = result["extraction_audit"]["field_grounding"]
    assert grounding["text_available"] is True
    assert grounding["summary"] == {"found": 5, "not_found": 0, "uncheckable": 0}
    by_field = {row["field"]: row for row in grounding["fields"]}
    assert by_field["policy_number"]["status"] == "found"
    assert by_field["effective_date"]["status"] == "found"
    assert by_field["effective_date"]["method"] == "date_normalized"
    assert by_field["expiration_date"]["status"] == "found"
    assert by_field["insured_name"]["status"] == "found"
    assert by_field["vehicles[0].vin"] == {
        "field": "vehicles[0].vin",
        "status": "found",
        "page_number": 2,
        "method": "exact",
    }
    assert "quality_flags" not in result["extraction_audit"]
    serialized = str(grounding)
    for sentinel in ("CA-0000001", "1HGCM82633A004352", "Example Trucking LLC"):
        assert sentinel not in serialized


@pytest.mark.parametrize(
    "printed_dates",
    [
        "Policy Period 01/05/2026 - 01/05/2027",
        "Effective 1/5/26 Expires 1/5/27",
        "From Jan 5, 2026 to Jan 5, 2027",
        "Effective January 05, 2026 through January 05, 2027",
        "Term: 05-Jan-2026 to 05-Jan-2027",
        "Dates 2026/01/05 to 2027/01/05",
    ],
)
def test_grounding_normalizes_date_formats(printed_dates):
    processor = _StubPdfProcessor(
        [f"COMMERCIAL AUTO\nPolicy CA-0000001\nExample Trucking LLC\n{printed_dates}\n"]
    )
    result = _base_result()
    result["vehicles"] = []

    grounding = evaluate_field_grounding(processor, result)
    by_field = {row["field"]: row for row in grounding["fields"]}

    assert by_field["effective_date"]["status"] == "found"
    assert by_field["expiration_date"]["status"] == "found"


def test_grounding_date_boundaries_prevent_partial_digit_false_positives():
    processor = _StubPdfProcessor(
        [
            "COMMERCIAL AUTO\nPolicy CA-0000001\nExample Trucking LLC\nTerm 11/05/2026 to 11/05/2027\n"
        ]
    )
    result = _base_result(effective_date="2026-01-05", expiration_date="2027-01-05")
    result["vehicles"] = []

    grounding = evaluate_field_grounding(processor, result)
    by_field = {row["field"]: row for row in grounding["fields"]}

    assert by_field["effective_date"]["status"] == "not_found"
    assert by_field["expiration_date"]["status"] == "not_found"


def test_grounding_normalizes_policy_number_vin_and_insured_name():
    processor = _StubPdfProcessor(
        [
            (
                "DECLARATIONS PAGE\n"
                "Policy No: CA 0000 001\n"
                "Insured: EXAMPLE TRUCKING, L.L.C.\n"
                "Period: 01/05/2026 - 01/05/2027\n"
                "VIN: 1HGCM-82633-A004352\n"
            )
        ]
    )
    result = _base_result()

    grounding = evaluate_field_grounding(processor, result)
    assert grounding["summary"] == {"found": 5, "not_found": 0, "uncheckable": 0}


def test_grounding_flags_missing_values_in_native_text_observe_only():
    processor = _StubPdfProcessor(
        [
            (
                "COMMERCIAL AUTO POLICY DECLARATIONS\n"
                "Policy Number: DIFFERENT-999\n"
                "Named Insured: Other Freight Corp\n"
                "Period: 03/01/2026 to 03/01/2027\n"
            )
        ]
    )
    result = _base_result()

    build_field_evidence(processor, result)

    grounding = result["extraction_audit"]["field_grounding"]
    assert grounding["text_available"] is True
    assert grounding["summary"] == {"found": 0, "not_found": 5, "uncheckable": 0}
    flags = result["extraction_audit"]["quality_flags"]
    assert "grounding_not_found:policy_number" in flags
    assert "grounding_not_found:effective_date" in flags
    assert "grounding_not_found:expiration_date" in flags
    assert "grounding_not_found:insured_name" in flags
    assert "grounding_not_found:vehicles[0].vin" in flags
    # High-precision critical fields missing in native text route to REVIEW, never BLOCK.
    validation = validate_commercial_auto(result)
    assert {(f.code, f.severity, f.field_path) for f in validation} == {
        ("UNGROUNDED_CRITICAL_FIELD", "WARNING", "policy.policy_number"),
        ("UNGROUNDED_CRITICAL_FIELD", "WARNING", "policy.insured_name"),
    }
    assert derive_system_review_disposition(True, validation).disposition == "REVIEW"


def test_scanned_pdf_marks_grounding_uncheckable_and_never_blocks():
    processor = _StubPdfProcessor(["", "   "])
    result = _base_result()

    build_field_evidence(processor, result)

    grounding = result["extraction_audit"]["field_grounding"]
    assert grounding["text_available"] is False
    assert grounding["summary"] == {"found": 0, "not_found": 0, "uncheckable": 5}
    assert all(
        row["status"] == "uncheckable" and row["method"] == "no_native_text"
        for row in grounding["fields"]
    )
    assert result["extraction_audit"]["quality_flags"] == ["grounding_uncheckable_no_text"]

    # Scanned docs require operator REVIEW (SCANNED_DOCUMENT_UNGROUNDED) and never BLOCK.
    validation = validate_commercial_auto(result)
    assert [(f.code, f.severity) for f in validation] == [
        ("SCANNED_DOCUMENT_UNGROUNDED", "WARNING")
    ]
    assert derive_system_review_disposition(True, validation).disposition == "REVIEW"


def test_field_evidence_dataclass_rejects_invalid_status():
    with pytest.raises(ValueError, match="Unsupported grounding status"):
        FieldEvidence(field="policy_number", status="guessed")
