"""Fill the ACORD cancellation request from policy payload fields."""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from functools import lru_cache

import pypdf
from pypdf.generic import NameObject, TextStringObject

DEFAULT_TEMPLATE_PATH = "data/cancellation_form.pdf"

FORM_DATE_FIELD = "F[0].P1[0].Form_CompletionDate_A[0]"
AGENCY_CODE_FIELD = "F[0].P1[0].Insurer_ProducerIdentifier_A[0]"
INSURER_NAME_FIELD = "F[0].P1[0].Insurer_FullName_A[0]"
NAIC_FIELD = "F[0].P1[0].Insurer_NAICCode_A[0]"
POLICY_TYPE_FIELD = "F[0].P1[0].Policy_TypeDescription_A[0]"
NAMED_INSURED_NAME_FIELD = "F[0].P1[0].NamedInsured_FullName_A[0]"
NAMED_INSURED_ADDRESS_FIELD = "F[0].P1[0].NamedInsured_MailingAddress_LineOne_A[0]"
NAMED_INSURED_CITY_FIELD = "F[0].P1[0].NamedInsured_MailingAddress_CityName_A[0]"
NAMED_INSURED_STATE_FIELD = "F[0].P1[0].NamedInsured_MailingAddress_StateOrProvinceCode_A[0]"
NAMED_INSURED_ZIP_FIELD = "F[0].P1[0].NamedInsured_MailingAddress_PostalCode_A[0]"
POLICY_NUMBER_FIELD = "F[0].P1[0].Policy_PolicyNumberIdentifier_A[0]"
CANCEL_DATE_FIELD = "F[0].P1[0].CancelNonRenew_CancelNonRenewDate_A[0]"
CANCEL_TIME_FIELD = "F[0].P1[0].CancelNonRenew_CancelNonRenewTime_A[0]"
CANCEL_TIME_AM_FIELD = "F[0].P1[0].CancelNonRenew_CancelNonRenewTimeMorningIndicator_A[0]"
POLICY_EFFECTIVE_FIELD = "F[0].P1[0].Policy_EffectiveDate_A[0]"
POLICY_EXPIRATION_FIELD = "F[0].P1[0].Policy_ExpirationDate_A[0]"
PRODUCER_NAME_FIELD = "F[0].P1[0].Producer_FullName_A[0]"
PRODUCER_ADDRESS_FIELD = "F[0].P1[0].Producer_MailingAddress_LineOne_A[0]"
CANCELLATION_REQUEST_FIELD = "F[0].P1[0].CancelNonRenew_CancellationRequestIndicator_A[0]"
DISTRIBUTION_NAME_FIELD = "F[0].P1[0].CancelNonRenew_Distribution_FullName_A[0]"
DISTRIBUTION_ADDRESS_FIELD = "F[0].P1[0].CancelNonRenew_DistributionMailingAddress_LineOne_A[0]"
DISTRIBUTION_CITY_FIELD = "F[0].P1[0].CancelNonRenew_DistributionMailingAddress_CityName_A[0]"
DISTRIBUTION_STATE_FIELD = "F[0].P1[0].CancelNonRenew_DistributionMailingAddress_StateOrProvinceCode_A[0]"
DISTRIBUTION_ZIP_FIELD = "F[0].P1[0].CancelNonRenew_DistributionMailingAddress_PostalCode_A[0]"
DISTRIBUTION_INSURED_INDICATOR_FIELD = "F[0].P1[0].CancelNonRenew_Distribution_InsuredIndicator_A[0]"

CHECKED_STATE = "/1"

_POLICY_TYPE_LABELS = {
    "bop": "BOP",
}

_DATE_PARSE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y")


@lru_cache(maxsize=8)
def _load_template_bytes(template_path: str) -> bytes:
    with open(template_path, "rb") as template_file:
        return template_file.read()


def _clean_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        compact = " ".join(value.replace("\u200b", "").split()).strip()
        if compact.lower() in {"", "null", "none", "n/a", "nan", "-"}:
            return ""
        return compact
    return str(value).strip()


def format_form_date(value) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, datetime):
        return value.date().strftime("%m/%d/%Y")
    if isinstance(value, date):
        return value.strftime("%m/%d/%Y")
    text = _clean_text(value)
    if not text:
        return ""
    candidate = text[:10]
    for fmt in _DATE_PARSE_FORMATS:
        try:
            return datetime.strptime(candidate, fmt).strftime("%m/%d/%Y")
        except ValueError:
            continue
    return text


def format_policy_type_label(policy_type) -> str:
    cleaned = _clean_text(policy_type).casefold().replace("-", "_").replace(" ", "_")
    if not cleaned or cleaned == "unknown":
        return ""
    special = _POLICY_TYPE_LABELS.get(cleaned)
    if special:
        return special
    return cleaned.replace("_", " ").title()


def agency_code_for_carrier(*names) -> str:
    blob = " ".join(_clean_text(name) for name in names).casefold()
    if "progressive" in blob:
        return "03FNB"
    if "geico" in blob:
        return "G03557"
    return ""


def build_cancellation_fields(payload: dict) -> dict[str, str]:
    cancel_date = format_form_date(payload.get("cancellation_date"))
    carrier_names = (
        payload.get("carrier_name"),
        payload.get("display_carrier_name"),
        payload.get("underwriter_name"),
    )
    return {
        FORM_DATE_FIELD: cancel_date,
        AGENCY_CODE_FIELD: agency_code_for_carrier(*carrier_names),
        INSURER_NAME_FIELD: _clean_text(payload.get("carrier_name")),
        NAIC_FIELD: _clean_text(payload.get("naic_number")),
        POLICY_TYPE_FIELD: format_policy_type_label(payload.get("policy_type")),
        NAMED_INSURED_NAME_FIELD: _clean_text(payload.get("insured_name")),
        NAMED_INSURED_ADDRESS_FIELD: _clean_text(payload.get("insured_address")),
        NAMED_INSURED_CITY_FIELD: _clean_text(payload.get("insured_city")),
        NAMED_INSURED_STATE_FIELD: _clean_text(payload.get("insured_state_code")),
        NAMED_INSURED_ZIP_FIELD: _clean_text(payload.get("insured_zip")),
        POLICY_NUMBER_FIELD: _clean_text(payload.get("policy_number")),
        CANCEL_DATE_FIELD: cancel_date,
        POLICY_EFFECTIVE_FIELD: format_form_date(payload.get("effective_date")),
        POLICY_EXPIRATION_FIELD: format_form_date(payload.get("expiration_date")),
        DISTRIBUTION_NAME_FIELD: _clean_text(payload.get("insured_name")),
        DISTRIBUTION_ADDRESS_FIELD: _clean_text(payload.get("insured_address")),
        DISTRIBUTION_CITY_FIELD: _clean_text(payload.get("insured_city")),
        DISTRIBUTION_STATE_FIELD: _clean_text(payload.get("insured_state_code")),
        DISTRIBUTION_ZIP_FIELD: _clean_text(payload.get("insured_zip")),
        DISTRIBUTION_INSURED_INDICATOR_FIELD: CHECKED_STATE,
    }


def safe_cancellation_pdf_filename(insured_name: str, policy_number: str) -> str:
    safe_insured = _clean_text(insured_name) or "Unknown Insured"
    safe_policy = _clean_text(policy_number) or "Unknown Policy"
    filename = f"Cancellation - {safe_insured} - {safe_policy}.pdf"
    filename = re.sub(r'[\\/:*?"<>|]+', " ", filename)
    return re.sub(r"\s+", " ", filename).strip()


class CancellationGenerator:
    def __init__(self, template_path: str = DEFAULT_TEMPLATE_PATH):
        self.template_path = template_path

    def generate(self, payload: dict) -> bytes:
        fields = build_cancellation_fields(payload)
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
        try:
            writer.set_need_appearances_writer(True)
        except Exception:
            pass
        output = io.BytesIO()
        writer.write(output)
        return output.getvalue()
