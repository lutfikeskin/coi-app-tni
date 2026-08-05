from __future__ import annotations

from datetime import date
from io import BytesIO

from pypdf import PdfReader

from modules.cancellation.generator import (
    AGENCY_CODE_FIELD,
    CANCEL_DATE_FIELD,
    CANCEL_TIME_AM_FIELD,
    CANCEL_TIME_FIELD,
    CANCELLATION_REQUEST_FIELD,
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
    PRODUCER_ADDRESS_FIELD,
    PRODUCER_NAME_FIELD,
    CancellationGenerator,
    agency_code_for_carrier,
    build_cancellation_fields,
    format_policy_type_label,
    safe_cancellation_pdf_filename,
)


def _field_value(fields: dict, name: str) -> str:
    value = fields[name].get("/V")
    return "" if value is None else str(value)


def test_format_policy_type_label_is_pretty():
    assert format_policy_type_label("commercial_auto") == "Commercial Auto"
    assert format_policy_type_label("personal_auto") == "Personal Auto"
    assert format_policy_type_label("general_liability") == "General Liability"
    assert format_policy_type_label("motor_truck_cargo") == "Motor Truck Cargo"
    assert format_policy_type_label("bop") == "BOP"
    assert format_policy_type_label("unknown") == ""
    assert format_policy_type_label(None) == ""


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
            "policy_type": "commercial_auto",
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
    assert fields[POLICY_TYPE_FIELD] == "Commercial Auto"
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
            "policy_type": "personal_auto",
            "effective_date": "2026-03-01",
            "expiration_date": "2027-03-01",
            "cancellation_date": date(2026, 8, 5),
        }
    )
    fields = PdfReader(BytesIO(pdf)).get_fields()
    assert "Marble City Insurance" in _field_value(fields, PRODUCER_NAME_FIELD)
    assert "6700 Baum Drive" in _field_value(fields, PRODUCER_ADDRESS_FIELD)
    assert _field_value(fields, AGENCY_CODE_FIELD) == "G03557"
    assert _field_value(fields, INSURER_NAME_FIELD) == "GEICO"
    assert _field_value(fields, NAIC_FIELD) == "22063"
    assert _field_value(fields, POLICY_TYPE_FIELD) == "Personal Auto"
    assert _field_value(fields, NAMED_INSURED_NAME_FIELD) == "ACME TRUCKING LLC"
    assert _field_value(fields, NAMED_INSURED_ADDRESS_FIELD) == "100 Main St"
    assert _field_value(fields, NAMED_INSURED_CITY_FIELD) == "Knoxville"
    assert _field_value(fields, POLICY_NUMBER_FIELD) == "POL-123"
    assert _field_value(fields, FORM_DATE_FIELD) == "08/05/2026"
    assert _field_value(fields, CANCEL_DATE_FIELD) == "08/05/2026"
    assert _field_value(fields, CANCEL_TIME_FIELD) in {"", "None"}
    assert _field_value(fields, CANCEL_TIME_AM_FIELD) in {"", "None", "/Off", "Off"}
    assert _field_value(fields, POLICY_EFFECTIVE_FIELD) == "03/01/2026"
    assert _field_value(fields, POLICY_EXPIRATION_FIELD) == "03/01/2027"
    assert _field_value(fields, CANCELLATION_REQUEST_FIELD) in {"/1", "1", "/Yes"}
    assert _field_value(fields, DISTRIBUTION_NAME_FIELD) == "ACME TRUCKING LLC"
    assert _field_value(fields, DISTRIBUTION_ADDRESS_FIELD) == "100 Main St"
    assert _field_value(fields, DISTRIBUTION_CITY_FIELD) == "Knoxville"
    assert _field_value(fields, DISTRIBUTION_STATE_FIELD) == "TN"
    assert _field_value(fields, DISTRIBUTION_ZIP_FIELD) == "37919"
    assert _field_value(fields, DISTRIBUTION_INSURED_INDICATOR_FIELD) in {"/1", "1", "/Yes"}
    assert _field_value(fields, "F[0].P1[0].Insurer_MailingAddress_AddressLineOne_A[0]") in {"", "None"}
    assert _field_value(fields, "F[0].P1[0].NamedInsured_Signature_A[0]") in {"", "None"}


def test_other_carrier_leaves_agency_code_blank():
    fields = build_cancellation_fields(
        {
            "carrier_name": "Coverwell",
            "policy_type": "commercial_package",
            "cancellation_date": date(2026, 8, 5),
        }
    )
    assert fields[AGENCY_CODE_FIELD] == ""
    assert fields[INSURER_NAME_FIELD] == "Coverwell"
    assert fields[POLICY_TYPE_FIELD] == "Commercial Package"


def test_safe_cancellation_pdf_filename_strips_unsafe_characters():
    filename = safe_cancellation_pdf_filename('ACME / "LLC"', "POL:123")
    assert filename == "Cancellation - ACME LLC - POL 123.pdf"
