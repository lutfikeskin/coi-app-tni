"""Cancellation request and Statement of No Loss generation shared by pages and assistant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from core.application.artifact_storage import ArtifactStore
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import COIWorkflowService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.telemetry import new_correlation_id
from modules.cancellation import CancellationGenerator
from modules.cancellation.generator import safe_cancellation_pdf_filename
from modules.no_loss import NoLossGenerator
from modules.no_loss.generator import safe_no_loss_pdf_filename


@dataclass(frozen=True)
class LetterKind:
    name: str
    title: str
    generator: Any
    filename: Any
    audit_action: str
    audit_source: str
    route_prefix: str


LETTER_KINDS = {
    "cancellation": LetterKind(
        "cancellation",
        "Cancellation request",
        CancellationGenerator,
        safe_cancellation_pdf_filename,
        "cancellation.generated",
        "cancellation_pdf",
        "/cancellation/create",
    ),
    "no_loss": LetterKind(
        "no_loss",
        "Statement of No Loss",
        NoLossGenerator,
        safe_no_loss_pdf_filename,
        "no_loss.generated",
        "no_loss_pdf",
        "/no-loss/create",
    ),
}


@dataclass(frozen=True)
class GeneratedLetter:
    errors: tuple[str, ...] = ()
    preview_key: str = ""
    filename: str = ""
    policy_id: int | None = None
    insured_name: str = ""
    correlation_id: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors


class LetterDocumentService:
    """Generate a letter PDF into short-lived artifact storage and audit it.

    The caller commits. Downloading through the page route records the
    document issuance, exactly as before.
    """

    def __init__(
        self,
        session: Session,
        artifact_store: ArtifactStore,
        *,
        actor: AuditActor | None = None,
    ) -> None:
        self.session = session
        self.artifact_store = artifact_store
        self.actor = actor

    def payload(self, policy, overlay: dict[str, str | date | None]) -> dict:
        base = COIWorkflowService(session=self.session, actor=self.actor).build_generation_payload(
            policy
        )
        payload = dict(base)
        payload.update(overlay)
        return payload

    @staticmethod
    def validate(payload: dict) -> tuple[str, ...]:
        errors = []
        if not str(payload.get("insured_name") or "").strip():
            errors.append("Insured name is required.")
        if not str(payload.get("policy_number") or "").strip():
            errors.append("Policy number is required.")
        return tuple(errors)

    def generate(
        self, kind: str, policy_id: int, overlay: dict[str, str | date | None]
    ) -> GeneratedLetter:
        letter = LETTER_KINDS[kind]
        policy = PortfolioService(self.session, actor=self.actor).get_policy_by_id(policy_id)
        if policy is None:
            return GeneratedLetter(errors=("That policy was not found.",))
        payload = self.payload(policy, overlay)
        errors = self.validate(payload)
        if errors:
            return GeneratedLetter(errors=errors)
        try:
            pdf = letter.generator().generate(payload)
            generation_error = None
        except Exception as exc:
            pdf = None
            generation_error = str(exc)
        if pdf is None or generation_error:
            return GeneratedLetter(
                errors=(generation_error or f"The {letter.title} could not be generated.",)
            )
        preview_key = str(uuid4())
        self.artifact_store.put(preview_key, pdf, content_type="application/pdf")
        correlation_id = new_correlation_id(kind)
        COIDeliveryService(self.session, actor=self.actor).record_coi_audit(
            letter.audit_action,
            "success",
            policy_id=int(policy.id),
            correlation_id=correlation_id,
            category="document",
            metadata={"source": letter.audit_source, "byte_count": len(pdf)},
        )
        insured_name = str(payload.get("insured_name") or "")
        return GeneratedLetter(
            preview_key=preview_key,
            filename=letter.filename(insured_name, str(payload.get("policy_number") or "")),
            policy_id=int(policy.id),
            insured_name=insured_name,
            correlation_id=correlation_id,
        )
