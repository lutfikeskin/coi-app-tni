"""Web Gmail draft orchestration for generated COI jobs (single + bulk).

Reuses ``CoiCompositionService`` for job/artifact access, ``COIDraftOperationService``
for idempotent Gmail draft persistence, and ``COIDeliveryService`` for audit/telemetry.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from dataclasses import dataclass
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from core.application.coi_composition import (
    COI_GENERATE_BULK_ZIP_JOB_TYPE,
    COI_GENERATE_PDF_JOB_TYPE,
    CoiCompositionService,
)
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import build_coi_email_body, build_coi_email_subject
from core.application.dto.coi import CoiCompositionJobRead
from core.application.errors import ApplicationValidationError, ResourceNotFoundError
from core.coi_draft_operations import (
    RECONCILABLE_STATUSES,
    COIDraftOperationResult,
    COIDraftOperationService,
    RecipientValidationResult,
    validate_recipients,
)
from core.gmail_credentials import (
    GmailAuthorizationRequired,
    GmailCredentialError,
    forget_access_token,
)
from core.gmail_service import GmailDraftError


def resolve_gmail_credentials(
    runtime,
    session,
    user_id: int | None,
    *,
    oauth_config,
    encryption_key: str | None,
) -> tuple[dict | None, str, str]:
    """Return (credentials_info, account_email, error); credentials_info is None on error.

    Shared by the Create COI page and the assistant so both use the signed-in
    user's own Gmail connection and nothing else.
    """
    if oauth_config is None:
        return None, "", "Gmail is not configured for this deployment."
    if user_id is None:
        return None, "", "Sign in with Google to connect Gmail."
    user = runtime.auth_workflow(session).current_user(user_id)
    if user is None or not user.google_subject:
        return None, "", "Sign in with Google to connect Gmail."
    credentials_service = runtime.gmail_credentials(
        session, oauth_config=oauth_config, encryption_key=encryption_key
    )
    try:
        credentials_info = credentials_service.get_credentials(
            user_id, expected_email=str(user.email), expected_subject=str(user.google_subject)
        )
        status = credentials_service.get_status(
            user_id, expected_email=str(user.email), expected_subject=str(user.google_subject)
        )
    except (GmailAuthorizationRequired, GmailCredentialError) as exc:
        return None, "", str(exc)
    return credentials_info, status.authorized_email or str(user.email), ""


@dataclass(frozen=True)
class CoiBulkDraftPrepareOutcome:
    batch_uuid: str
    prepared_count: int
    skipped: tuple[str, ...]


@dataclass(frozen=True)
class CoiSingleDraftState:
    """Everything the job page needs to render the single-COI Gmail draft panel."""

    job_uuid: str
    policy_id: int
    holder_name: str
    insured_name: str
    default_recipient: str
    default_cc: str
    default_subject: str
    default_body: str
    current: COIDraftOperationResult | None
    history: tuple[COIDraftOperationResult, ...]


@dataclass(frozen=True)
class CoiBulkDraftState:
    """Everything the job page needs to render the bulk Gmail draft batch panel."""

    job_uuid: str
    policy_id: int
    insured_name: str
    holder_names: tuple[str, ...]
    batch_uuid: str
    rows: tuple[COIDraftOperationResult, ...]
    skipped_holders: tuple[str, ...]
    prepared: bool


class CoiGmailDraftService:
    """Actor-scoped Gmail draft orchestration for a single generated COI job."""

    def __init__(
        self,
        *,
        composition: CoiCompositionService,
        draft_operations: COIDraftOperationService,
        delivery: COIDeliveryService,
        actor_user_id: int | None,
    ) -> None:
        self.composition = composition
        self.draft_operations = draft_operations
        self.delivery = delivery
        self.actor_user_id = actor_user_id

    # -- single-PDF jobs -----------------------------------------------------

    def _single_job(self, job_uuid: str) -> CoiCompositionJobRead:
        detail = self.composition.job_detail(job_uuid)
        if detail is None:
            raise ResourceNotFoundError("COI generation job was not found.")
        if detail.job_type != COI_GENERATE_PDF_JOB_TYPE:
            raise ApplicationValidationError(
                "Gmail drafts are only available for single-certificate jobs from this page."
            )
        if detail.status != "succeeded" or not detail.artifact_ready:
            raise ApplicationValidationError(
                "The certificate must finish generating before a Gmail draft can be created."
            )
        if detail.policy_id is None:
            raise ApplicationValidationError("This certificate is not linked to a policy.")
        return detail

    def resolve_single_pdf(self, job_uuid: str) -> tuple[CoiCompositionJobRead, bytes, str]:
        detail = self._single_job(job_uuid)
        content, filename, _content_type, _artifact_uuid = (
            self.composition.load_ready_artifact_bytes(
                job_uuid,
                require_pdf=True,
            )
        )
        return detail, content, filename

    @staticmethod
    def _cc_for(to: RecipientValidationResult, cc_text: str) -> str:
        """Customer CC, only when available, valid, and not already a To address."""
        cc = validate_recipients(cc_text)
        if cc.is_blank or cc.invalid_tokens:
            return ""
        to_keys = {address.casefold() for address in to.addresses}
        return ",".join(address for address in cc.addresses if address.casefold() not in to_keys)

    def _matching_single_operation(
        self,
        *,
        policy_id: int,
        holder_name: str,
        attachment_sha256: str,
        ignored_uuid: str | None = None,
        recipients: tuple[str, ...] | None = None,
        cc: tuple[str, ...] | None = None,
    ):
        recipient_keys = (
            {email.casefold() for email in recipients} if recipients is not None else None
        )
        cc_keys = {email.casefold() for email in cc} if cc is not None else None
        for op in self.draft_operations.find_single_operations(
            policy_id=policy_id,
            actor_user_id=self.actor_user_id,
            holder_name=holder_name,
            attachment_sha256=attachment_sha256,
            limit=50,
        ):
            if ignored_uuid and op.operation_uuid == ignored_uuid:
                continue
            if op.status != "ambiguous" and recipient_keys is not None:
                if {email.casefold() for email in op.recipients_json or []} != recipient_keys:
                    continue
                if (
                    cc_keys is not None
                    and {email.casefold() for email in op.cc_recipients_json or []} != cc_keys
                ):
                    continue
            return op
        return None

    def current_single_operation(self, job_uuid: str) -> COIDraftOperationResult | None:
        """Return the operator's existing draft for this job's exact content, if any."""
        detail = self._single_job(job_uuid)
        attachment_sha256 = self.composition.ready_artifact_sha256(job_uuid, require_pdf=True)
        existing = self._matching_single_operation(
            policy_id=detail.policy_id,
            holder_name=detail.holder_name,
            attachment_sha256=attachment_sha256,
        )
        return self.draft_operations.snapshot(existing) if existing else None

    def create_or_resume_single(
        self,
        job_uuid: str,
        *,
        sender_email: str,
        recipient_text: str | None = None,
        credentials_info: dict,
        account_email: str,
        allow_blank_recipient: bool = False,
        ignored_uuid: str | None = None,
    ) -> COIDraftOperationResult:
        """Create a new single-COI Gmail draft, or safely resume/retry a matching one.

        Replaying the same attachment and recipients reuses the draft operation.
        An ambiguous result must be reconciled before another draft is created.
        """
        self.draft_operations.provider_contacted = False
        detail, pdf_bytes, filename = self.resolve_single_pdf(job_uuid)
        defaults = self.composition.gmail_recipient_defaults(job_uuid)
        if recipient_text is None:
            recipient_text = defaults.to_by_holder.get(detail.holder_name, "")
        recipients = validate_recipients(recipient_text)
        if recipients.invalid_tokens:
            raise ApplicationValidationError(
                "Correct the recipient email addresses before creating a Gmail draft."
            )
        if recipients.is_blank and not allow_blank_recipient:
            raise ApplicationValidationError(
                "Enter a recipient email or allow a draft without recipients."
            )
        cc_text = self._cc_for(recipients, defaults.cc)
        attachment_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
        existing = self._matching_single_operation(
            policy_id=detail.policy_id,
            holder_name=detail.holder_name,
            attachment_sha256=attachment_sha256,
            ignored_uuid=ignored_uuid,
            recipients=recipients.addresses,
            cc=tuple(address for address in cc_text.split(",") if address),
        )

        if existing is None:
            operation = self.draft_operations.enqueue(
                sender_email=sender_email,
                recipient_text=recipient_text,
                cc_text=cc_text,
                subject=build_coi_email_subject(detail.insured_name),
                body_text=build_coi_email_body(detail.insured_name),
                attachment_bytes=pdf_bytes,
                attachment_filename=filename,
                holder_name=detail.holder_name,
                policy_id=detail.policy_id,
                actor_user_id=self.actor_user_id,
                allow_blank_recipient=allow_blank_recipient,
            )
            return self._process_and_record(
                operation,
                credentials_info=credentials_info,
                account_email=account_email,
                policy_id=detail.policy_id,
                job_uuid=job_uuid,
                holder_name=detail.holder_name,
            )

        if existing.status == "succeeded":
            return self.draft_operations.snapshot(existing)
        if existing.status == "failed":
            retried = self.draft_operations.retry_failed(existing.operation_uuid)
            return self._process_and_record(
                retried,
                credentials_info=credentials_info,
                account_email=account_email,
                policy_id=detail.policy_id,
                job_uuid=job_uuid,
                holder_name=detail.holder_name,
            )
        if existing.status in {"queued", "processing"}:
            return self._process_and_record(
                existing,
                credentials_info=credentials_info,
                account_email=account_email,
                policy_id=detail.policy_id,
                job_uuid=job_uuid,
                holder_name=detail.holder_name,
            )
        # Ambiguous: never auto-replace; the caller must reconcile explicitly.
        return self.draft_operations.snapshot(existing)

    def reconcile_single(
        self,
        job_uuid: str,
        operation_uuid: str,
        *,
        credentials_info: dict,
        account_email: str,
    ) -> COIDraftOperationResult:
        detail = self._single_job(job_uuid)
        # Scope the lookup to this actor and policy so one operator cannot
        # reconcile (or learn the state of) another operator's draft.
        operation = self.draft_operations.get_for_actor(
            operation_uuid,
            actor_user_id=self.actor_user_id,
            policy_id=detail.policy_id,
        )
        if operation is None:
            raise ResourceNotFoundError("Gmail draft operation was not found.")
        if operation.status != "succeeded" and operation.status not in RECONCILABLE_STATUSES:
            raise ApplicationValidationError(
                "Only ambiguous or failed Gmail draft operations can be reconciled."
            )
        was_succeeded = operation.status == "succeeded"
        reconciled = self.draft_operations.reconcile_operation(
            operation,
            credentials_info=credentials_info,
            account_email=account_email,
        )
        # A draft confirmed by reconciliation was delivered like any other:
        # record it once, on the transition, so repeat reconciles add nothing.
        if not was_succeeded and reconciled.status == "succeeded" and detail.holder_name:
            self.composition.record_generated_interests_for_job(
                job_uuid,
                holder_names=(detail.holder_name,),
                # The stored hash survives the attachment bytes' shorter retention.
                delivered_sha256={detail.holder_name: reconciled.attachment_sha256},
                correlation_id=COIDeliveryService.new_correlation_id("gmail"),
                delivery_channel="gmail_draft",
            )
        return self.draft_operations.snapshot(reconciled)

    def _process_and_record(
        self,
        operation,
        *,
        credentials_info: dict,
        account_email: str,
        policy_id: int,
        job_uuid: str,
        holder_name: str,
    ) -> COIDraftOperationResult:
        run_id = COIDeliveryService.new_correlation_id("gmail")
        started_at = datetime.utcnow()
        result = self.draft_operations.process(
            operation.operation_uuid,
            credentials_info=credentials_info,
            account_email=account_email,
        )
        duration_ms = int((datetime.utcnow() - started_at).total_seconds() * 1000)
        event_status = "success" if result.status == "succeeded" else result.status
        if event_status == "failed":
            event_status = "failure"
        if result.status in {"failed", "ambiguous"}:
            forget_access_token(self.actor_user_id)
        if result.status == "succeeded" and holder_name:
            self.composition.record_generated_interests_for_job(
                job_uuid,
                holder_names=(holder_name,),
                delivered_sha256={holder_name: operation.attachment_sha256},
                correlation_id=run_id,
                delivery_channel="gmail_draft",
            )
        self.delivery.record_gmail_draft_event(
            "gmail_coi_draft_created",
            category="gmail",
            status=event_status,
            correlation_id=run_id,
            object_type="policy",
            object_id=policy_id,
            duration_ms=duration_ms,
            message=result.error_message,
            metadata={
                "operation_id": result.operation_uuid,
                "attempt_count": result.attempt_count,
                "attachment_bytes": result.attachment_bytes,
                "source": "web",
            },
        )
        return self.draft_operations.snapshot(result)

    def list_single_history(
        self, job_uuid: str, *, limit: int = 10
    ) -> list[COIDraftOperationResult]:
        detail = self._single_job(job_uuid)
        return self.draft_operations.list_operation_results(
            policy_id=detail.policy_id,
            actor_user_id=self.actor_user_id,
            limit=limit,
        )

    def single_draft_state(self, job_uuid: str) -> CoiSingleDraftState:
        """Detached read model driving the job page's single-COI Gmail panel."""
        detail = self._single_job(job_uuid)
        attachment_sha256 = self.composition.ready_artifact_sha256(job_uuid, require_pdf=True)
        existing = self._matching_single_operation(
            policy_id=detail.policy_id,
            holder_name=detail.holder_name,
            attachment_sha256=attachment_sha256,
        )
        defaults = self.composition.gmail_recipient_defaults(job_uuid)
        recipient_text = defaults.to_by_holder.get(detail.holder_name, "")
        recipients = validate_recipients(recipient_text)
        history = self.draft_operations.list_operation_results(
            policy_id=detail.policy_id,
            actor_user_id=self.actor_user_id,
            limit=10,
        )
        return CoiSingleDraftState(
            job_uuid=job_uuid,
            policy_id=detail.policy_id,
            holder_name=detail.holder_name,
            insured_name=detail.insured_name,
            default_recipient=recipient_text
            if recipients.invalid_tokens
            else recipients.normalized,
            default_cc=self._cc_for(recipients, defaults.cc),
            default_subject=build_coi_email_subject(detail.insured_name),
            default_body=build_coi_email_body(detail.insured_name),
            current=self.draft_operations.snapshot(existing) if existing else None,
            history=tuple(history),
        )

    # -- bulk ZIP jobs --------------------------------------------------------

    def _bulk_job(self, job_uuid: str) -> CoiCompositionJobRead:
        detail = self.composition.job_detail(job_uuid)
        if detail is None:
            raise ResourceNotFoundError("COI generation job was not found.")
        if detail.job_type != COI_GENERATE_BULK_ZIP_JOB_TYPE:
            raise ApplicationValidationError("This job is not a bulk certificate package.")
        if detail.status != "succeeded" or not detail.artifact_ready:
            raise ApplicationValidationError(
                "The certificate package must finish generating before Gmail drafts can be created."
            )
        if detail.policy_id is None:
            raise ApplicationValidationError("This certificate package is not linked to a policy.")
        return detail

    def _bulk_entries(
        self, job_uuid: str, detail: CoiCompositionJobRead
    ) -> list[tuple[str, bytes, str]]:
        content, _filename, _content_type, _artifact_uuid = (
            self.composition.load_ready_artifact_bytes(
                job_uuid,
                require_pdf=False,
            )
        )
        holder_names = list(detail.holder_names)
        entries: list[tuple[str, bytes, str]] = []
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for index, member in enumerate(archive.namelist()):
                holder_name = holder_names[index] if index < len(holder_names) else member
                entries.append((holder_name, archive.read(member), member))
        return entries

    def prepare_bulk(self, job_uuid: str, *, sender_email: str) -> CoiBulkDraftPrepareOutcome:
        """Prepare one unconfirmed Gmail draft per holder with a valid saved recipient."""
        detail = self._bulk_job(job_uuid)
        entries = self._bulk_entries(job_uuid, detail)
        recipient_defaults = self.composition.gmail_recipient_defaults(job_uuid)
        # Reopening this generated package resumes its batch rather than making
        # another set of drafts. Discard removes only unconfirmed operations.
        batch_uuid = str(uuid5(NAMESPACE_URL, f"coi-gmail:{job_uuid}:{self.actor_user_id}"))
        existing = {
            row.holder_name
            for row in self.draft_operations.list_operation_results(
                policy_id=detail.policy_id,
                actor_user_id=self.actor_user_id,
                batch_uuid=batch_uuid,
                limit=100,
            )
        }
        prepared_count = 0
        skipped: list[str] = []
        for holder_name, pdf_bytes, filename in entries:
            email = recipient_defaults.to_by_holder.get(holder_name, "")
            recipients = validate_recipients(email)
            if recipients.invalid_tokens or recipients.is_blank:
                skipped.append(holder_name)
                continue
            if holder_name in existing:
                prepared_count += 1
                continue
            self.draft_operations.prepare(
                sender_email=sender_email,
                recipient_text=email,
                cc_text=self._cc_for(recipients, recipient_defaults.cc),
                subject=build_coi_email_subject(detail.insured_name),
                body_text=build_coi_email_body(detail.insured_name),
                attachment_bytes=pdf_bytes,
                attachment_filename=filename,
                holder_name=holder_name,
                policy_id=detail.policy_id,
                actor_user_id=self.actor_user_id,
                batch_uuid=batch_uuid,
            )
            prepared_count += 1
        return CoiBulkDraftPrepareOutcome(
            batch_uuid=batch_uuid,
            prepared_count=prepared_count,
            skipped=tuple(skipped),
        )

    def confirm_bulk(
        self,
        job_uuid: str,
        batch_uuid: str,
        *,
        credentials_info: dict,
        account_email: str,
    ) -> list[COIDraftOperationResult]:
        """Queue and process a prepared batch; safe to call again to resume."""
        detail = self._bulk_job(job_uuid)
        self.draft_operations.recover_stale_processing()
        self.draft_operations.queue_prepared_batch(
            batch_uuid=batch_uuid,
            policy_id=detail.policy_id,
            actor_user_id=self.actor_user_id,
        )
        operations = self.draft_operations.list_operations(
            policy_id=detail.policy_id,
            actor_user_id=self.actor_user_id,
            batch_uuid=batch_uuid,
            limit=100,
        )
        for operation in operations:
            if operation.status == "failed":
                try:
                    self.draft_operations.retry_failed(operation.operation_uuid)
                except ValueError as exc:
                    raise ApplicationValidationError(str(exc)) from exc
        queued_uuids = [op.operation_uuid for op in operations if op.status == "queued"]
        started_at = datetime.utcnow()
        if queued_uuids:
            try:
                self.draft_operations.process_batch(
                    list(reversed(queued_uuids)),
                    credentials_info=credentials_info,
                    account_email=account_email,
                )
            except GmailDraftError:
                raise ApplicationValidationError(
                    "Gmail could not be reached. Reconnect Gmail if needed, then resume this batch."
                ) from None
        duration_ms = int((datetime.utcnow() - started_at).total_seconds() * 1000)
        results = self.draft_operations.list_operation_results(
            policy_id=detail.policy_id,
            actor_user_id=self.actor_user_id,
            batch_uuid=batch_uuid,
            limit=100,
        )
        if any(result.status in {"failed", "ambiguous"} for result in results):
            forget_access_token(self.actor_user_id)
        self._record_bulk_outcome(
            policy_id=detail.policy_id,
            batch_uuid=batch_uuid,
            results=results,
            duration_ms=duration_ms,
        )
        succeeded_holders = tuple(
            str(row.holder_name).strip()
            for row in results
            if row.operation_uuid in queued_uuids
            and row.status == "succeeded"
            and str(getattr(row, "holder_name", "") or "").strip()
        )
        if succeeded_holders:
            # Each draft stores its attachment hash; no artifact fetch is needed.
            attachments = {
                str(operation.holder_name).strip(): operation.attachment_sha256
                for operation in operations
                if operation.operation_uuid in queued_uuids
                and str(operation.holder_name or "").strip() in succeeded_holders
            }
            self.composition.record_generated_interests_for_job(
                job_uuid,
                holder_names=succeeded_holders,
                delivered_sha256=attachments,
                delivery_channel="bulk_gmail_draft",
            )
        return results

    def list_bulk_batch(
        self,
        job_uuid: str,
        batch_uuid: str,
    ) -> tuple[CoiCompositionJobRead, list[COIDraftOperationResult]]:
        detail = self._bulk_job(job_uuid)
        results = self.draft_operations.list_operation_results(
            policy_id=detail.policy_id,
            actor_user_id=self.actor_user_id,
            batch_uuid=batch_uuid,
            limit=100,
        )
        return detail, results

    def bulk_draft_state(self, job_uuid: str, batch_uuid: str = "") -> CoiBulkDraftState:
        """Detached read model driving the job page's bulk Gmail batch panel."""
        detail = self._bulk_job(job_uuid)
        rows: tuple[COIDraftOperationResult, ...] = ()
        if batch_uuid:
            rows = tuple(
                self.draft_operations.list_operation_results(
                    policy_id=detail.policy_id,
                    actor_user_id=self.actor_user_id,
                    batch_uuid=batch_uuid,
                    limit=100,
                )
            )
        prepared_holders = {row.holder_name for row in rows}
        skipped = tuple(name for name in detail.holder_names if name not in prepared_holders)
        return CoiBulkDraftState(
            job_uuid=job_uuid,
            policy_id=detail.policy_id,
            insured_name=detail.insured_name,
            holder_names=detail.holder_names,
            batch_uuid=batch_uuid,
            rows=rows,
            skipped_holders=skipped if batch_uuid else (),
            prepared=bool(batch_uuid),
        )

    def discard_bulk(self, job_uuid: str, batch_uuid: str) -> int:
        detail = self._bulk_job(job_uuid)
        return self.draft_operations.discard_prepared_batch(
            batch_uuid=batch_uuid,
            policy_id=detail.policy_id,
            actor_user_id=self.actor_user_id,
        )

    def _record_bulk_outcome(
        self,
        *,
        policy_id: int,
        batch_uuid: str,
        results: list[COIDraftOperationResult],
        duration_ms: int,
    ) -> None:
        counts = {
            status: sum(result.status == status for result in results)
            for status in ("prepared", "queued", "processing", "succeeded", "failed", "ambiguous")
        }
        completed = counts["succeeded"]
        problems = counts["failed"] + counts["ambiguous"]
        status = (
            "success"
            if completed and not problems
            else ("partial_success" if completed else "failure")
        )
        run_id = COIDeliveryService.new_correlation_id("gmail")
        self.delivery.record_bulk_draft_outcome(
            policy_id=policy_id,
            batch_uuid=batch_uuid,
            results=results,
            duration_ms=duration_ms,
            correlation_id=run_id,
            status=status,
            metadata={
                "batch_id": batch_uuid,
                "prepared_count": counts["prepared"],
                "queued_count": counts["queued"] + counts["processing"],
                "succeeded_count": counts["succeeded"],
                "failed_count": counts["failed"],
                "ambiguous_count": counts["ambiguous"],
                "source": "web",
            },
        )
