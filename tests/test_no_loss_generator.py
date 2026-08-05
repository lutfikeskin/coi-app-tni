from __future__ import annotations

import inspect
from datetime import date

import fitz

from modules.no_loss.generator import (
    CANCELLATION_DATE_FIELD,
    CARRIER_FIELD,
    NAIC_FIELD,
    NAMED_INSURED_FIELDS,
    POLICY_NUMBER_FIELD,
    NoLossGenerator,
    build_no_loss_fields,
    layout_named_insured_lines,
    safe_no_loss_pdf_filename,
)
from views.coi.policy_picker import render_coi_policy_picker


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


def test_layout_named_insured_puts_address_under_short_name():
    lines = layout_named_insured_lines(
        {
            "insured_name": "ACME TRUCKING LLC",
            "insured_address": "100 Main St",
            "insured_city": "Knoxville",
            "insured_state_code": "TN",
            "insured_zip": "37919",
        }
    )
    assert lines == ("ACME TRUCKING LLC", "100 Main St", "Knoxville, TN 37919", "")


def test_build_no_loss_fields_maps_payload_and_formats_date():
    fields = build_no_loss_fields(
        {
            "insured_name": "ACME TRUCKING LLC",
            "insured_address": "100 Main St",
            "insured_city": "Knoxville",
            "insured_state_code": "TN",
            "insured_zip": "37919",
            "carrier_name": "Progressive",
            "policy_number": "POL-123",
            "naic_number": "24260",
            "cancellation_date": date(2026, 8, 5),
        }
    )
    assert fields[NAMED_INSURED_FIELDS[0]] == "ACME TRUCKING LLC"
    assert fields[CARRIER_FIELD] == "Progressive"
    assert fields[POLICY_NUMBER_FIELD] == "POL-123"
    assert fields[NAIC_FIELD] == "24260"
    assert fields[CANCELLATION_DATE_FIELD] == "08/05/2026"


def test_build_no_loss_fields_leaves_cancellation_date_blank_when_missing():
    fields = build_no_loss_fields(
        {
            "insured_name": "ACME TRUCKING LLC",
            "insured_address": "100 Main St",
            "insured_city": "Knoxville",
            "insured_state_code": "TN",
            "insured_zip": "37919",
            "carrier_name": "Progressive",
            "policy_number": "POL-123",
            "naic_number": "24260",
        }
    )
    assert fields[CANCELLATION_DATE_FIELD] == ""


def test_generator_fills_variable_fields_and_keeps_agency_block():
    pdf = NoLossGenerator().generate(
        {
            "insured_name": "ACME TRUCKING LLC",
            "insured_address": "100 Main St",
            "insured_city": "Knoxville",
            "insured_state_code": "TN",
            "insured_zip": "37919",
            "carrier_name": "Progressive Southeastern Insurance Company",
            "policy_number": "POL-123",
            "naic_number": "24260",
            "cancellation_date": date(2026, 8, 5),
        }
    )
    text = _pdf_text(pdf)
    assert "Marble City Insurance" in text
    assert "ACME TRUCKING LLC" in text
    assert "100 Main St" in text
    assert "Progressive Southeastern Insurance Company" in text
    assert "POL-123" in text
    assert "24260" in text
    assert "08/05/2026" in text
    assert _widget_count(pdf) == 0


def test_safe_no_loss_pdf_filename_strips_unsafe_characters():
    filename = safe_no_loss_pdf_filename('ACME / "LLC"', "POL:123")
    assert filename == "Statement of No Loss - ACME LLC - POL 123.pdf"


def test_policy_picker_accepts_isolated_search_key():
    signature = inspect.signature(render_coi_policy_picker)
    assert signature.parameters["search_key"].default == "coi_policy_search"
