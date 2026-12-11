"""Cancellation request and Statement of No Loss generation shared by pages and assistant."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from core.application.artifact_storage import ArtifactNotFoundError, ArtifactStore
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import COIWorkflowService
from core.application.document_fingerprints import (
    pdf_sha256,
    record_fingerprint,
    stamp_document_id,
)
from core.application.document_issuances import (
    DOCUMENT_KIND_CANCELLATION,
    DOCUMENT_KIND_NO_LOSS,
    record_document_issuance,
)
from core.application.notifications import NotificationService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.database import LetterPreview
from modules.cancellation import CancellationGenerator
from modules.cancellation.generator import safe_cancellation_pdf_filename
from modules.no_loss import NoLossGenerator
from modules.no_loss.generator import safe_no_loss_pdf_filename
from policyextract._util.ids import new_correlation_id

logger = logging.getLogger(__name__)

# A preview is a short-lived download; after this it is purged from storage.
LETTER_PREVIEW_TTL = timedelta(hours=1)


@dataclass(frozen=True)
class LetterKind:
    name: str
    title: str
    generator: Any
    filename: Any
    audit_action: str
    audit_source: str
    route_prefix: str
    download_audit_action: str
    issuance_kind: str


LETTER_KINDS = {
    "cancellation": LetterKind(
        "cancellation",
        "Cancellation request",
        CancellationGenerator,
        safe_cancellation_pdf_filename,
        "cancellation.generated",
        "cancellation_pdf",
        "/cancellation/create",
        "cancellation.downloaded",
        DOCUMENT_KIND_CANCELLATION,
    ),
    "no_loss": LetterKind(
        "no_loss",
        "Statement of No Loss",
        NoLossGenerator,
        safe_no_loss_pdf_filename,
        "no_loss.generated",
        "no_loss_pdf",
        "/no-loss/create",
        "no_loss.downloaded",
        DOCUMENT_KIND_NO_LOSS,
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


@dataclass(frozen=True)
class LoadedLetter:
    """A stored preview the caller is allowed to read, with its bytes."""

    row: LetterPreview
    pdf: bytes

    @property
    def filename(self) -> str:
        return str(self.row.filename)


def letter_preview_visible(
    session: Session, *, kind: str, preview_uuid: Any, user_id: int | None
) -> bool:
    """True when ``preview_uuid`` names a live preview of ``kind`` owned by ``user_id``."""
    if not isinstance(preview_uuid, str) or len(preview_uuid) != 36 or kind not in LETTER_KINDS:
        return False
    row = (
        session.query(LetterPreview)
        .filter(LetterPreview.preview_uuid == preview_uuid, LetterPreview.kind == kind)
        .one_or_none()
    )
    return (
        row is not None and row.created_by_user_id == user_id and row.expires_at > datetime.utcnow()
    )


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
    def _failure_message(letter: LetterKind, correlation_id: str) -> str:
        return f"The {letter.title} could not be generated. Reference {correlation_id}."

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
        correlation_id = new_correlation_id(kind)
        try:
            pdf = letter.generator().generate(payload)
        except Exception as exc:
            # Generator failures can carry template paths and parser internals.
            # Keep the diagnostic server-side, keyed by the correlation id the
            # user sees, and hand back a fixed message.
            logger.error(
                "letter generation failed",
                extra={
                    "event": "letter.generation_failed",
                    "correlation_id": correlation_id,
                    "kind": kind,
                    "policy_id": int(policy.id),
                    "error_type": type(exc).__name__,
                },
                exc_info=exc,
            )
            return GeneratedLetter(errors=(self._failure_message(letter, correlation_id),))
        if not pdf:
            logger.error(
                "letter generation returned no content",
                extra={
                    "event": "letter.generation_failed",
                    "correlation_id": correlation_id,
                    "kind": kind,
                    "policy_id": int(policy.id),
                },
            )
            return GeneratedLetter(errors=(self._failure_message(letter, correlation_id),))
        pdf = stamp_document_id(pdf)
        insured_name = str(payload.get("insured_name") or "")
        # The preview is the final document, so record it now: a copy saved from
        # the preview viewer is as verifiable as a download.
        record_fingerprint(
            self.session,
            pdf,
            document_kind=letter.issuance_kind,
            policy=policy,
            holder_name=insured_name or str(policy.insured_name or ""),
            actor=self.actor,
        )
        filename = letter.filename(insured_name, str(payload.get("policy_number") or ""))
        preview_uuid = str(uuid4())
        storage_key = f"letters/{kind}/{preview_uuid}.pdf"
        now = datetime.utcnow()
        self.artifact_store.put(storage_key, pdf, content_type="application/pdf")
        self.session.add(
            LetterPreview(
                preview_uuid=preview_uuid,
                kind=kind,
                storage_key=storage_key,
                filename=filename,
                byte_count=len(pdf),
                sha256=hashlib.sha256(pdf).hexdigest(),
                policy_id=int(policy.id),
                insured_name=insured_name,
                correlation_id=correlation_id,
                created_by_user_id=self.actor.user_id if self.actor else None,
                created_at=now,
                expires_at=now + LETTER_PREVIEW_TTL,
            )
        )
        self.session.flush()
        COIDeliveryService(self.session, actor=self.actor).record_coi_audit(
            letter.audit_action,
            "success",
            policy_id=int(policy.id),
            correlation_id=correlation_id,
            category="document",
            metadata={"source": letter.audit_source, "byte_count": len(pdf)},
        )
        return GeneratedLetter(
            preview_key=preview_uuid,
            filename=filename,
            policy_id=int(policy.id),
            insured_name=insured_name,
            correlation_id=correlation_id,
        )

    def load(self, kind: str, preview_uuid: str) -> LoadedLetter | None:
        """Return the preview and its bytes when the actor owns it and it is live.

        Anything else (unknown id, another person's preview, expired, or bytes
        already purged) is ``None`` so callers answer with one generic 404.
        """
        if kind not in LETTER_KINDS or len(preview_uuid or "") != 36:
            return None
        row = (
            self.session.query(LetterPreview)
            .filter(LetterPreview.preview_uuid == preview_uuid, LetterPreview.kind == kind)
            .one_or_none()
        )
        if row is None or row.expires_at <= datetime.utcnow():
            return None
        if row.created_by_user_id != (self.actor.user_id if self.actor else None):
            return None
        try:
            pdf = bytes(self.artifact_store.get(str(row.storage_key)))
        except ArtifactNotFoundError:
            return None
        return LoadedLetter(row=row, pdf=pdf)

    def record_download(self, loaded: LoadedLetter) -> bool:
        """Record the first download of a preview as a document issuance.

        The policy, insured name and correlation id come from the stored row,
        never from the request. Later downloads of the same preview record
        nothing, so a prefetch or a repeated click does not inflate counts.
        """
        row = loaded.row
        letter = LETTER_KINDS[str(row.kind)]
        now = datetime.utcnow()
        claimed = (
            self.session.query(LetterPreview)
            .filter(LetterPreview.id == row.id, LetterPreview.issued_at.is_(None))
            .update({LetterPreview.issued_at: now}, synchronize_session=False)
        )
        if not claimed:
            return False
        policy = (
            PortfolioService(self.session, actor=self.actor).get_policy_by_id(int(row.policy_id))
            if row.policy_id is not None
            else None
        )
        if policy is None:
            return True
        COIDeliveryService(self.session, actor=self.actor).record_coi_audit(
            letter.download_audit_action,
            "success",
            policy_id=int(policy.id),
            correlation_id=str(row.correlation_id),
            category="document",
            metadata={
                "source": letter.audit_source,
                "byte_count": int(row.byte_count),
                "preview_uuid": str(row.preview_uuid),
            },
        )
        issuance = record_document_issuance(
            self.session,
            policy=policy,
            document_kind=letter.issuance_kind,
            holder_name=str(row.insured_name or "") or str(policy.insured_name or ""),
            delivery_channel="single_pdf",
            actor_user_id=self.actor.user_id if self.actor else None,
            actor_email=self.actor.email if self.actor else None,
            correlation_id=str(row.correlation_id),
            issued_at=now,
            content_sha256=pdf_sha256(loaded.pdf),
        )
        if letter.issuance_kind == DOCUMENT_KIND_CANCELLATION:
            # Same transaction as the issuance: the policy now shows on Pending
            # Cancellations, and admins and its sales manager hear about it.
            NotificationService(self.session).on_cancellation_letter(
                policy,
                issuance_id=int(issuance.id),
                actor_user_id=self.actor.user_id if self.actor else None,
            )
        return True

    def purge_expired(self, *, now: datetime | None = None, limit: int = 200) -> tuple[int, int]:
        """Delete expired previews and their bytes. Returns (deleted, errors).

        A row whose bytes could not be deleted is kept for the next run.
        """
        timestamp = now or datetime.utcnow()
        rows = (
            self.session.query(LetterPreview)
            .filter(LetterPreview.expires_at <= timestamp)
            .order_by(LetterPreview.expires_at)
            .limit(limit)
            .all()
        )
        deleted = 0
        errors = 0
        for row in rows:
            try:
                self.artifact_store.delete(str(row.storage_key))
            except ArtifactNotFoundError:
                pass
            except Exception:
                logger.exception(
                    "letter preview delete failed",
                    extra={"event": "letter.preview_purge_failed", "preview_id": int(row.id)},
                )
                errors += 1
                continue
            self.session.delete(row)
            deleted += 1
        self.session.flush()
        return deleted, errors
