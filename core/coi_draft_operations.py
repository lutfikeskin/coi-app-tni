"""Persistent, resumable COI Gmail draft operations."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from core.database import COIEmailOperation
from core.gmail_service import (
    GMAIL_DRAFT_MAX_ATTACHMENT_BYTES,
    GmailDraftAmbiguousError,
    GmailDraftError,
    build_gmail_draft_compose_url,
    build_gmail_service,
    coi_operation_message_id,
    create_gmail_draft,
    ensure_gmail_credentials,
    extract_draft_message_id,
    find_gmail_draft_by_message_id,
)

logger = logging.getLogger(__name__)

PDF_RETENTION_DAYS = max(1, int(os.getenv("COI_DRAFT_PDF_RETENTION_DAYS", "30")))
OPERATION_RETENTION_DAYS = max(
    PDF_RETENTION_DAYS,
    int(os.getenv("COI_DRAFT_OPERATION_RETENTION_DAYS", "365")),
)
STALE_PROCESSING_MINUTES = 5
# Only these states may be re-checked against Gmail; queued/prepared/processing
# operations are still owned by the normal processing path.
RECONCILABLE_STATUSES = frozenset({"ambiguous", "failed"})

_LOCAL_RE = re.compile(r'^[^\s<>(),;:"\[\]\\]{1,64}$', re.UNICODE)
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)


@dataclass(frozen=True)
class RecipientValidationResult:
    addresses: tuple[str, ...]
    invalid_tokens: tuple[str, ...]
    is_blank: bool

    @property
    def normalized(self) -> str:
        return ",".join(self.addresses)

    @property
    def is_valid(self) -> bool:
        return not self.invalid_tokens and bool(self.addresses)


@dataclass(frozen=True)
class COIDraftOperationResult:
    """Detached, presentation-safe snapshot of a draft operation."""

    operation_uuid: str
    batch_uuid: str | None
    holder_name: str
    recipients: tuple[str, ...]
    cc: tuple[str, ...]
    status: str
    attempt_count: int
    provider_url: str
    error_message: str

    @property
    def recipient_display(self) -> str:
        return ", ".join(self.recipients)

    @property
    def cc_display(self) -> str:
        return ", ".join(self.cc)


def _normalize_address(token: str) -> str | None:
    if token.count("@") != 1:
        return None
    local, domain = token.rsplit("@", 1)
    if not _LOCAL_RE.fullmatch(local) or len(token) > 254:
        return None
    try:
        ascii_domain = domain.rstrip(".").encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return None
    labels = ascii_domain.split(".")
    if len(labels) < 2 or any(not _DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        return None
    return f"{local}@{ascii_domain}"


def validate_recipients(raw: str | None) -> RecipientValidationResult:
    """Parse bare email addresses separated by common holder-library delimiters."""
    value = (raw or "").strip()
    if not value:
        return RecipientValidationResult((), (), True)
    tokens = tuple(token for token in re.split(r"[\s,;/]+", value) if token)
    addresses: list[str] = []
    invalid: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        normalized = _normalize_address(token)
        if normalized is None:
            invalid.append(token)
            continue
        key = normalized.casefold()
        if key not in seen:
            addresses.append(normalized)
            seen.add(key)
    return RecipientValidationResult(tuple(addresses), tuple(invalid), False)


class COIDraftOperationService:
    def __init__(self, session: Session):
        self.session = session
        self.provider_contacted = False

    def enqueue(
        self,
        *,
        sender_email: str,
        recipient_text: str,
        cc_text: str = "",
        subject: str,
        body_text: str,
        attachment_bytes: bytes,
        attachment_filename: str,
        holder_name: str = "",
        policy_id: int | None = None,
        actor_user_id: int | None = None,
        batch_uuid: str | None = None,
        allow_blank_recipient: bool = False,
        initial_status: str = "queued",
    ) -> COIEmailOperation:
        if initial_status not in {"queued", "prepared"}:
            raise ValueError("Draft operation status must be queued or prepared.")
        recipients = validate_recipients(recipient_text)
        if recipients.invalid_tokens:
            raise ValueError("Invalid recipient address: " + ", ".join(recipients.invalid_tokens))
        if recipients.is_blank and not allow_blank_recipient:
            raise ValueError("At least one valid recipient email is required.")
        cc_recipients = validate_recipients(cc_text)
        if cc_recipients.invalid_tokens:
            raise ValueError("Invalid CC address: " + ", ".join(cc_recipients.invalid_tokens))
        if not attachment_bytes:
            raise ValueError("A generated COI PDF is required.")
        if len(attachment_bytes) > GMAIL_DRAFT_MAX_ATTACHMENT_BYTES:
            raise ValueError("COI PDF is too large to create a Gmail draft.")

        operation_uuid = str(uuid.uuid4())
        now = datetime.utcnow()
        operation = COIEmailOperation(
            operation_uuid=operation_uuid,
            batch_uuid=batch_uuid,
            policy_id=policy_id,
            actor_user_id=actor_user_id,
            sender_email=(sender_email or "").strip().lower(),
            holder_name=(holder_name or "").strip() or None,
            recipients_json=list(recipients.addresses),
            cc_recipients_json=list(cc_recipients.addresses),
            allow_blank_recipient=allow_blank_recipient,
            subject=subject,
            body_text=body_text,
            attachment_filename=attachment_filename,
            attachment_pdf=attachment_bytes,
            attachment_sha256=hashlib.sha256(attachment_bytes).hexdigest(),
            attachment_bytes=len(attachment_bytes),
            message_id_header=coi_operation_message_id(operation_uuid),
            status=initial_status,
            attempt_count=0,
            created_at=now,
            updated_at=now,
            attachment_expires_at=now + timedelta(days=PDF_RETENTION_DAYS),
        )
        self.session.add(operation)
        self.session.commit()
        self.session.refresh(operation)
        return operation

    def prepare(self, **kwargs) -> COIEmailOperation:
        """Persist a bulk draft without making it eligible for Gmail processing."""
        return self.enqueue(**kwargs, initial_status="prepared")

    @staticmethod
    def snapshot(operation: COIEmailOperation) -> COIDraftOperationResult:
        """Copy loaded ORM values into a result that survives session closure."""
        return COIDraftOperationResult(
            operation_uuid=operation.operation_uuid,
            batch_uuid=operation.batch_uuid,
            holder_name=operation.holder_name or "",
            recipients=tuple(operation.recipients_json or []),
            cc=tuple(operation.cc_recipients_json or []),
            status=operation.status,
            attempt_count=operation.attempt_count,
            provider_url=operation.provider_url or "",
            error_message=operation.error_message or "",
        )

    def get(self, operation_uuid: str) -> COIEmailOperation | None:
        return (
            self.session.query(COIEmailOperation)
            .filter(COIEmailOperation.operation_uuid == operation_uuid)
            .one_or_none()
        )

    def get_for_actor(
        self,
        operation_uuid: str,
        *,
        actor_user_id: int | None,
        policy_id: int | None,
    ) -> COIEmailOperation | None:
        """Load one operation only when it belongs to this actor and policy."""
        query = self.session.query(COIEmailOperation).filter(
            COIEmailOperation.operation_uuid == operation_uuid,
            COIEmailOperation.policy_id == policy_id,
        )
        if actor_user_id is None:
            query = query.filter(COIEmailOperation.actor_user_id.is_(None))
        else:
            query = query.filter(COIEmailOperation.actor_user_id == actor_user_id)
        return query.one_or_none()

    def list_operations(
        self,
        *,
        policy_id: int | None = None,
        actor_user_id: int | None = None,
        batch_uuid: str | None = None,
        limit: int = 100,
    ) -> list[COIEmailOperation]:
        query = self.session.query(COIEmailOperation)
        if policy_id is not None:
            query = query.filter(COIEmailOperation.policy_id == policy_id)
        if actor_user_id is not None:
            query = query.filter(COIEmailOperation.actor_user_id == actor_user_id)
        if batch_uuid is not None:
            query = query.filter(COIEmailOperation.batch_uuid == batch_uuid)
        return query.order_by(COIEmailOperation.created_at.desc()).limit(max(1, limit)).all()

    def list_operation_results(self, **kwargs) -> list[COIDraftOperationResult]:
        return [self.snapshot(operation) for operation in self.list_operations(**kwargs)]

    def find_single_operations(
        self,
        *,
        policy_id: int,
        actor_user_id: int | None,
        holder_name: str,
        attachment_sha256: str,
        limit: int = 20,
    ) -> list[COIEmailOperation]:
        """Single-flow draft rows for one attachment, newest first, without PDF bytes."""
        query = self.session.query(COIEmailOperation).filter(
            COIEmailOperation.policy_id == policy_id,
            COIEmailOperation.batch_uuid.is_(None),
            COIEmailOperation.attachment_sha256 == attachment_sha256,
        )
        cleaned_holder = (holder_name or "").strip()
        if cleaned_holder:
            query = query.filter(COIEmailOperation.holder_name == cleaned_holder)
        else:
            query = query.filter(COIEmailOperation.holder_name.is_(None))
        if actor_user_id is not None:
            query = query.filter(COIEmailOperation.actor_user_id == actor_user_id)
        return query.order_by(COIEmailOperation.created_at.desc()).limit(max(1, limit)).all()

    def queue_prepared_batch(
        self,
        *,
        batch_uuid: str,
        policy_id: int,
        actor_user_id: int | None,
    ) -> int:
        """Confirm one user's prepared batch and make it eligible for processing."""
        query = self.session.query(COIEmailOperation).filter(
            COIEmailOperation.batch_uuid == batch_uuid,
            COIEmailOperation.policy_id == policy_id,
            COIEmailOperation.status == "prepared",
        )
        if actor_user_id is None:
            query = query.filter(COIEmailOperation.actor_user_id.is_(None))
        else:
            query = query.filter(COIEmailOperation.actor_user_id == actor_user_id)
        changed = query.update(
            {
                COIEmailOperation.status: "queued",
                COIEmailOperation.updated_at: datetime.utcnow(),
            },
            synchronize_session=False,
        )
        self.session.commit()
        return changed

    def discard_prepared_batch(
        self,
        *,
        batch_uuid: str,
        policy_id: int,
        actor_user_id: int | None,
    ) -> int:
        """Delete only unconfirmed operations belonging to the requested batch."""
        query = self.session.query(COIEmailOperation).filter(
            COIEmailOperation.batch_uuid == batch_uuid,
            COIEmailOperation.policy_id == policy_id,
            COIEmailOperation.status == "prepared",
        )
        if actor_user_id is None:
            query = query.filter(COIEmailOperation.actor_user_id.is_(None))
        else:
            query = query.filter(COIEmailOperation.actor_user_id == actor_user_id)
        deleted = query.delete(synchronize_session=False)
        self.session.commit()
        return deleted

    def claim(self, operation_uuid: str) -> COIEmailOperation | None:
        now = datetime.utcnow()
        changed = (
            self.session.query(COIEmailOperation)
            .filter(
                COIEmailOperation.operation_uuid == operation_uuid,
                COIEmailOperation.status == "queued",
                COIEmailOperation.attachment_pdf.isnot(None),
            )
            .update(
                {
                    COIEmailOperation.status: "processing",
                    COIEmailOperation.started_at: now,
                    COIEmailOperation.updated_at: now,
                    COIEmailOperation.attempt_count: COIEmailOperation.attempt_count + 1,
                    COIEmailOperation.error_code: None,
                    COIEmailOperation.error_message: None,
                },
                synchronize_session=False,
            )
        )
        self.session.commit()
        if changed != 1:
            return None
        return self.get(operation_uuid)

    def _mark(
        self,
        operation: COIEmailOperation,
        *,
        status: str,
        error_code: str | None = None,
        error_message: str | None = None,
        draft: dict | None = None,
        account_email: str = "",
    ) -> COIEmailOperation:
        operation.status = status
        operation.updated_at = datetime.utcnow()
        operation.error_code = error_code
        operation.error_message = error_message
        if draft:
            operation.provider_draft_id = str(draft.get("id") or "") or None
            operation.provider_message_id = extract_draft_message_id(draft)
            operation.provider_url = build_gmail_draft_compose_url(
                operation.provider_message_id, account_email
            )
            operation.completed_at = datetime.utcnow()
        self.session.commit()
        self.session.refresh(operation)
        return operation

    def process(
        self,
        operation_uuid: str,
        *,
        credentials_info: dict,
        account_email: str,
        gmail_service=None,
    ) -> COIEmailOperation:
        self.provider_contacted = False
        operation = self.claim(operation_uuid)
        if operation is None:
            existing = self.get(operation_uuid)
            if existing is None:
                raise ValueError("COI draft operation was not found.")
            return existing
        sender_email = operation.sender_email
        to = ",".join(operation.recipients_json or [])
        cc = ",".join(operation.cc_recipients_json or [])
        subject = operation.subject
        body_text = operation.body_text
        attachment_bytes = operation.attachment_pdf or b""
        attachment_filename = operation.attachment_filename
        claimed_uuid = operation.operation_uuid
        attempt_count = int(operation.attempt_count or 0)
        # Release the database transaction before the Gmail HTTP call.
        self.session.commit()
        draft = None
        try:
            self.provider_contacted = True
            draft = create_gmail_draft(
                credentials_info=credentials_info,
                sender_email=sender_email,
                to=to,
                cc=cc,
                subject=subject,
                body_text=body_text,
                attachment_bytes=attachment_bytes,
                attachment_filename=attachment_filename,
                operation_uuid=claimed_uuid,
                check_existing=attempt_count > 1,
                service=gmail_service,
            )
            return self._mark(
                operation, status="succeeded", draft=draft, account_email=account_email
            )
        except GmailDraftAmbiguousError as exc:
            return self._mark(
                operation,
                status="ambiguous",
                error_code="ambiguous_provider_response",
                error_message=str(exc),
            )
        except GmailDraftError as exc:
            if draft is None:
                self.provider_contacted = False
            return self._mark(
                operation,
                status="failed",
                error_code="gmail_draft_failed",
                error_message=str(exc),
            )

    def process_batch(
        self,
        operation_uuids: list[str],
        *,
        credentials_info: dict,
        account_email: str,
    ) -> list[COIDraftOperationResult]:
        ensure_gmail_credentials(credentials_info)
        gmail_service = build_gmail_service(credentials_info)
        results: list[COIDraftOperationResult] = []
        for operation_uuid in operation_uuids:
            result = self.process(
                operation_uuid,
                credentials_info=credentials_info,
                account_email=account_email,
                gmail_service=gmail_service,
            )
            if result.status in {"ambiguous", "failed"}:
                gmail_service = build_gmail_service(credentials_info)
            results.append(self.snapshot(result))
        return results

    def reconcile(
        self,
        operation_uuid: str,
        *,
        credentials_info: dict,
        account_email: str,
        gmail_service=None,
    ) -> COIEmailOperation:
        operation = self.get(operation_uuid)
        if operation is None:
            raise ValueError("COI draft operation was not found.")
        return self.reconcile_operation(
            operation,
            credentials_info=credentials_info,
            account_email=account_email,
            gmail_service=gmail_service,
        )

    def reconcile_operation(
        self,
        operation: COIEmailOperation,
        *,
        credentials_info: dict,
        account_email: str,
        gmail_service=None,
    ) -> COIEmailOperation:
        """Re-check Gmail for an already-loaded (and already authorized) operation."""
        if operation.status == "succeeded":
            return operation
        if operation.status not in RECONCILABLE_STATUSES:
            raise ValueError("Only ambiguous or failed COI draft operations can be reconciled.")
        message_id_header = operation.message_id_header
        # Release the database transaction before the Gmail HTTP call.
        self.session.commit()
        active_service = gmail_service or build_gmail_service(credentials_info)
        try:
            draft = find_gmail_draft_by_message_id(active_service, message_id_header)
        except Exception as exc:
            # Provider error text can quote request details; keep it out of the
            # stored message the owner sees and log only its type.
            logger.warning("Gmail reconciliation failed: %s", type(exc).__name__)
            operation.error_code = "reconciliation_failed"
            operation.error_message = (
                str(exc)
                if isinstance(exc, GmailDraftError)
                else "Gmail could not be checked for this draft. Try Reconcile again."
            )
            operation.updated_at = datetime.utcnow()
            self.session.commit()
            return operation
        if draft:
            return self._mark(
                operation, status="succeeded", draft=draft, account_email=account_email
            )
        operation.status = "ambiguous"
        operation.error_code = "draft_not_found"
        operation.error_message = (
            "No matching Gmail draft was found. Reconcile again before creating a replacement."
        )
        operation.updated_at = datetime.utcnow()
        self.session.commit()
        return operation

    def retry_failed(self, operation_uuid: str) -> COIEmailOperation:
        operation = self.get(operation_uuid)
        if operation is None or operation.status != "failed":
            raise ValueError("Only failed COI draft operations can be retried.")
        if operation.attachment_pdf is None:
            raise ValueError("The retained COI PDF has expired; generate a new draft operation.")
        operation.status = "queued"
        operation.error_code = None
        operation.error_message = None
        operation.updated_at = datetime.utcnow()
        self.session.commit()
        return operation

    def recover_stale_processing(self) -> int:
        cutoff = datetime.utcnow() - timedelta(minutes=STALE_PROCESSING_MINUTES)
        count = (
            self.session.query(COIEmailOperation)
            .filter(
                COIEmailOperation.status == "processing",
                COIEmailOperation.started_at < cutoff,
            )
            .update(
                {
                    COIEmailOperation.status: "ambiguous",
                    COIEmailOperation.error_code: "stale_processing",
                    COIEmailOperation.error_message: "Processing was interrupted; reconcile with Gmail before replacing it.",
                    COIEmailOperation.updated_at: datetime.utcnow(),
                },
                synchronize_session=False,
            )
        )
        self.session.commit()
        return count

    def purge_expired(self) -> tuple[int, int]:
        now = datetime.utcnow()
        attachments = (
            self.session.query(COIEmailOperation)
            .filter(
                COIEmailOperation.attachment_pdf.isnot(None),
                COIEmailOperation.attachment_expires_at < now,
            )
            .update({COIEmailOperation.attachment_pdf: None}, synchronize_session=False)
        )
        operation_cutoff = now - timedelta(days=OPERATION_RETENTION_DAYS)
        operations = (
            self.session.query(COIEmailOperation)
            .filter(COIEmailOperation.created_at < operation_cutoff)
            .delete(synchronize_session=False)
        )
        self.session.commit()
        return attachments, operations
