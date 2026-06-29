"""Framework-neutral COI workflow helpers."""

from __future__ import annotations

import hashlib
import pickle
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from core.audit import AuditActor
from core.coi_draft_operations import COIDraftOperationService, validate_recipients
from core.coi_payload import COIService
from core.telemetry import TelemetryService, new_correlation_id
from modules.coi import COIGenerator


GL_LIMITS_OPTION_1M = "$1,000,000"
GL_LIMITS_OPTION_2M = "$2,000,000"
GL_LIMITS_OPTIONS = (GL_LIMITS_OPTION_1M, GL_LIMITS_OPTION_2M, "Custom")
GL_PRESET_AGGREGATE = {
    GL_LIMITS_OPTION_1M: "$1,000,000",
    GL_LIMITS_OPTION_2M: "$2,000,000",
}
GL_OCCURRENCE_PRESET = "$1,000,000"
GL_LIMITS_DEFAULT = GL_LIMITS_OPTION_2M
GL_FIRE_DEFAULT = "$100,000"
GL_MED_DEFAULT = "$5,000"
GL_CUSTOM_FIELD_SPECS = (
    ("occ", "gl_occurrence_limit", "Each Occurrence", GL_OCCURRENCE_PRESET),
    ("fire", "gl_fire_damage_limit", "Damage to Rented Premises", GL_FIRE_DEFAULT),
    ("med", "gl_med_exp_limit", "Med Exp", GL_MED_DEFAULT),
    ("personal", "gl_personal_adv_limit", "Personal & Adv Injury", GL_OCCURRENCE_PRESET),
    ("agg", "gl_general_aggregate", "General Aggregate", GL_PRESET_AGGREGATE[GL_LIMITS_OPTION_2M]),
    ("products", "gl_products_aggregate", "Products - Comp/OP Agg", GL_PRESET_AGGREGATE[GL_LIMITS_OPTION_2M]),
)


@dataclass(frozen=True)
class COIGenerationOptions:
    desc_font_size: int = 8
    coi_type: str | None = None
    selected_vehicle_count: int = 0
    telemetry: TelemetryService | None = field(default=None, compare=False)


@dataclass(frozen=True)
class COIGenerationResult:
    pdf: bytes | None
    signature: str
    correlation_id: str
    duration_ms: int


@dataclass(frozen=True)
class COIBulkPreparationResult:
    holder_name: str
    recipient_email: str
    errors: list[str]
    warnings: list[str]
    pdf: bytes | None = None
    filename: str | None = None
    correlation_id: str | None = None
    duration_ms: int | None = None


class COIWorkflowService:
    """Application service for COI payloads, validation, PDFs, and draft prep."""

    def __init__(
        self,
        session: Session | None = None,
        actor: AuditActor | None = None,
        generator_factory=COIGenerator,
    ):
        self.session = session
        self.actor = actor
        self.payload_service = COIService()
        self.generator_factory = generator_factory

    def build_generation_payload(self, policy, overrides: dict | None = None) -> dict:
        return self.payload_service.build_generation_payload(policy, overrides=overrides)

    def prepare_coi_data(self, policy):
        return self.payload_service.prepare_coi_data(policy)

    def default_description(
        self,
        policy,
        coi_type: str,
        selected_vehicle_objs,
        holder_name: str,
    ) -> str:
        _, desc_lines = self.prepare_coi_data(policy)
        if coi_type == "Lienholder":
            desc_lines = [line for line in desc_lines if not line.startswith("Vehicle List:")]
        desc_lines.append("Radius of Operation: Unlimited")
        if coi_type == "Additional Insured":
            desc_lines.append("Certificate Holder is also listed as an additional insured")
        elif coi_type == "Lienholder":
            veh_str = " ".join(
                _format_vehicle_for_description(vehicle)
                for vehicle in (selected_vehicle_objs or [])
            )
            if not veh_str:
                veh_str = "[Selected Vehicles]"
            from core.policy_limits import format_policy_limits, resolve_policy_limits

            limits = format_policy_limits(resolve_policy_limits(policy))
            comp = limits.get("comp_deductible") or "-"
            coll = limits.get("coll_deductible") or "-"
            holder_token = (holder_name or "").strip() or "[Certificate Holder Name]"
            desc_lines.append(
                f"{holder_token} is also listed as a Loss Payee for {veh_str} "
                f"with Comp Ded: {comp} / Coll Ded: {coll}"
            )
        return "\n".join(desc_lines)

    def safe_coi_pdf_filename(self, insured_name: str, holder_name: str) -> str:
        return safe_coi_pdf_filename(insured_name, holder_name)

    def safe_bulk_zip_filename(self, insured_name: str) -> str:
        return safe_bulk_zip_filename(insured_name)

    def email_subject(self, insured_name: str) -> str:
        return build_coi_email_subject(insured_name)

    def email_body(self, insured_name: str) -> str:
        return build_coi_email_body(insured_name)

    def gmail_compose_url(self, insured_name: str, recipient_email: str | None = None) -> str:
        return build_gmail_compose_url(insured_name, recipient_email)

    def input_signature(
        self,
        policy_data: dict,
        holder_data: dict,
        desc_font_size: int,
    ) -> str:
        return single_coi_input_signature(policy_data, holder_data, desc_font_size)

    def validate_generation(
        self,
        payload: dict,
        holder: dict,
        coi_type: str,
        selected_vehicles,
    ) -> tuple[list[str], list[str]]:
        return validate_coi_generation(payload, holder, coi_type, selected_vehicles)

    def generate_pdf(
        self,
        policy,
        holder: dict,
        options: COIGenerationOptions | None = None,
        *,
        payload_overrides: dict | None = None,
    ) -> COIGenerationResult:
        options = options or COIGenerationOptions()
        policy_data = self.build_generation_payload(policy, overrides=payload_overrides)
        signature = single_coi_input_signature(policy_data, holder, options.desc_font_size)
        run_id = new_correlation_id("coi")
        started_at = time.perf_counter()
        pdf = self.generator_factory().generate_coi(
            policy_data,
            holder,
            desc_font_size=options.desc_font_size,
        )
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        if options.telemetry is not None:
            options.telemetry.record_event(
                "coi_generated_single",
                category="coi",
                status="success" if pdf else "failure",
                correlation_id=run_id,
                object_type="policy",
                object_id=getattr(policy, "id", None),
                duration_ms=duration_ms,
                count_value=1 if pdf else None,
                message=None if pdf else "COI generator returned no PDF.",
                metadata={
                    "coi_type": options.coi_type,
                    "selected_vehicle_count": options.selected_vehicle_count,
                    "output_bytes": len(pdf) if pdf else 0,
                },
            )
        return COIGenerationResult(
            pdf=pdf,
            signature=signature,
            correlation_id=run_id,
            duration_ms=duration_ms,
        )

    def generate_pdf_from_payload(
        self,
        policy_data: dict,
        holder: dict,
        options: COIGenerationOptions | None = None,
        *,
        policy_id: int | None = None,
    ) -> COIGenerationResult:
        options = options or COIGenerationOptions()
        signature = single_coi_input_signature(
            policy_data,
            holder,
            options.desc_font_size,
        )
        run_id = new_correlation_id("coi")
        started_at = time.perf_counter()
        pdf = self.generator_factory().generate_coi(
            policy_data,
            holder,
            desc_font_size=options.desc_font_size,
        )
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        if options.telemetry is not None:
            options.telemetry.record_event(
                "coi_generated_single",
                category="coi",
                status="success" if pdf else "failure",
                correlation_id=run_id,
                object_type="policy" if policy_id is not None else None,
                object_id=policy_id,
                duration_ms=duration_ms,
                count_value=1 if pdf else None,
                message=None if pdf else "COI generator returned no PDF.",
                metadata={
                    "coi_type": options.coi_type or policy_data.get("coi_type"),
                    "selected_vehicle_count": options.selected_vehicle_count,
                    "output_bytes": len(pdf) if pdf else 0,
                },
            )
        return COIGenerationResult(
            pdf=pdf,
            signature=signature,
            correlation_id=run_id,
            duration_ms=duration_ms,
        )

    def prepare_bulk_pdf(
        self,
        *,
        policy_data: dict,
        holder_data: dict,
        insured_name: str,
        holder_name: str,
        recipient_email: str,
        coi_type: str,
        selected_vehicles,
        desc_font_size: int,
    ) -> COIBulkPreparationResult:
        errors, warnings = self.validate_generation(
            policy_data,
            holder_data,
            coi_type,
            selected_vehicles,
        )
        if errors:
            return COIBulkPreparationResult(
                holder_name=holder_name,
                recipient_email=recipient_email,
                errors=errors,
                warnings=warnings,
            )
        result = self.generate_pdf_from_payload(
            policy_data,
            holder_data,
            COIGenerationOptions(
                desc_font_size=desc_font_size,
                coi_type=coi_type,
                selected_vehicle_count=len(selected_vehicles or []),
            ),
        )
        return COIBulkPreparationResult(
            holder_name=holder_name,
            recipient_email=recipient_email,
            errors=[],
            warnings=warnings,
            pdf=result.pdf,
            filename=safe_coi_pdf_filename(insured_name, holder_name),
            correlation_id=result.correlation_id,
            duration_ms=result.duration_ms,
        )

    def prepare_draft_operation(self, **kwargs):
        if self.session is None:
            raise ValueError("A database session is required to prepare draft operations.")
        return COIDraftOperationService(self.session).prepare(**kwargs)


def build_coi_email_subject(insured_name: str) -> str:
    safe_insured = (insured_name or "").strip() or "Insured"
    return f"COI for {safe_insured} - Truckers National Insurance \U0001f69a\U0001f4cb"


def build_coi_email_body(insured_name: str) -> str:
    safe_insured = (insured_name or "").strip() or "the insured"
    return f"Good day,\n\nPlease see the COI for {safe_insured}.\n\nBest Regards,"


def normalize_email_recipients(recipient_email: str | None = None) -> str:
    result = validate_recipients(recipient_email)
    return result.normalized if not result.invalid_tokens else ""


def build_gmail_compose_url(
    insured_name: str,
    recipient_email: str | None = None,
) -> str:
    params = {
        "view": "cm",
        "fs": "1",
        "to": normalize_email_recipients(recipient_email),
        "su": build_coi_email_subject(insured_name),
        "body": build_coi_email_body(insured_name),
    }
    return "https://mail.google.com/mail/?" + urlencode(params)


def single_coi_input_signature(
    policy_data: dict,
    holder_data: dict,
    desc_font_size: int,
) -> str:
    return hashlib.sha256(
        pickle.dumps((policy_data, holder_data, desc_font_size), protocol=5)
    ).hexdigest()


def safe_coi_pdf_filename(insured_name: str, holder_name: str) -> str:
    safe_insured = (insured_name or "").strip() or "Unknown Insured"
    safe_holder = (holder_name or "").strip() or "Unknown Holder"
    filename = f"COI - {safe_insured} - {safe_holder}.pdf"
    filename = re.sub(r'[\\/:*?"<>|]+', " ", filename)
    return re.sub(r"\s+", " ", filename).strip()


def safe_bulk_zip_filename(insured_name: str) -> str:
    safe_insured = (insured_name or "").strip() or "Unknown Insured"
    filename = f"COIs - {safe_insured} - Bulk.zip"
    filename = re.sub(r'[\\/:*?"<>|]+', " ", filename)
    return re.sub(r"\s+", " ", filename).strip()


def clean_coi_text(value) -> str:
    text = str(value or "").replace("\u200b", "").strip()
    if text.lower() in {"", "null", "none", "n/a", "nan", "-"}:
        return ""
    return text


def has_meaningful_limit(value) -> bool:
    text = clean_coi_text(value)
    return bool(text and re.search(r"\d", text))


def validate_coi_generation(
    p_data: dict,
    h_data: dict,
    coi_type: str,
    selected_vehicle_objs,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    required = {
        "Holder Name": h_data.get("name"),
        "Insured Name": p_data.get("insured_name"),
        "Insurer Legal Name": p_data.get("carrier_name"),
        "Policy Number": p_data.get("policy_number"),
        "Effective Date": p_data.get("effective_date"),
        "Expiration Date": p_data.get("expiration_date"),
    }
    for label, value in required.items():
        if not clean_coi_text(value):
            errors.append(f"{label} is required.")

    if p_data.get("has_general_liability"):
        if p_data.get("gl_limits_preset") == "Custom":
            for _key, payload_key, label, _default in GL_CUSTOM_FIELD_SPECS:
                if not has_meaningful_limit(p_data.get(payload_key)):
                    errors.append(f"General Liability Custom: {label} is required.")
        elif not has_meaningful_limit(p_data.get("gl_general_aggregate")):
            errors.append("General Liability is selected but limits are missing.")
    if p_data.get("has_auto_liability") and not has_meaningful_limit(p_data.get("liability_limit")):
        errors.append("Automobile Liability is selected but auto combined-single limit is missing.")
    if p_data.get("has_cargo") and not has_meaningful_limit(p_data.get("cargo_limit")):
        errors.append("Motor Truck Cargo is selected but cargo limit is missing.")
    if coi_type == "Lienholder":
        if not selected_vehicle_objs:
            errors.append("Lienholder COIs require at least one selected vehicle.")
        if not has_meaningful_limit(p_data.get("comp_deductible")):
            warnings.append("Comp deductible is missing; the PDF will show a blank/placeholder value.")
        if not has_meaningful_limit(p_data.get("coll_deductible")):
            warnings.append("Collision deductible is missing; the PDF will show a blank/placeholder value.")

    for label, value in {
        "NAIC number": p_data.get("naic_number"),
        "Insured address": p_data.get("insured_address"),
    }.items():
        if not clean_coi_text(value):
            warnings.append(f"{label} is blank.")

    if not (p_data.get("has_general_liability") or p_data.get("has_auto_liability") or p_data.get("has_cargo")):
        warnings.append("No coverage sections are selected.")
    return errors, warnings


def _format_vehicle_for_description(vehicle) -> str:
    from utils.vehicle_utils import get_vehicle_model_for_display

    parts = [
        str(getattr(vehicle, "year", "") or "").strip(),
        str(getattr(vehicle, "make", "") or "").strip(),
        get_vehicle_model_for_display(vehicle),
    ]
    head = " ".join(part for part in parts if part) or "Vehicle"
    return f"{head} (VIN: {getattr(vehicle, 'vin', None) or 'N/A'})"
