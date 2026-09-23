"""Fill ACORD 37 Statement of No Loss from policy payload fields."""

from __future__ import annotations

import contextlib
import io
import re
from datetime import date, datetime
from functools import lru_cache

import pypdf
from pypdf.generic import NameObject, TextStringObject

from modules.pdf_form import flatten_filled_pdf

DEFAULT_TEMPLATE_PATH = "data/statement_of_no_loss.pdf"

AGENCY_NAME_FIELD = "F[0].P1[0].Text1[0]"
NAMED_INSURED_FIELDS = (
    "F[0].P1[0].Text14[0]",
    "F[0].P1[0].Text15[0]",
    "F[0].P1[0].Text16[0]",
    "F[0].P1[0].Text17[0]",
)
CARRIER_FIELD = "F[0].P1[0].Text18[0]"
NAIC_FIELD = "F[0].P1[0].Text19[0]"
POLICY_NUMBER_FIELD = "F[0].P1[0].Text20[0]"
CANCELLATION_DATE_FIELD = "F[0].P1[0].Text22[0]"

INSURED_NAME_LINE_WIDTH = 55


@lru_cache(maxsize=8)
def _load_template_bytes(template_path: str) -> bytes:
    with open(template_path, "rb") as template_file:
        return template_file.read()


def _split_insured_name(name: str, max_len: int = INSURED_NAME_LINE_WIDTH) -> tuple[str, str]:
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
    return " ".join(line1_parts), " ".join(words[idx:]).strip()


def _clean_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        compact = " ".join(value.replace("\u200b", "").split()).strip()
        if compact.lower() in {"", "null", "none", "n/a", "nan", "-"}:
            return ""
        return compact
    return str(value).strip()


def _format_cancellation_date(value) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, datetime):
        return value.date().strftime("%m/%d/%Y")
    if isinstance(value, date):
        return value.strftime("%m/%d/%Y")
    text = _clean_text(value)
    return text


def _city_state_zip(payload: dict) -> str:
    city = _clean_text(payload.get("insured_city"))
    state = _clean_text(payload.get("insured_state_code"))
    postal = _clean_text(payload.get("insured_zip"))
    locality = ", ".join(part for part in (city, state) if part)
    if locality and postal:
        return f"{locality} {postal}"
    return locality or postal


def layout_named_insured_lines(payload: dict) -> tuple[str, str, str, str]:
    name_line1, name_line2 = _split_insured_name(
        _clean_text(payload.get("insured_name")),
        max_len=INSURED_NAME_LINE_WIDTH,
    )
    address = _clean_text(payload.get("insured_address"))
    city_line = _city_state_zip(payload)
    if name_line2:
        return name_line1, name_line2, address, city_line
    return name_line1, address, city_line, ""


def build_no_loss_fields(payload: dict) -> dict[str, str]:
    lines = layout_named_insured_lines(payload)
    return {
        NAMED_INSURED_FIELDS[0]: lines[0],
        NAMED_INSURED_FIELDS[1]: lines[1],
        NAMED_INSURED_FIELDS[2]: lines[2],
        NAMED_INSURED_FIELDS[3]: lines[3],
        CARRIER_FIELD: _clean_text(payload.get("carrier_name")),
        NAIC_FIELD: _clean_text(payload.get("naic_number")),
        POLICY_NUMBER_FIELD: _clean_text(payload.get("policy_number")),
        CANCELLATION_DATE_FIELD: _format_cancellation_date(payload.get("cancellation_date")),
    }


def safe_no_loss_pdf_filename(insured_name: str, policy_number: str) -> str:
    safe_insured = _clean_text(insured_name) or "Unknown Insured"
    safe_policy = _clean_text(policy_number) or "Unknown Policy"
    filename = f"Statement of No Loss - {safe_insured} - {safe_policy}.pdf"
    filename = re.sub(r'[\\/:*?"<>|]+', " ", filename)
    return re.sub(r"\s+", " ", filename).strip()


class NoLossGenerator:
    def __init__(self, template_path: str = DEFAULT_TEMPLATE_PATH):
        self.template_path = template_path

    def generate(self, payload: dict) -> bytes:
        fields = build_no_loss_fields(payload)
        reader = pypdf.PdfReader(io.BytesIO(_load_template_bytes(self.template_path)))
        writer = pypdf.PdfWriter(clone_from=reader)
        for page in writer.pages:
            for annotation_ref in page.get("/Annots", []):
                annotation = annotation_ref.get_object()
                appearance_owners = [annotation]
                if annotation.get("/Parent"):
                    appearance_owners.append(annotation["/Parent"].get_object())
                for owner in appearance_owners:
                    default_appearance = owner.get("/DA")
                    if default_appearance and "/ArialMT" in str(default_appearance):
                        owner[NameObject("/DA")] = TextStringObject(
                            str(default_appearance).replace("/ArialMT", "/Helvetica")
                        )
        writer.update_page_form_field_values(writer.pages[0], fields)
        with contextlib.suppress(Exception):
            writer.set_need_appearances_writer(True)
        output = io.BytesIO()
        writer.write(output)
        return flatten_filled_pdf(output.getvalue())
