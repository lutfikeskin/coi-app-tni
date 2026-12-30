import io
import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache

import pypdf

from core import business_time
from core.application.coi_slots import allocate_insurer_letters, line_codes
from core.logger import logger
from modules.coi.constants import (
    CARGO_BOX_LABEL,
    CARGO_LIMIT_LABEL,
    REEFER_BOX_SUFFIX,
    REEFER_LIMIT_LABEL,
)
from policyextract.ontology.display import format_limit_for_pdf


def _gl_acord_indicators(has_gl: bool, data=None) -> dict[str, str]:
    if not has_gl:
        return {}
    data = data or {}
    indicators = {"GL_CoverageIndicator": "/1"}
    trigger = {"occurrence": "GL_OccurrenceIndicator", "claims_made": "GL_ClaimsMadeIndicator"}.get(
        data.get("gl_trigger", "occurrence")
    )
    aggregate = {
        "policy": "GL_AggregatePerPolicyIndicator",
        "project": "GL_AggregatePerProjectIndicator",
        "location": "GL_AggregatePerLocationIndicator",
        "other": "GL_AggregateOtherIndicator",
    }.get(data.get("gl_aggregate_per", "policy"))
    if trigger:
        indicators[trigger] = "/1"
    if aggregate:
        indicators[aggregate] = "/1"
        if aggregate == "GL_AggregateOtherIndicator":
            indicators["GL_AggregateOtherText"] = data.get("gl_aggregate_other") or ""
    return indicators


def _line_fields(lines, letters, coi_type):
    """ACORD 25 has one vehicle row, one Other row, and no ADDL INSD cell for WC."""
    fields = {}
    for letter in "ABCDEF":
        source = next((lines[k] for k, v in letters.items() if v == letter), {})
        fields[f"Insurer_Name_{letter}"] = source.get("carrier_name") or ""
        fields[f"Insurer_NAIC_{letter}"] = source.get("naic_number") or ""
    for slot, row in (
        ("gl", "GL"),
        ("auto" if "auto" in lines else "ntl", "Auto"),
        ("umbrella", "Excess"),
        ("wc", "WC"),
        ("cargo" if "cargo" in lines else "physical_damage", "Other"),
    ):
        line = lines.get(slot, {})
        fields[f"Insurer_{row}"] = letters.get(slot, "")
        addl, waiver = line_codes(slot, line, coi_type, {})
        if row != "WC":
            fields[f"AddlInsd_{row}"] = line.get("addl_insd", addl) if line else ""
        fields[f"SubrWvd_{row}"] = line.get("subr_wvd", waiver) if line else ""
        for name, key, other in (
            ("PolicyNumber", "policy_number", "Cargo_PolicyNumber"),
            ("EffectiveDate", "effective_date", "Cargo_Effective"),
            ("ExpirationDate", "expiration_date", "Cargo_Expires"),
        ):
            value = line.get(key)
            if isinstance(value, (date, datetime)):
                value = value.strftime("%m/%d/%Y")
            fields[other if row == "Other" else f"{name}_{row}"] = value or ""
    umbrella = lines.get("umbrella", {})
    wc = lines.get("wc", {})
    auto = lines.get("auto", {})
    split = auto.get("auto_split") or {}
    fields.update(
        Limit_Auto_BIPerson=format_limit_for_pdf(split.get("bi_person")),
        Limit_Auto_BIAccident=format_limit_for_pdf(split.get("bi_accident")),
        Limit_Auto_PD=format_limit_for_pdf(split.get("pd_accident")),
        Umbrella_Indicator="/1" if umbrella.get("umbrella_type") == "umbrella" else "/Off",
        Excess_Indicator="/1" if umbrella.get("umbrella_type") == "excess" else "/Off",
        Limit_Excess_Occurrence=umbrella.get("umbrella_occurrence", ""),
        Limit_Excess_Aggregate=umbrella.get("umbrella_aggregate", ""),
        Limit_WC_Accident=wc.get("wc_accident", ""),
        Limit_WC_Employee=wc.get("wc_employee", ""),
        Limit_WC_Policy=wc.get("wc_policy", ""),
    )
    for symbol, name in {
        "1": "AnyAuto",
        "2": "AllOwnedAutos",
        "7": "ScheduledAutos",
        "8": "HiredAutos",
        "9": "NonOwnedAutos",
    }.items():
        fields[f"Auto_{name}"] = "/1" if symbol in auto.get("auto_symbols", ()) else "/Off"
    return fields


def _format_cargo_box_label(has_cargo: bool, has_reefer: bool) -> str:
    """Other Policy description for Motor Truck Cargo (+ optional Reefer)."""
    if not has_cargo:
        return ""
    if has_reefer:
        return f"{CARGO_BOX_LABEL}\n{REEFER_BOX_SUFFIX}"
    return CARGO_BOX_LABEL


def _format_cargo_left_lines(cargo_limit: str, cargo_ded: str) -> tuple[str, str]:
    return f"{cargo_limit} {CARGO_LIMIT_LABEL}", f"{cargo_ded} Ded"


def _format_reefer_right_text(reefer_limit: str, reefer_ded: str) -> str:
    return f"{reefer_limit} {REEFER_LIMIT_LABEL}\n{reefer_ded} Ded"


def _format_ntl_limit_text(raw_limit: str, clean_limit_fn) -> str:
    """Format Non-Trucking / Bobtail / Unladen limit for ACORD 25 Other / Remarks."""
    cleaned = clean_limit_fn(raw_limit)
    if not cleaned:
        return ""
    raw_lower = str(raw_limit or "").lower()
    if "csl" in raw_lower:
        return f"{cleaned} CSL"
    if "occ" in raw_lower:
        return f"{cleaned} Occ"
    if "agg" in raw_lower:
        return f"{cleaned} Agg"
    return cleaned


def _format_ntl_csl_text(raw_limit: str, clean_limit_fn) -> str:
    """NTL limit for the Automobile Liability Combined Single Limit box.

    The box already says "combined single limit", so a CSL limit is written bare;
    an occurrence or aggregate limit keeps its basis so it is not read as a CSL.
    """
    display = _format_ntl_limit_text(raw_limit, clean_limit_fn)
    return display.removesuffix(" CSL")


AUTO_OTHER_DESCRIPTION_MAX_FONT_SIZE = 8.0


def _fit_font_size(text: str, width: float, max_size: float) -> float:
    """Largest Helvetica size (at most ``max_size``) that fits ``text`` on one line."""
    import fitz

    unit = fitz.get_text_length(text, fontname="helv", fontsize=1)
    if unit <= 0:
        return max_size
    # Leave room for the widget's 1pt border padding on each side.
    return round(min(max_size, max(width - 4, 1) / unit), 1)


def _format_ntl_description_line(
    ntl_label: str,
    ntl_limit_display: str,
    policy_number: str,
    effective_date_str: str,
    expiration_date_str: str,
) -> str:
    """Build an explicit Remarks disclosure when Other Policy holds Comp/Coll or Cargo."""
    line = f"{ntl_label}: {ntl_limit_display}"
    details: list[str] = []
    if policy_number:
        details.append(f"Policy #{policy_number}")
    if effective_date_str and expiration_date_str:
        details.append(f"{effective_date_str} - {expiration_date_str}")
    elif effective_date_str or expiration_date_str:
        details.append(effective_date_str or expiration_date_str)
    if details:
        line = f"{line} ({', '.join(details)})"
    return line


@dataclass(frozen=True)
class OtherPolicyLimitPlan:
    """How Other Policy limit cells are filled for cargo / reefer / Comp-Coll."""

    use_split: bool
    cargo_limit_field: str
    left_text: str
    right_text: str
    fallback_cargo_limit_field: str
    fallback_reefer_description_line: str


def _build_other_policy_limit_plan(
    *,
    has_cargo: bool,
    has_reefer: bool,
    has_comp_coll: bool,
    cargo_limit: str,
    cargo_ded: str,
    reefer_limit: str,
    reefer_ded: str,
    comp_ded: str,
    coll_ded: str,
) -> OtherPolicyLimitPlan:
    """Plan form-field vs split insert_text layout, including fitz-failure fallbacks."""
    cargo_only_field = f"{cargo_limit} Cargo\n{cargo_ded} Ded" if has_cargo else ""
    reefer_desc = ""
    if has_cargo and has_reefer:
        reefer_desc = f"Reefer Breakdown: {reefer_limit} / {reefer_ded} Ded"

    use_split = bool(has_cargo and has_reefer)
    if use_split:
        left_line1, left_line2 = _format_cargo_left_lines(cargo_limit, cargo_ded)
        return OtherPolicyLimitPlan(
            use_split=True,
            cargo_limit_field="",
            left_text=f"{left_line1}\n{left_line2}",
            right_text=_format_reefer_right_text(reefer_limit, reefer_ded),
            fallback_cargo_limit_field=cargo_only_field,
            fallback_reefer_description_line=reefer_desc,
        )
    if has_cargo:
        return OtherPolicyLimitPlan(
            use_split=False,
            cargo_limit_field=cargo_only_field,
            left_text="",
            right_text="",
            fallback_cargo_limit_field=cargo_only_field,
            fallback_reefer_description_line="",
        )
    if has_comp_coll:
        field = "\n".join(
            f"{label} Ded: {amount}"
            for label, amount in (("Comp", comp_ded), ("Coll", coll_ded))
            if amount
        )
        return OtherPolicyLimitPlan(
            use_split=False,
            cargo_limit_field=field,
            left_text="",
            right_text="",
            fallback_cargo_limit_field=field,
            fallback_reefer_description_line="",
        )
    return OtherPolicyLimitPlan(
        use_split=False,
        cargo_limit_field="",
        left_text="",
        right_text="",
        fallback_cargo_limit_field="",
        fallback_reefer_description_line="",
    )


OTHER_POLICY_LIMIT_LEFT_SUFFIXES = (
    "OtherPolicy_CoverageCode_A[0]",
    "OtherPolicy_CoverageCode_B[0]",
)
OTHER_POLICY_LIMIT_RIGHT_SUFFIX = "OtherPolicy_CoverageLimitAmount_A[0]"
LIMIT_BOX_FONT_SIZE = 8


def _widget_name_matches(widget_name: str, suffix: str) -> bool:
    return widget_name == suffix or widget_name.endswith(suffix)


def _draw_aligned_limit_columns(
    page,
    left_rect,
    right_rect,
    left_text: str,
    right_text: str,
    *,
    fontsize: float = LIMIT_BOX_FONT_SIZE,
) -> None:
    """Draw cargo (left) and reefer (right) limits on shared horizontal baselines."""
    left_lines = [line for line in left_text.splitlines() if line.strip()]
    right_lines = [line for line in right_text.splitlines() if line.strip()]
    if not left_lines and not right_lines:
        return

    line_height = fontsize * 1.15
    num_lines = max(len(left_lines), len(right_lines))
    block_height = line_height * num_lines
    row_rect = left_rect | right_rect
    y_start = row_rect.y0 + max(0.0, (row_rect.height - block_height) / 2)
    x_pad = 2.0

    for idx in range(num_lines):
        baseline_y = y_start + idx * line_height + fontsize * 0.82
        if idx < len(left_lines):
            page.insert_text(
                (left_rect.x0 + x_pad, baseline_y),
                left_lines[idx],
                fontsize=fontsize,
                fontname="helv",
                color=(0, 0, 0),
            )
        if idx < len(right_lines):
            page.insert_text(
                (right_rect.x0 + x_pad, baseline_y),
                right_lines[idx],
                fontsize=fontsize,
                fontname="helv",
                color=(0, 0, 0),
            )


def _apply_other_policy_limit_layout(
    doc,
    *,
    left_text: str,
    right_text: str,
) -> None:
    """Render cargo/reefer limits in the Other Policy limit cells via insert_text."""
    if not left_text and not right_text:
        return

    for page in doc:
        left_rects: list = []
        left_widgets = []
        right_rect = None
        right_widget = None

        for widget in page.widgets():
            wname = widget.field_name or ""
            if any(
                _widget_name_matches(wname, suffix) for suffix in OTHER_POLICY_LIMIT_LEFT_SUFFIXES
            ):
                left_rects.append(widget.rect)
                left_widgets.append(widget)
            elif _widget_name_matches(wname, OTHER_POLICY_LIMIT_RIGHT_SUFFIX):
                right_rect = widget.rect
                right_widget = widget

        combined_left = None
        if left_text and left_rects:
            for widget in left_widgets:
                widget.field_value = ""
                widget.update()
            combined_left = left_rects[0]
            for rect in left_rects[1:]:
                combined_left |= rect

        if right_text and right_rect is not None and right_widget is not None:
            right_widget.field_value = ""
            right_widget.update()

        if combined_left is not None and right_rect is not None:
            _draw_aligned_limit_columns(
                page,
                combined_left,
                right_rect,
                left_text,
                right_text,
                fontsize=LIMIT_BOX_FONT_SIZE,
            )
        elif combined_left is not None and left_text:
            _draw_aligned_limit_columns(
                page,
                combined_left,
                combined_left,
                left_text,
                "",
                fontsize=LIMIT_BOX_FONT_SIZE,
            )


# Standard ACORD 25 GL limits when policy/UI does not supply overrides.
GL_LIMIT_DEFAULTS = {
    "occurrence": "$1,000,000",
    "fire_damage": "$100,000",
    "med_exp": "$5,000",
    "general_aggregate": "$2,000,000",
}


@lru_cache(maxsize=8)
def _load_template_bytes(template_path: str) -> bytes:
    with open(template_path, "rb") as template_file:
        return template_file.read()


@lru_cache(maxsize=1)
def _load_field_map(mapping_path: str) -> dict[str, str]:
    try:
        with open(mapping_path, "r", encoding="utf-8") as mapping_file:
            return dict(json.load(mapping_file).get("mappings", {}))
    except FileNotFoundError:
        logger.warning("mapping.json not found in module, using empty map.")
        return {}


def _fill_template_pdf(template_path: str, fields: dict[str, str]) -> bytes:
    """Fill ACORD form fields with pypdf and return PDF bytes (not flattened)."""
    reader = pypdf.PdfReader(io.BytesIO(_load_template_bytes(template_path)))
    writer = pypdf.PdfWriter()
    writer.add_page(reader.pages[0])
    if "/AcroForm" in reader.trailer["/Root"]:
        writer.root_object.update(
            {pypdf.generic.NameObject("/AcroForm"): reader.trailer["/Root"]["/AcroForm"]}
        )
        for annotation_ref in writer.pages[0].get("/Annots", []):
            annotation = annotation_ref.get_object()
            appearance_owners = [annotation]
            if annotation.get("/Parent"):
                appearance_owners.append(annotation["/Parent"].get_object())
            for owner in appearance_owners:
                default_appearance = owner.get("/DA")
                if default_appearance and "/ArialMT" in str(default_appearance):
                    owner[pypdf.generic.NameObject("/DA")] = pypdf.generic.TextStringObject(
                        str(default_appearance).replace("/ArialMT", "/Helvetica")
                    )
    writer.update_page_form_field_values(writer.pages[0], fields)
    output_buffer = io.BytesIO()
    writer.write(output_buffer)
    return output_buffer.getvalue()


def _pdf_bytes_for_split_layout_fallback(
    *,
    template_path: str,
    field_map: dict[str, str],
    fields: dict[str, str],
    plan: OtherPolicyLimitPlan,
    full_description: str,
) -> bytes:
    """Restore cargo into Cargo_Limit and append reefer to description when fitz fails."""
    fallback_fields = dict(fields)
    cargo_pdf_field = field_map.get("Cargo_Limit")
    if cargo_pdf_field:
        fallback_fields[cargo_pdf_field] = plan.fallback_cargo_limit_field
    desc_pdf_field = field_map.get("Holder_Description")
    if desc_pdf_field and plan.fallback_reefer_description_line:
        desc = full_description or ""
        if plan.fallback_reefer_description_line not in desc:
            desc = f"{desc}\n{plan.fallback_reefer_description_line}".strip()
        fallback_fields[desc_pdf_field] = desc
    return _fill_template_pdf(template_path, fallback_fields)


def _gl_limit_or_default(raw, default: str, clean_limit_fn) -> str:
    cleaned = clean_limit_fn(raw) if raw not in (None, "") else ""
    return cleaned or default


# NamedInsured_FullName_A is ~230pt wide at 8pt; ~42 chars fits one line without clipping.
INSURED_NAME_LINE_WIDTH = 42


def _split_insured_name(name: str, max_len: int = INSURED_NAME_LINE_WIDTH) -> tuple[str, str]:
    """Split a long insured name across two ACORD single-line fields."""
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) <= max_len:
        return cleaned, ""

    words = cleaned.split()
    line1_parts: list[str] = []
    idx = 0
    while idx < len(words):
        candidate = " ".join(line1_parts + [words[idx]])
        if len(candidate) <= max_len:
            line1_parts.append(words[idx])
            idx += 1
        else:
            break

    if not line1_parts:
        return cleaned[:max_len], cleaned[max_len:].strip()

    line1 = " ".join(line1_parts)
    line2 = " ".join(words[idx:]).strip()
    return line1, line2


def _layout_insured_block(policy_data: dict) -> dict[str, str]:
    """Map insured name/address into ACORD NamedInsured single-line fields."""
    name_line1, name_line2 = _split_insured_name(policy_data.get("insured_name", ""))
    address = policy_data.get("insured_address", "") or ""

    if name_line2:
        return {
            "Insured_Name": name_line1,
            "Insured_Address": name_line2,
            "Insured_Address_LineTwo": address,
        }

    return {
        "Insured_Name": name_line1,
        "Insured_Address": address,
        "Insured_Address_LineTwo": "",
    }


def _resolve_gl_limits(policy_data: dict, clean_limit_fn) -> dict[str, str]:
    """Resolve all six ACORD GL limit fields from policy/UI payload."""
    has_gl = bool(policy_data.get("has_general_liability"))
    if not has_gl:
        return {
            "occurrence": "",
            "fire_damage": "",
            "med_exp": "",
            "personal_adv": "",
            "general_aggregate": "",
            "products_agg": "",
        }

    if policy_data.get("gl_policy_backed") or (policy_data.get("line_sources") or {}).get("gl"):
        # No default sub-limits on a recorded policy or an explicit manual selection.
        policy_data = (policy_data.get("line_sources") or {}).get("gl", policy_data)
        return {
            key: clean_limit_fn(policy_data.get(field) or "")
            for key, field in (
                ("occurrence", "gl_occurrence_limit"),
                ("fire_damage", "gl_fire_damage_limit"),
                ("med_exp", "gl_med_exp_limit"),
                ("personal_adv", "gl_personal_adv_limit"),
                ("general_aggregate", "gl_general_aggregate"),
                ("products_agg", "gl_products_aggregate"),
            )
        }
    gl_occ_source = policy_data.get("gl_occurrence_limit") or policy_data.get(
        "general_liability_limit"
    )
    gl_occ = _gl_limit_or_default(gl_occ_source, GL_LIMIT_DEFAULTS["occurrence"], clean_limit_fn)
    gl_agg = _gl_limit_or_default(
        policy_data.get("gl_general_aggregate"),
        GL_LIMIT_DEFAULTS["general_aggregate"],
        clean_limit_fn,
    )
    gl_fire = _gl_limit_or_default(
        policy_data.get("gl_fire_damage_limit"),
        GL_LIMIT_DEFAULTS["fire_damage"],
        clean_limit_fn,
    )
    gl_med = _gl_limit_or_default(
        policy_data.get("gl_med_exp_limit"),
        GL_LIMIT_DEFAULTS["med_exp"],
        clean_limit_fn,
    )
    gl_personal = _gl_limit_or_default(
        policy_data.get("gl_personal_adv_limit"),
        gl_occ,
        clean_limit_fn,
    )
    gl_products = _gl_limit_or_default(
        policy_data.get("gl_products_aggregate"),
        gl_agg,
        clean_limit_fn,
    )
    return {
        "occurrence": gl_occ,
        "fire_damage": gl_fire,
        "med_exp": gl_med,
        "personal_adv": gl_personal,
        "general_aggregate": gl_agg,
        "products_agg": gl_products,
    }


class COIGenerator:
    def __init__(self, template_path="data/COI Example.pdf"):
        self.template_path = template_path

    def generate_coi(self, policy_data, holder_data, desc_font_size=8):
        """
        Fills the COI PDF template with policy and certificate holder data.
        """
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            mapping_path = os.path.join(base_dir, "mapping.json")
            field_map = _load_field_map(mapping_path)

            reader = pypdf.PdfReader(io.BytesIO(_load_template_bytes(self.template_path)))
            writer = pypdf.PdfWriter()

            page = reader.pages[0]
            writer.add_page(page)

            # Preserve AcroForm so PDF fields remain writable.
            if "/AcroForm" in reader.trailer["/Root"]:
                writer.root_object.update(
                    {pypdf.generic.NameObject("/AcroForm"): reader.trailer["/Root"]["/AcroForm"]}
                )
                # The template names /ArialMT without defining that resource.
                # Use the standard PDF Helvetica core font explicitly so pypdf
                # creates deterministic appearances instead of warning/falling back.
                for annotation_ref in writer.pages[0].get("/Annots", []):
                    annotation = annotation_ref.get_object()
                    appearance_owners = [annotation]
                    if annotation.get("/Parent"):
                        appearance_owners.append(annotation["/Parent"].get_object())
                    for owner in appearance_owners:
                        default_appearance = owner.get("/DA")
                        if default_appearance and "/ArialMT" in str(default_appearance):
                            owner[pypdf.generic.NameObject("/DA")] = pypdf.generic.TextStringObject(
                                str(default_appearance).replace("/ArialMT", "/Helvetica")
                            )

            def fmt_date(d):
                if not d:
                    return ""
                if isinstance(d, (datetime, date)):
                    return d.strftime("%m/%d/%Y")
                return ""  # Return empty string for None/Text to let explicit strings pass if needed, or handle elsewhere

            def clean_limit(val):
                return format_limit_for_pdf(val)

            has_gl = bool(policy_data.get("has_general_liability"))
            has_auto = bool(policy_data.get("has_auto_liability"))
            gl_limits = _resolve_gl_limits(policy_data, clean_limit)

            sources = policy_data.get("line_sources") or {}
            cargo = sources.get("cargo", policy_data)
            damage = sources.get("physical_damage", policy_data)
            ntl = sources.get("ntl", policy_data)
            auto = sources.get("auto", policy_data)
            cargo_limit = clean_limit(cargo.get("cargo_limit", ""))
            cargo_ded = clean_limit(cargo.get("cargo_deductible", ""))
            want_cargo = policy_data.get("has_cargo")
            if want_cargo is None:
                has_cargo = bool(cargo_limit)
            else:
                has_cargo = bool(want_cargo) and bool(cargo_limit)

            reefer_limit = clean_limit(cargo.get("reefer_limit", ""))
            reefer_ded = clean_limit(cargo.get("reefer_deductible", ""))
            want_reefer = cargo.get("has_reefer")
            if want_reefer is None:
                has_reefer = bool(reefer_limit)
            else:
                has_reefer = bool(want_reefer) and bool(reefer_limit)

            # COI type drives ADDL INSD column + Cargo/Comp-Coll swap.
            coi_type = policy_data.get("coi_type", "Additional Insured")
            is_lienholder = coi_type == "Lienholder"
            if is_lienholder or policy_data.get("include_physical_damage"):
                # Physical damage uses the Other Policy row, which is shared with cargo.
                has_cargo = False
                has_reefer = False
                has_comp_coll = True
                comp_ded = clean_limit(damage.get("comp_deductible", ""))
                coll_ded = clean_limit(damage.get("coll_deductible", ""))
            else:
                has_comp_coll = False
                comp_ded = ""
                coll_ded = ""
                if not has_cargo:
                    has_reefer = False

            raw_ntl_limit = ntl.get("non_trucking_liability_limit", "")
            ntl_limit_display = _format_ntl_limit_text(raw_ntl_limit, clean_limit)
            ntl_label = (
                str(ntl.get("non_trucking_liability_label") or "").strip()
                or "Non-Trucking Liability"
            )
            want_ntl = policy_data.get("has_non_trucking_liability")
            if want_ntl is None:
                has_ntl = bool(ntl_limit_display)
            else:
                has_ntl = bool(want_ntl) and bool(ntl_limit_display)

            # NTL / Bobtail goes in the Automobile Liability row: its "Other" box is
            # ticked with the coverage name, and the limit fills Combined Single Limit.
            # When the certificate also shows primary Auto Liability, that row is taken,
            # so NTL is disclosed in Remarks instead.
            ntl_in_auto = has_ntl and not has_auto
            ntl_in_description = has_ntl and has_auto
            if ntl_in_auto:
                auto_csl = _format_ntl_csl_text(raw_ntl_limit, clean_limit)
            elif has_auto:
                auto_csl = clean_limit(auto.get("liability_limit", ""))
            else:
                auto_csl = ""

            # Split left/right layout only when Reefer Breakdown is included.
            other_policy_plan = _build_other_policy_limit_plan(
                has_cargo=has_cargo,
                has_reefer=has_reefer,
                has_comp_coll=has_comp_coll,
                cargo_limit=cargo_limit,
                cargo_ded=cargo_ded,
                reefer_limit=reefer_limit,
                reefer_ded=reefer_ded,
                comp_ded=comp_ded,
                coll_ded=coll_ded,
            )
            use_split_other_policy_limits = other_policy_plan.use_split
            other_policy_left_text = other_policy_plan.left_text
            other_policy_right_text = other_policy_plan.right_text
            cargo_limit_field = other_policy_plan.cargo_limit_field

            lines = dict(sources)
            for slot, enabled in (
                ("gl", has_gl),
                ("auto", has_auto),
                ("cargo", has_cargo),
                ("physical_damage", has_comp_coll),
                ("ntl", has_ntl),
            ):
                if enabled:
                    lines.setdefault(slot, policy_data)
            letters = allocate_insurer_letters(lines)
            ntl_policy = lines.get("ntl", {})
            if lines.get("auto", {}).get("auto_split"):
                auto_csl = ""
            desc_lines = []

            if policy_data.get("vehicle_list_str"):
                desc_lines.append(f"Vehicle List: {policy_data.get('vehicle_list_str')}")

            if policy_data.get("driver_list_str"):
                desc_lines.append(f"Driver List: {policy_data.get('driver_list_str')}")

            # Note: Radius and Holder clause are now handled by the UI pre-fill in app.py
            # and passed via holder_data['description']

            if holder_data.get("description"):
                desc_lines.append(holder_data.get("description"))

            if ntl_in_description:
                ntl_desc_line = _format_ntl_description_line(
                    ntl_label=ntl_label,
                    ntl_limit_display=ntl_limit_display,
                    policy_number=str(ntl_policy.get("policy_number") or "").strip(),
                    effective_date_str=fmt_date(ntl_policy.get("effective_date")),
                    expiration_date_str=fmt_date(ntl_policy.get("expiration_date")),
                )
                if "ntl" in sources:
                    ntl_desc_line = f"Insurer {letters['ntl']} — {ntl_desc_line} · ADDL INSD {ntl_policy.get('addl_insd', '')} · SUBR WVD {ntl_policy.get('subr_wvd', '')}"
                existing_desc_lower = "\n".join(desc_lines).lower()
                if "ntl" in sources or not (
                    ntl_label.lower() in existing_desc_lower
                    and ntl_limit_display.lower() in existing_desc_lower
                ):
                    desc_lines.append(ntl_desc_line)

            # Preserve natural section breaks only; let the PDF field auto-wrap within its bounds
            wrapped_lines = []
            for line in desc_lines:
                wrapped_lines.extend(line.splitlines() or [line])
            full_description = "\n".join(wrapped_lines)

            fields = {}
            insured_block = _layout_insured_block(policy_data)

            if has_cargo:
                other_box_label = _format_cargo_box_label(has_cargo, has_reefer)
            elif has_comp_coll:
                other_box_label = "Comprehensive / Collision"
                if comp_ded and not coll_ded:
                    other_box_label = "Comprehensive"
                elif coll_ded and not comp_ded:
                    other_box_label = "Collision"
            else:
                other_box_label = ""

            data_map = {
                **_line_fields(lines, letters, coi_type),
                "Document_Date": business_time.today().strftime("%m/%d/%Y"),
                "Auto_OtherCoveredAuto": "/1" if ntl_in_auto else "/Off",
                "Auto_OtherText": ntl_label if ntl_in_auto else "",
                "Limit_GL_Occurrence": gl_limits["occurrence"],
                "Limit_GL_FireDamage": gl_limits["fire_damage"],
                "Limit_GL_MedExp": gl_limits["med_exp"],
                "Limit_GL_PersonalAdv": gl_limits["personal_adv"],
                "Limit_GL_GeneralAggregate": gl_limits["general_aggregate"],
                "Limit_GL_ProductsAgg": gl_limits["products_agg"],
                "Limit_Auto_Combined": auto_csl,
                **insured_block,
                "Insured_City": policy_data.get("insured_city", ""),
                "Insured_State": policy_data.get("insured_state_code", ""),
                "Insured_Zip": policy_data.get("insured_zip", ""),
                "Holder_Name": holder_data.get("name", ""),
                "Holder_Address": holder_data.get("address", ""),
                "Holder_City": holder_data.get("city", ""),
                "Holder_State": holder_data.get("state", ""),
                "Holder_Zip": holder_data.get("zip", ""),
                "Holder_Description": full_description,
                "Cargo_Box": other_box_label,
                "Cargo_Limit": cargo_limit_field,
                **_gl_acord_indicators(has_gl, lines.get("gl")),
            }

            for key, val in data_map.items():
                pdf_field_name = field_map.get(key)
                if pdf_field_name:
                    fields[pdf_field_name] = val

            writer.update_page_form_field_values(writer.pages[0], fields)

            output_buffer = io.BytesIO()
            writer.write(output_buffer)
            filled_pdf_bytes = output_buffer.getvalue()

            try:
                import fitz

                doc = fitz.open("pdf", filled_pdf_bytes)

                desc_field_key = field_map.get("Holder_Description", "")
                for page in doc:
                    for widget in page.widgets():
                        wname = widget.field_name or ""
                        if (
                            wname == desc_field_key
                            or desc_field_key.endswith(wname)
                            or wname.endswith(desc_field_key)
                        ):
                            widget.text_fontsize = desc_font_size
                            widget.update()
                        elif ntl_in_auto and _widget_name_matches(
                            wname, field_map["Auto_OtherText"].removeprefix("F[0].P1[0].")
                        ):
                            # The coverage-name line is narrow; shrink the name to fit.
                            widget.text_fontsize = _fit_font_size(
                                ntl_label,
                                widget.rect.width,
                                AUTO_OTHER_DESCRIPTION_MAX_FONT_SIZE,
                            )
                            widget.update()

                if use_split_other_policy_limits:
                    _apply_other_policy_limit_layout(
                        doc,
                        left_text=other_policy_left_text,
                        right_text=other_policy_right_text,
                    )

                doc.bake()

                flattened_buffer = io.BytesIO()
                doc.save(flattened_buffer)
                doc.close()
                return flattened_buffer.getvalue()
            except ImportError:
                logger.warning("PyMuPDF (fitz) not found. PDF will not be flattened/baked.")
                if use_split_other_policy_limits:
                    return _pdf_bytes_for_split_layout_fallback(
                        template_path=self.template_path,
                        field_map=field_map,
                        fields=fields,
                        plan=other_policy_plan,
                        full_description=full_description,
                    )
                return filled_pdf_bytes
            except Exception as e:
                logger.error(f"Error flattening PDF: {e}")
                if use_split_other_policy_limits:
                    return _pdf_bytes_for_split_layout_fallback(
                        template_path=self.template_path,
                        field_map=field_map,
                        fields=fields,
                        plan=other_policy_plan,
                        full_description=full_description,
                    )
                return filled_pdf_bytes

        except Exception as e:
            logger.error(f"Error generating COI: {e}")
            raise


if __name__ == "__main__":
    gen = COIGenerator()
    dummy_policy = {
        "policy_number": "TEST-12345",
        "effective_date": datetime(2023, 1, 1),
        "expiration_date": datetime(2024, 1, 1),
        "liability_limit": "1,000,000",
        "insured_name": "Test Trucking Inc.",
    }
    dummy_holder = {
        "name": "Test Holder",
        "address": "123 Main St",
        "city": "Springfield",
        "state": "IL",
        "zip": "62704",
    }
    pdf_bytes = gen.generate_coi(dummy_policy, dummy_holder)
    if pdf_bytes:
        with open("test_filled_coi.pdf", "wb") as f:
            f.write(pdf_bytes)
        logger.info("Generated test_filled_coi.pdf")
