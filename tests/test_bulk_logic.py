import io
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pypdf

from core.coi_draft_operations import COIDraftOperationResult
from core.services import COIService
from modules.coi import COIGenerator
from modules.coi.generator import (
    _build_other_policy_limit_plan,
    _format_cargo_box_label,
    _format_cargo_left_lines,
    _format_reefer_right_text,
    _gl_acord_indicators,
    _layout_insured_block,
    _load_field_map,
    _load_template_bytes,
    _split_insured_name,
)
from views.coi.bulk_ui import (
    _bulk_review_display_rows,
    _bulk_review_row,
    _merge_bulk_operation_results,
)
from views.create_coi import (
    _build_gmail_compose_url,
    _has_meaningful_limit,
    _money_display,
    _safe_coi_pdf_filename,
)


def test_bulk_review_keeps_skipped_recipient_and_merges_detached_result():
    rows = [
        _bulk_review_row(
            holder_name="Valid Holder",
            recipient="valid@example.com",
            pdf_status="Generated",
            draft_status="Prepared",
            operation_uuid="operation-1",
        ),
        _bulk_review_row(
            holder_name="Missing Email",
            recipient="",
            pdf_status="Generated",
            draft_status="Skipped",
            issue="No saved recipient",
        ),
    ]
    result = COIDraftOperationResult(
        operation_uuid="operation-1",
        batch_uuid="batch-1",
        holder_name="Valid Holder",
        recipients=("valid@example.com",),
        status="succeeded",
        attempt_count=1,
        provider_url="https://mail.google.com/draft",
        error_message="",
    )

    display = _bulk_review_display_rows(_merge_bulk_operation_results(rows, [result]))

    assert display[0]["Gmail draft"] == "Succeeded"
    assert display[0]["Open draft"] == "https://mail.google.com/draft"
    assert display[1]["PDF"] == "Generated"
    assert display[1]["Gmail draft"] == "Skipped"


def _base_policy(**overrides):
    policy = {
        "carrier_name": "Test Carrier",
        "naic_number": "12345",
        "policy_number": "POL-999",
        "effective_date": datetime(2023, 1, 1),
        "expiration_date": datetime(2024, 1, 1),
        "liability_limit": "$1,000,000",
        "general_liability_limit": "$2,000,000",
        "gl_occurrence_limit": "$2,000,000",
        "gl_general_aggregate": "$2,000,000",
        "cargo_limit": "$100,000",
        "cargo_deductible": "$1,000",
        "has_general_liability": True,
        "has_auto_liability": True,
        "has_cargo": True,
        "coi_type": "Additional Insured",
        "insured_name": "Test Insured",
        "insured_address": "123 Insured St",
        "insured_city": "City",
        "insured_state_code": "ST",
        "insured_zip": "12345",
        "vehicle_list_str": "",
        "driver_list_str": "",
    }
    policy.update(overrides)
    return policy


def test_generator_caches_immutable_resources_and_avoids_missing_font_warning(caplog):
    _load_template_bytes.cache_clear()
    _load_field_map.cache_clear()
    generator = COIGenerator(template_path="data/COI Example.pdf")

    generator.generate_coi(_base_policy(), _base_holder())
    generator.generate_coi(_base_policy(), _base_holder())

    assert _load_template_bytes.cache_info().misses == 1
    assert _load_template_bytes.cache_info().hits == 1
    assert _load_field_map.cache_info().misses == 1
    assert _load_field_map.cache_info().hits == 1
    assert "Font dictionary for /ArialMT not found" not in caplog.text


def _base_holder(**overrides):
    holder = {
        "name": "Holder",
        "address": "2 Main",
        "city": "City",
        "state": "ST",
        "zip": "00000",
        "description": "Ops",
    }
    holder.update(overrides)
    return holder


def _pdf_text(pdf_bytes: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(io.BytesIO(pdf_bytes)).pages)


def _gl_widget_values(pdf_bytes: bytes) -> dict[str, object]:
    import fitz

    targets = {
        "coverage": "GeneralLiability_CoverageIndicator_A[0]",
        "occurrence": "GeneralLiability_OccurrenceIndicator_A[0]",
        "aggregate_policy": "GeneralLiability_GeneralAggregate_LimitAppliesPerPolicyIndicator_A[0]",
        "subr_wvd": "Policy_GeneralLiability_SubrogationWaivedCode_A[0]",
    }
    values: dict[str, object] = {}
    doc = fitz.open("pdf", pdf_bytes)
    for page in doc:
        for widget in page.widgets():
            name = widget.field_name or ""
            for key, suffix in targets.items():
                if name == suffix or name.endswith(suffix):
                    values[key] = widget.field_value
    doc.close()
    return values


def _generate_coi_without_flatten(gen, policy, holder):
    import fitz

    real_open = fitz.open

    def open_skip_bake(data, filetype=None):
        doc = real_open(data, filetype=filetype)
        doc.bake = lambda: None
        return doc

    fitz.open = open_skip_bake
    try:
        return gen.generate_coi(policy, holder)
    finally:
        fitz.open = real_open


def _named_insured_widget_values(pdf_bytes: bytes) -> dict[str, str]:
    import fitz

    targets = {
        "name": "NamedInsured_FullName_A[0]",
        "address_line_one": "NamedInsured_MailingAddress_LineOne_A[0]",
        "address_line_two": "NamedInsured_MailingAddress_LineTwo_A[0]",
    }
    values: dict[str, str] = {}
    doc = fitz.open("pdf", pdf_bytes)
    for page in doc:
        for widget in page.widgets():
            name = widget.field_name or ""
            for key, suffix in targets.items():
                if name == suffix or name.endswith(suffix):
                    values[key] = widget.field_value or ""
    doc.close()
    return values


def test_split_insured_name_keeps_short_names_on_one_line():
    assert _split_insured_name("Short Name LLC") == ("Short Name LLC", "")


def test_split_insured_name_wraps_at_word_boundary():
    long_name = "ALREHAB USED AUTO PARTS TRADING & TRANSPORTATION"
    line1, line2 = _split_insured_name(long_name)

    assert line1 == "ALREHAB USED AUTO PARTS TRADING &"
    assert line2 == "TRANSPORTATION"


def test_layout_insured_block_shifts_address_when_name_wraps():
    layout = _layout_insured_block(
        {
            "insured_name": "ALREHAB USED AUTO PARTS TRADING & TRANSPORTATION",
            "insured_address": "5236 NORTH LIEB AVENUE 2",
        }
    )

    assert layout["Insured_Name"] == "ALREHAB USED AUTO PARTS TRADING &"
    assert layout["Insured_Address"] == "TRANSPORTATION"
    assert layout["Insured_Address_LineTwo"] == "5236 NORTH LIEB AVENUE 2"


def test_long_insured_name_uses_two_lines_in_pdf():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = _generate_coi_without_flatten(
        gen,
        _base_policy(
            insured_name="ALREHAB USED AUTO PARTS TRADING & TRANSPORTATION",
            insured_address="5236 NORTH LIEB AVENUE 2",
            insured_city="CHICAGO",
            insured_state_code="IL",
            insured_zip="60630",
        ),
        _base_holder(),
    )
    values = _named_insured_widget_values(pdf)

    assert values["name"] == "ALREHAB USED AUTO PARTS TRADING &"
    assert values["address_line_one"] == "TRANSPORTATION"
    assert values["address_line_two"] == "5236 NORTH LIEB AVENUE 2"


def test_gl_acord_indicators_helper():
    assert _gl_acord_indicators(True) == {
        "GL_CoverageIndicator": "/1",
        "GL_OccurrenceIndicator": "/1",
        "GL_AggregatePerPolicyIndicator": "/1",
    }
    assert _gl_acord_indicators(False) == {}


def test_format_cargo_reefer_helpers():
    assert _format_cargo_box_label(True, False) == "Motor Truck Cargo"
    assert _format_cargo_box_label(True, True) == "Motor Truck Cargo\nWith Reefer Breakdown"
    assert _format_cargo_box_label(False, True) == ""
    assert _format_cargo_left_lines("$100,000", "$1,000") == ("$100,000 Cargo", "$1,000 Ded")
    assert _format_reefer_right_text("$100,000", "$2,500") == "$100,000 Reefer\n$2,500 Ded"


def _other_policy_description_text(pdf_bytes: bytes) -> str:
    import fitz

    description_rect = fitz.Rect(40, 534, 173, 558)
    description_lines: list[str] = []
    doc = fitz.open("pdf", pdf_bytes)
    for page in doc:
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
                if not text:
                    continue
                if fitz.Rect(line["bbox"]).intersects(description_rect):
                    description_lines.append(text)
    doc.close()
    return "\n".join(description_lines)


def _other_policy_limit_text(pdf_bytes: bytes) -> dict[str, str]:
    import fitz

    left_rect = fitz.Rect(432, 528, 511, 552)
    right_rect = fitz.Rect(526, 531.2, 590, 560.2)
    left_lines: list[str] = []
    right_lines: list[str] = []
    doc = fitz.open("pdf", pdf_bytes)
    for page in doc:
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
                if not text:
                    continue
                bbox = fitz.Rect(line["bbox"])
                if bbox.intersects(left_rect):
                    left_lines.append(text)
                elif bbox.intersects(right_rect):
                    right_lines.append(text)
    doc.close()
    return {
        "left": "\n".join(left_lines),
        "right": "\n".join(right_lines),
    }


def test_cargo_with_reefer_populates_other_policy_fields():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            has_reefer=True,
            reefer_limit="$100,000",
            reefer_deductible="$2,500",
        ),
        _base_holder(),
    )
    description = _other_policy_description_text(pdf)
    limits = _other_policy_limit_text(pdf)

    assert "Motor Truck Cargo" in description
    assert "With Reefer Breakdown" in description
    assert "$100,000 Cargo" in limits["left"]
    assert "$1,000 Ded" in limits["left"]
    assert "$100,000 Reefer" in limits["right"]
    assert "$2,500" in limits["right"]


def test_other_policy_limit_plan_split_keeps_fallback_cargo_field():
    plan = _build_other_policy_limit_plan(
        has_cargo=True,
        has_reefer=True,
        has_comp_coll=False,
        cargo_limit="$100,000",
        cargo_ded="$1,000",
        reefer_limit="$100,000",
        reefer_ded="$2,500",
        comp_ded="",
        coll_ded="",
    )
    assert plan.use_split is True
    assert plan.cargo_limit_field == ""
    assert "$100,000 Cargo" in plan.fallback_cargo_limit_field
    assert "Reefer Breakdown" in plan.fallback_reefer_description_line


def test_cargo_reefer_fitz_failure_restores_cargo_limit_field(monkeypatch):
    """When PyMuPDF flatten fails, cargo must not ship as a blank Other-Policy cell."""
    import sys
    import types

    real_fitz = sys.modules.get("fitz")
    fake_fitz = types.SimpleNamespace(
        open=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("forced fitz failure"))
    )
    monkeypatch.setitem(sys.modules, "fitz", fake_fitz)

    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            has_reefer=True,
            reefer_limit="$100,000",
            reefer_deductible="$2,500",
        ),
        _base_holder(description="Ops description"),
    )

    # Restore real PyMuPDF for PDF inspection helpers.
    if real_fitz is not None:
        monkeypatch.setitem(sys.modules, "fitz", real_fitz)
    else:
        monkeypatch.delitem(sys.modules, "fitz", raising=False)
        __import__("fitz")

    limits = _other_policy_limit_text(pdf)
    combined = f"{limits['left']}\n{limits['right']}"
    assert "$100,000 Cargo" in combined
    holder_desc = _holder_description_text(pdf)
    assert "Reefer Breakdown" in holder_desc

def _holder_description_text(pdf_bytes: bytes) -> str:
    import fitz

    field_map = _load_field_map("modules/coi/mapping.json")
    desc_key = field_map.get("Holder_Description", "")
    doc = fitz.open("pdf", pdf_bytes)
    try:
        for page in doc:
            for widget in page.widgets():
                wname = widget.field_name or ""
                if wname == desc_key or desc_key.endswith(wname) or wname.endswith(desc_key):
                    return widget.field_value or ""
    finally:
        doc.close()
    return ""

def test_cargo_without_reefer_keeps_single_limit_layout():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(has_reefer=False),
        _base_holder(),
    )
    description = _other_policy_description_text(pdf)
    limits = _other_policy_limit_text(pdf)

    assert description == "Motor Truck Cargo"
    assert "Reefer" not in description
    # Cargo-only still uses the form Cargo_Limit field (right cell), not split insert_text.
    assert "$100,000 Cargo" in limits["right"] or "$100,000 Cargo" in limits["left"]
    assert "Reefer" not in limits["right"]
    assert "Reefer" not in limits["left"]


def test_lienholder_ignores_reefer_flags():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            coi_type="Lienholder",
            has_cargo=True,
            has_reefer=True,
            reefer_limit="$100,000",
            reefer_deductible="$2,500",
            comp_deductible="$500",
            coll_deductible="$1,000",
        ),
        _base_holder(),
    )
    description = _other_policy_description_text(pdf)
    assert "Reefer" not in description
    assert "Comprehensive" in description or "Collision" in description


def _addl_subr_widget_values(pdf_bytes: bytes) -> dict[str, object]:
    import fitz

    targets = {
        "addl_gl": "CertificateOfInsurance_GeneralLiability_AdditionalInsuredCode_A[0]",
        "addl_auto": "CertificateOfInsurance_AutomobileLiability_AdditionalInsuredCode_A[0]",
        "addl_other": "CertificateOfInsurance_OtherPolicy_AdditionalInsuredCode_A[0]",
        "subr_gl": "Policy_GeneralLiability_SubrogationWaivedCode_A[0]",
        "subr_auto": "Policy_AutomobileLiability_SubrogationWaivedCode_A[0]",
        "subr_other": "OtherPolicy_SubrogationWaivedCode_A[0]",
    }
    values: dict[str, object] = {}
    doc = fitz.open("pdf", pdf_bytes)
    for page in doc:
        for widget in page.widgets():
            name = widget.field_name or ""
            for key, suffix in targets.items():
                if name == suffix or name.endswith(suffix):
                    values[key] = widget.field_value
    doc.close()
    return values


def test_unselected_coverages_leave_addl_and_subr_blank():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = _generate_coi_without_flatten(
        gen,
        _base_policy(
            has_general_liability=True,
            has_auto_liability=False,
            has_cargo=False,
            cargo_limit="",
        ),
        _base_holder(),
    )
    values = _addl_subr_widget_values(pdf)

    assert values["addl_gl"] == "Y"
    assert values["subr_gl"] == "N"
    assert values.get("addl_auto") in (None, "")
    assert values.get("subr_auto") in (None, "")
    assert values.get("addl_other") in (None, "")
    assert values.get("subr_other") in (None, "")


def test_gl_checkboxes_and_subr_wvd_when_gl_selected():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = _generate_coi_without_flatten(
        gen,
        _base_policy(has_auto_liability=False, has_cargo=False, cargo_limit=""),
        _base_holder(),
    )
    values = _gl_widget_values(pdf)

    assert values["coverage"] in (1, True, "1", "/1")
    assert values["occurrence"] in (1, True, "1", "/1")
    assert values["aggregate_policy"] in (1, True, "1", "/1")
    assert values["subr_wvd"] == "N"


def test_gl_checkboxes_off_when_gl_not_selected():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = _generate_coi_without_flatten(
        gen,
        _base_policy(
            has_general_liability=False,
            has_auto_liability=True,
            has_cargo=False,
            cargo_limit="",
        ),
        _base_holder(),
    )
    values = _gl_widget_values(pdf)

    assert values.get("coverage") in (None, "", 0, False, "Off", "/Off")
    assert values.get("occurrence") in (None, "", 0, False, "Off", "/Off")
    assert values.get("aggregate_policy") in (None, "", 0, False, "Off", "/Off")
    assert values.get("subr_wvd") in (None, "")


def test_gl_limits_use_standard_defaults_without_policy_override():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            gl_occurrence_limit="",
            general_liability_limit="",
            gl_general_aggregate=None,
            liability_limit="$750,000",
            has_auto_liability=False,
            has_cargo=False,
            cargo_limit="",
        ),
        _base_holder(),
    )
    text = _pdf_text(pdf)

    assert "$1,000,000" in text
    assert "$2,000,000" in text
    assert "$100,000" in text
    assert "$5,000" in text
    assert "$750,000" not in text


def test_bulk_generation_logic_uses_safe_filenames():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    selected_companies = {
        "Comp A": {"name": "Comp A", "address": "Addr A", "city": "City A", "state": "SA", "zip": "11111"},
        "Comp B": {"name": "Comp B", "address": "Addr B", "city": "City B", "state": "SB", "zip": "22222"},
    }

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zf:
        for comp_data in selected_companies.values():
            pdf = gen.generate_coi(_base_policy(), {**comp_data, "description": "Standard Description"})
            assert pdf
            zf.writestr(
                _safe_coi_pdf_filename("Test Insured", comp_data.get("name", "")),
                pdf,
            )

    zip_buffer.seek(0)
    with zipfile.ZipFile(zip_buffer, "r") as zf:
        file_list = zf.namelist()
        assert "COI - Test Insured - Comp A.pdf" in file_list
        assert "COI - Test Insured - Comp B.pdf" in file_list


def test_certificate_holder_marks_additional_insured_codes_no():
    gen = COIGenerator(template_path="data/COI Example.pdf")

    addl_pdf = gen.generate_coi(_base_policy(coi_type="Additional Insured"), _base_holder())
    holder_pdf = gen.generate_coi(_base_policy(coi_type="Certificate Holder"), _base_holder())

    addl_lines = [line.strip() for line in _pdf_text(addl_pdf).splitlines()]
    holder_lines = [line.strip() for line in _pdf_text(holder_pdf).splitlines()]

    assert addl_lines.count("Y") >= 1
    assert holder_lines.count("Y") == 0
    assert holder_lines.count("N") >= 1


def test_gl_limits_preset_1m_sets_one_million_aggregate():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            gl_occurrence_limit="$1,000,000",
            gl_general_aggregate="$1,000,000",
            gl_products_aggregate="$1,000,000",
            gl_personal_adv_limit="$1,000,000",
            gl_fire_damage_limit="$100,000",
            gl_med_exp_limit="$5,000",
            has_auto_liability=False,
            has_cargo=False,
            cargo_limit="",
        ),
        _base_holder(),
    )
    text = _pdf_text(pdf)

    assert text.count("$1,000,000") >= 4
    assert "$2,000,000" not in text


def test_gl_limits_preset_2m_sets_two_million_aggregate():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            gl_occurrence_limit="$1,000,000",
            gl_general_aggregate="$2,000,000",
            gl_products_aggregate="$2,000,000",
            gl_personal_adv_limit="$1,000,000",
            has_auto_liability=False,
            has_cargo=False,
            cargo_limit="",
        ),
        _base_holder(),
    )
    text = _pdf_text(pdf)

    assert "$1,000,000" in text
    assert "$2,000,000" in text


def test_gl_limits_custom_overrides_all_six_fields():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            gl_occurrence_limit="$111,111",
            gl_fire_damage_limit="$222,222",
            gl_med_exp_limit="$3,333",
            gl_personal_adv_limit="$444,444",
            gl_general_aggregate="$555,555",
            gl_products_aggregate="$666,666",
            has_auto_liability=False,
            has_cargo=False,
            cargo_limit="",
        ),
        _base_holder(),
    )
    text = _pdf_text(pdf)

    for amount in ("$111,111", "$222,222", "$3,333", "$444,444", "$555,555", "$666,666"):
        assert amount in text


def test_gl_occurrence_prefers_general_liability_limit():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            liability_limit="$1,000,000",
            general_liability_limit="$2,000,000",
            gl_occurrence_limit="$2,000,000",
            gl_general_aggregate="$5,000,000",
        ),
        _base_holder(),
    )
    text = _pdf_text(pdf)

    assert "$2,000,000" in text
    assert "$5,000,000" in text


def test_coi_without_gl_general_aggregate_falls_back_to_gl_limit():
    gen = COIGenerator(template_path="data/COI Example.pdf")
    pdf = gen.generate_coi(
        _base_policy(
            gl_general_aggregate=None,
            liability_limit="$1,000,000",
            general_liability_limit="$2,000,000",
            gl_occurrence_limit="$2,000,000",
            has_auto_liability=False,
            has_cargo=False,
            cargo_limit="",
        ),
        _base_holder(),
    )
    text = _pdf_text(pdf)

    assert pdf
    assert len(pdf) > 1000
    assert "$2,000,000" in text


def test_generation_payload_uses_underwriter_before_carrier():
    policy = SimpleNamespace(
        carrier_name="Brand Carrier",
        underwriter_name="Legal Underwriter Co",
        naic_number=None,
        policy_number="P1",
        effective_date=datetime(2023, 1, 1),
        expiration_date=datetime(2024, 1, 1),
        comp_deductible=None,
        coll_deductible=None,
        has_general_liability=None,
        has_auto_liability=None,
        insured_name="Insured",
        insured_address="1 Main",
        insured_city="City",
        insured_state_code="ST",
        insured_zip="12345",
        coverages=[
            SimpleNamespace(
                coverage_code="AUTO_LIAB_CSL",
                family="auto_liability",
                per_person=None,
                per_accident=None,
                per_occurrence=None,
                combined_single_limit=1000000,
                aggregate=None,
                deductible=None,
                limit_descriptor=None,
                type=None,
                vehicle=None,
            ),
            SimpleNamespace(
                coverage_code="GL_OCCURRENCE",
                family="general_liability",
                per_person=None,
                per_accident=None,
                per_occurrence=2000000,
                combined_single_limit=None,
                aggregate=None,
                deductible=None,
                limit_descriptor=None,
                type=None,
                vehicle=None,
            ),
        ],
    )

    payload = COIService.build_generation_payload(policy)

    assert payload["carrier_name"] == "Legal Underwriter Co"
    assert payload["display_carrier_name"] == "Brand Carrier"
    assert payload["gl_occurrence_limit"] == "$2,000,000"
    assert payload["has_general_liability"] is True
    assert payload["has_auto_liability"] is True
    assert payload["has_cargo"] is False


def test_generation_payload_resolves_naic_from_underwriter_before_carrier():
    policy = SimpleNamespace(
        carrier_name="Progressive",
        underwriter_name="United Financial Casualty Co",
        naic_number=None,
        policy_number="P1",
        effective_date=datetime(2023, 1, 1),
        expiration_date=datetime(2024, 1, 1),
        comp_deductible=None,
        coll_deductible=None,
        has_general_liability=None,
        has_auto_liability=None,
        insured_name="Insured",
        insured_address="1 Main",
        insured_city="City",
        insured_state_code="ST",
        insured_zip="12345",
        coverages=[],
    )

    payload = COIService.build_generation_payload(policy)

    assert payload["carrier_name"] == "United Financial Casualty Co"
    assert payload["display_carrier_name"] == "Progressive"
    assert payload["naic_number"] == "11770"


def test_nullish_limits_and_slash_emails_are_normalized():
    assert not _has_meaningful_limit("null")
    assert not _has_meaningful_limit("N/A")
    assert _has_meaningful_limit("$100K Cargo")
    assert _money_display("1000") == "$1,000"
    assert _money_display("1,000") == "$1,000"
    assert _money_display("$1,000") == "$1,000"

    url = _build_gmail_compose_url("Insured", "one@example.com / two@example.com;three@example.com")
    assert "to=one%40example.com%2Ctwo%40example.com%2Cthree%40example.com" in url
