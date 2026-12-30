"""Framework-neutral COI workflow helpers."""

from __future__ import annotations

import hashlib
import pickle
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from core.application.coi_physical_damage import selected_physical_damage
from core.application.coi_snapshots import PrintedPolicy
from core.application.document_issuances import record_certificate_issuance
from core.application.policy_persistence import PolicyPersistenceService
from core.audit import AuditActor, AuditService
from core.coi_draft_operations import COIDraftOperationService, validate_recipients
from core.coi_payload import COIService
from core.collection_compare import additional_interest_compare_sig
from core.database import DocumentIssuance, Policy
from core.telemetry import TelemetryService
from modules.coi import COIGenerator
from modules.coi.constants import GL_CUSTOM_FIELD_SPECS
from modules.coi.holders import build_full_address
from policyextract._util.ids import new_correlation_id
from policyextract.ontology.display import format_limit_for_pdf
from utils.vehicle_utils import get_vehicle_model_for_display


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


@dataclass(frozen=True)
class COIGeneratedInterest:
    policy_id: int
    holder_name: str
    address: str = ""
    city: str = ""
    state: str = ""
    zip_code: str = ""
    interest_type: str = "Certificate Holder"
    # Issued to the named insured itself: an issuance, not an interest on the policy.
    own_name: bool = False


@dataclass(frozen=True)
class COIInterestRecordResult:
    created: bool
    interest_id: int


_ADDITIONAL_INSURED_CLAUSE = "Certificate Holder is also listed as an additional insured"


def align_additional_insured_clause(text, overrides):
    """A blanket assertion would contradict an explicit No on a coverage row."""
    if any(key.endswith("_addl_insd") and value == "N" for key, value in overrides.items()):
        return "\n".join(
            line for line in text.splitlines() if line.strip() != _ADDITIONAL_INSURED_CLAUSE
        )
    return text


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

    def prepare_coi_data(self, policy, vehicles=None):
        return self.payload_service.prepare_coi_data(policy, vehicles=vehicles)

    def default_description(
        self,
        policy,
        coi_type: str,
        selected_vehicle_objs,
        holder_name: str,
        typed_deductibles: tuple[str, str] = ("", ""),
    ) -> str:
        """Standard remarks. ``typed_deductibles`` count only without a Comp/Coll schedule."""
        # A selection limits the Vehicle List to those vehicles; none lists them all.
        _, desc_lines = self.prepare_coi_data(policy, vehicles=selected_vehicle_objs or None)
        if coi_type == "Lienholder":
            desc_lines = [line for line in desc_lines if not line.startswith("Vehicle List:")]
        desc_lines.append("Radius of Operation: Unlimited")
        if coi_type == "Additional Insured":
            desc_lines.append(_ADDITIONAL_INSURED_CLAUSE)
        elif coi_type == "Lienholder":
            veh_str = " ".join(
                _format_vehicle_for_description(vehicle)
                for vehicle in (selected_vehicle_objs or [])
            )
            if not veh_str:
                veh_str = "[Selected Vehicles]"
            selected = selected_physical_damage(policy, selected_vehicle_objs)
            amounts = (selected.comp, selected.coll) if selected.scheduled else typed_deductibles
            comp, coll = (format_limit_for_pdf(amount) or "\u2014" for amount in amounts)
            holder_token = (holder_name or "").strip() or "[Certificate Holder Name]"
            desc_lines.append(
                f"{holder_token} is also listed as a Loss Payee for {veh_str} "
                f"with Comp Ded: {comp} / Coll Ded: {coll}"
            )
        return "\n".join(desc_lines)

    def refresh_vehicle_description(
        self,
        text: str,
        policy,
        coi_type: str,
        selected_vehicles,
        holder_name: str,
        typed_deductibles: tuple[str, str] = ("", ""),
    ) -> str:
        """Keep operator notes while refreshing the standard vehicle lines."""

        def vehicle_line(line):
            return line.lstrip().startswith(("Vehicle List:", "BAP symbols (")) or (
                " is also listed as a Loss Payee for " in line and "with Comp Ded:" in line
            )

        current = self.default_description(
            policy, coi_type, selected_vehicles, holder_name, typed_deductibles
        )
        required = [line for line in current.splitlines() if vehicle_line(line)]
        existing = text.splitlines()
        if [line for line in existing if vehicle_line(line)] == required:
            return text
        notes = [line for line in existing if not vehicle_line(line)]
        return "\n".join([*required, *notes])

    def purge_expired_drafts(self) -> int:
        if self.session is None:
            raise ValueError("A database session is required to purge draft operations.")
        attachment_count, operation_count = COIDraftOperationService(self.session).purge_expired()
        return int(attachment_count or 0) + int(operation_count or 0)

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
        return _generate_pdf_core(
            self.generator_factory,
            policy_data,
            holder,
            options,
            policy_id=getattr(policy, "id", None),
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
        return _generate_pdf_core(
            self.generator_factory,
            policy_data,
            holder,
            options,
            policy_id=policy_id,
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

    def record_generated_interest(
        self,
        interest: COIGeneratedInterest,
        *,
        correlation_id: str | None = None,
    ) -> COIInterestRecordResult:
        """Append a generated COI holder to a policy without replacing manual interests."""
        if self.session is None:
            raise ValueError("A database session is required to record a COI holder.")

        holder_name = clean_coi_text(interest.holder_name)
        if not holder_name:
            raise ValueError("Holder name is required.")
        allowed_types = {"Certificate Holder", "Additional Insured", "Lienholder"}
        interest_type = clean_coi_text(interest.interest_type)
        if interest_type not in allowed_types:
            raise ValueError("Unsupported COI interest type.")

        policy = self.session.get(Policy, interest.policy_id)
        if policy is None:
            raise ValueError("Policy not found.")

        candidate = {
            "name": holder_name,
            "address": build_full_address(
                interest.address,
                interest.city,
                interest.state,
                interest.zip_code,
            ),
            "interest_type": interest_type,
        }
        candidate_sig = additional_interest_compare_sig(candidate)
        for existing in policy.additional_interests:
            if additional_interest_compare_sig(existing) == candidate_sig:
                return COIInterestRecordResult(created=False, interest_id=existing.id)

        created, message, interest_id = PolicyPersistenceService(
            self.session, actor=self.actor
        ).record_coi_generated_interest(
            policy,
            candidate,
            correlation_id=correlation_id,
            interest_type=interest_type,
        )
        if not created and interest_id is None:
            raise ValueError(message)

        AuditService(self.session).record(
            "coi.additional_interest_recorded",
            category="coi",
            outcome="success",
            actor=self.actor,
            correlation_id=correlation_id,
            object_type="policy",
            object_id=policy.id,
            metadata={"coi_type": interest_type, "status": "created"},
            commit=False,
        )
        # Caller owns the transaction (UnitOfWork / session_scope). Flush so
        # interest_id is available without a nested commit.
        self.session.flush()
        return COIInterestRecordResult(created=created, interest_id=interest_id)

    def record_certificate_issuance(
        self,
        interest: COIGeneratedInterest,
        *,
        interest_id: int | None,
        delivery_channel: str,
        correlation_id: str | None = None,
        batch_uuid: str | None = None,
        content_sha256: str | None = None,
        policies: tuple[PrintedPolicy, ...] = (),
        tenant_id: int = 1,
    ) -> DocumentIssuance:
        """Record one delivered certificate even when the holder already exists."""
        if self.session is None:
            raise ValueError("A database session is required to record a document issuance.")
        policy = self.session.get(Policy, interest.policy_id)
        if policy is None:
            raise ValueError("Policy not found.")
        return record_certificate_issuance(
            self.session,
            policy=policy,
            holder_name=clean_coi_text(interest.holder_name),
            holder_address=build_full_address(
                interest.address,
                interest.city,
                interest.state,
                interest.zip_code,
            ),
            interest_type=clean_coi_text(interest.interest_type) or None,
            additional_interest_id=interest_id,
            delivery_channel=delivery_channel,
            batch_uuid=batch_uuid,
            actor_user_id=self.actor.user_id if self.actor is not None else None,
            actor_email=self.actor.email if self.actor is not None else None,
            correlation_id=correlation_id,
            content_sha256=content_sha256,
            policies=policies,
            tenant_id=tenant_id,
        )

    def prepare_draft_operation(self, **kwargs):
        if self.session is None:
            raise ValueError("A database session is required to prepare draft operations.")
        return COIDraftOperationService(self.session).prepare(**kwargs)


def _generate_pdf_core(
    generator_factory,
    policy_data: dict,
    holder: dict,
    options: COIGenerationOptions,
    *,
    policy_id: int | None = None,
) -> COIGenerationResult:
    signature = single_coi_input_signature(policy_data, holder, options.desc_font_size)
    run_id = new_correlation_id("coi")
    started_at = time.perf_counter()
    pdf = generator_factory().generate_coi(
        policy_data,
        holder,
        desc_font_size=options.desc_font_size,
    )
    duration_ms = int((time.perf_counter() - started_at) * 1000)
    if options.telemetry is not None:
        coi_type = options.coi_type or policy_data.get("coi_type")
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
                "coi_type": coi_type,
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
    warnings: list[str] = list(p_data.get("policy_warnings", ()))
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
        elif not has_meaningful_limit(
            p_data.get(
                "gl_occurrence_limit" if p_data.get("gl_policy_backed") else "gl_general_aggregate"
            )
        ):
            errors.append("General Liability is selected but limits are missing.")
    if p_data.get("has_auto_liability") and not has_meaningful_limit(p_data.get("liability_limit")):
        errors.append("Automobile Liability is selected but auto combined-single limit is missing.")
    if p_data.get("has_non_trucking_liability") and not has_meaningful_limit(
        p_data.get("non_trucking_liability_limit")
    ):
        # Never certify NTL without a limit, and never invent one. The COI form has
        # no NTL limit input, so the fix is to add the limit to the policy.
        ntl_label = clean_coi_text(p_data.get("non_trucking_liability_label")) or (
            "Non-Trucking Liability"
        )
        errors.append(
            f"{ntl_label} is on the policy but has no limit. "
            "Add the limit to the policy before issuing a certificate."
        )
    if p_data.get("has_cargo") and not has_meaningful_limit(p_data.get("cargo_limit")):
        errors.append("Motor Truck Cargo is selected but cargo limit is missing.")
    if p_data.get("has_reefer"):
        if not p_data.get("has_cargo"):
            errors.append("Reefer Breakdown requires Motor Truck Cargo to be selected.")
        elif not has_meaningful_limit(p_data.get("reefer_limit")):
            errors.append("Reefer Breakdown is selected but reefer limit is missing.")
        if not has_meaningful_limit(p_data.get("reefer_deductible")):
            warnings.append(
                "Reefer Breakdown deductible is missing; the PDF will show a blank/placeholder value."
            )
    if coi_type == "Lienholder":
        if not selected_vehicle_objs:
            errors.append("Lienholder COIs require at least one selected vehicle.")
        if not has_meaningful_limit(p_data.get("comp_deductible")):
            warnings.append(
                "Comp deductible is missing; the PDF will show a blank/placeholder value."
            )
        if not has_meaningful_limit(p_data.get("coll_deductible")):
            warnings.append(
                "Collision deductible is missing; the PDF will show a blank/placeholder value."
            )

    for label, value in {
        "NAIC number": p_data.get("naic_number"),
        "Insured address": p_data.get("insured_address"),
    }.items():
        if not clean_coi_text(value):
            warnings.append(f"{label} is blank.")

    if not (
        p_data.get("has_general_liability")
        or p_data.get("has_auto_liability")
        or p_data.get("has_non_trucking_liability")
        or p_data.get("has_cargo")
        or p_data.get("line_sources")
    ):
        warnings.append("No coverage sections are selected.")
    return errors, warnings


def _format_vehicle_for_description(vehicle) -> str:
    parts = [
        str(getattr(vehicle, "year", "") or "").strip(),
        str(getattr(vehicle, "make", "") or "").strip(),
        get_vehicle_model_for_display(vehicle),
    ]
    head = " ".join(part for part in parts if part) or "Vehicle"
    return f"{head} (VIN: {getattr(vehicle, 'vin', None) or 'N/A'})"
