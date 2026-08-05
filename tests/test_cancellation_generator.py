from __future__ import annotations

from datetime import date

import fitz

from modules.cancellation.generator import (
    AGENCY_CODE_FIELD,
    CANCEL_DATE_FIELD,
    CANCEL_TIME_AM_FIELD,
    CANCEL_TIME_FIELD,
    DISTRIBUTION_ADDRESS_FIELD,
    DISTRIBUTION_CITY_FIELD,
    DISTRIBUTION_INSURED_INDICATOR_FIELD,
    DISTRIBUTION_NAME_FIELD,
    DISTRIBUTION_STATE_FIELD,
    DISTRIBUTION_ZIP_FIELD,
    FORM_DATE_FIELD,
    INSURER_NAME_FIELD,
    NAIC_FIELD,
    NAMED_INSURED_ADDRESS_FIELD,
    NAMED_INSURED_CITY_FIELD,
    NAMED_INSURED_NAME_FIELD,
    NAMED_INSURED_STATE_FIELD,
    NAMED_INSURED_ZIP_FIELD,
    POLICY_EFFECTIVE_FIELD,
    POLICY_EXPIRATION_FIELD,
    POLICY_NUMBER_FIELD,
    POLICY_TYPE_FIELD,
    CancellationGenerator,
    agency_code_for_carrier,
    build_cancellation_fields,
    default_account_type_label,
    safe_cancellation_pdf_filename,
)


def _pdf_text(pdf_bytes: bytes) -> str:
    doc = fitz.open("pdf", pdf_bytes)
    try:
        return "\n".join(page.get_text() for page in doc)
    finally:
        doc.close()


def _widget_count(pdf_bytes: bytes) -> int:
    doc = fitz.open("pdf", pdf_bytes)
    try:
        return sum(1 for page in doc for _ in (page.widgets() or []))
    finally:
        doc.close()


def test_default_account_type_label():
    assert default_account_type_label("commercial") == "Commercial"
    assert default_account_type_label("Personal") == "Personal"
    assert default_account_type_label(None) == "Commercial"
    assert default_account_type_label("") == "Commercial"


def test_agency_code_for_progressive_geico_and_other():
    assert agency_code_for_carrier("Progressive Southeastern Insurance Company") == "03FNB"
    assert agency_code_for_carrier("GEICO Marine") == "G03557"
    assert agency_code_for_carrier("Coverwell") == ""
    assert agency_code_for_carrier("Acme Underwriters", "Progressive") == "03FNB"


def test_build_cancellation_fields_maps_payload():
    fields = build_cancellation_fields(
        {
            "insured_name": "ACME TRUCKING LLC",
            "insured_address": "100 Main St",
            "insured_city": "Knoxville",
            "insured_state_code": "TN",
            "insured_zip": "37919",
            "carrier_name": "Progressive Southeastern Insurance Company",
            "display_carrier_name": "Progressive",
            "policy_number": "POL-123",
            "naic_number": "24260",
            "policy_type": "Commercial",
            "effective_date": date(2026, 1, 15),
            "expiration_date": date(2027, 1, 15),
            "cancellation_date": date(2026, 8, 5),
        }
    )
    assert fields[FORM_DATE_FIELD] == "08/05/2026"
    assert fields[CANCEL_DATE_FIELD] == "08/05/2026"
    assert CANCEL_TIME_FIELD not in fields
    assert CANCEL_TIME_AM_FIELD not in fields
    assert fields[AGENCY_CODE_FIELD] == "03FNB"
    assert fields[INSURER_NAME_FIELD] == "Progressive Southeastern Insurance Company"
    assert fields[NAIC_FIELD] == "24260"
    assert fields[POLICY_TYPE_FIELD] == "Commercial"
    assert fields[NAMED_INSURED_NAME_FIELD] == "ACME TRUCKING LLC"
    assert fields[NAMED_INSURED_ADDRESS_FIELD] == "100 Main St"
    assert fields[NAMED_INSURED_CITY_FIELD] == "Knoxville"
    assert fields[NAMED_INSURED_STATE_FIELD] == "TN"
    assert fields[NAMED_INSURED_ZIP_FIELD] == "37919"
    assert fields[POLICY_NUMBER_FIELD] == "POL-123"
    assert fields[POLICY_EFFECTIVE_FIELD] == "01/15/2026"
    assert fields[POLICY_EXPIRATION_FIELD] == "01/15/2027"
    assert fields[DISTRIBUTION_NAME_FIELD] == "ACME TRUCKING LLC"
    assert fields[DISTRIBUTION_ADDRESS_FIELD] == "100 Main St"
    assert fields[DISTRIBUTION_CITY_FIELD] == "Knoxville"
    assert fields[DISTRIBUTION_STATE_FIELD] == "TN"
    assert fields[DISTRIBUTION_ZIP_FIELD] == "37919"
    assert fields[DISTRIBUTION_INSURED_INDICATOR_FIELD] == "/1"


def test_generator_fills_variable_fields_and_keeps_producer_block():
    pdf = CancellationGenerator().generate(
        {
            "insured_name": "ACME TRUCKING LLC",
            "insured_address": "100 Main St",
            "insured_city": "Knoxville",
            "insured_state_code": "TN",
            "insured_zip": "37919",
            "carrier_name": "GEICO",
            "policy_number": "POL-123",
            "naic_number": "22063",
            "policy_type": "Personal",
            "effective_date": "2026-03-01",
            "expiration_date": "2027-03-01",
            "cancellation_date": date(2026, 8, 5),
        }
    )
    text = _pdf_text(pdf)
    assert "Marble City Insurance" in text
    assert "6700 Baum Drive" in text
    assert "G03557" in text
    assert "GEICO" in text
    assert "22063" in text
    assert "Personal" in text
    assert "ACME TRUCKING LLC" in text
    assert "100 Main St" in text
    assert "Knoxville" in text
    assert "POL-123" in text
    assert "08/05/2026" in text
    assert "03/01/2026" in text
    assert "03/01/2027" in text
    assert _widget_count(pdf) == 0


def test_other_carrier_leaves_agency_code_blank():
    fields = build_cancellation_fields(
        {
            "carrier_name": "Coverwell",
            "policy_type": "Commercial",
            "cancellation_date": date(2026, 8, 5),
        }
    )
    assert fields[AGENCY_CODE_FIELD] == ""
    assert fields[INSURER_NAME_FIELD] == "Coverwell"
    assert fields[POLICY_TYPE_FIELD] == "Commercial"


def test_safe_cancellation_pdf_filename_strips_unsafe_characters():
    filename = safe_cancellation_pdf_filename('ACME / "LLC"', "POL:123")
    assert filename == "Cancellation - ACME LLC - POL 123.pdf"
