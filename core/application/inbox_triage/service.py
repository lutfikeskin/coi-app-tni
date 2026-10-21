"""Shadow-mode inbox triage: read the shared mailbox, classify, extract, match.

Nothing here writes to Bitrix, sends email or changes a policy. Each checked
email becomes one ``InboxTriageMessage`` row for the review page.

Transactions follow the app's rule: no database transaction is open while
Gmail, Jev or Gemini is called. A row is claimed (inserted as ``pending``)
before the provider calls, so the unique key stops two workers from checking
the same email, and finished in a second short transaction.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from core.application.usage_service import UsageService
from core.inbox_triage_models import InboxTriageMessage

from .contracts import (
    CoiGate,
    DetailExtractor,
    ExtractionResult,
    GateResult,
    InboxMessage,
    InboxProviderError,
    MailboxReader,
    PollResult,
)
from .mailbox import MailboxAuthorizationError
from .matching import match_policy, precheck
from .settings import InboxTriageSettings

logger = logging.getLogger(__name__)

SUBJECT_MAX = 300
SENDER_MAX = 320


def decide(probability: float, settings: InboxTriageSettings) -> str:
    if probability >= settings.accept_threshold:
        return "coi"
    if probability >= settings.review_threshold:
        return "review"
    return "not_coi"


class InboxTriageService:
    def __init__(
        self,
        *,
        unit_of_work: Callable[[], Any],
        settings: InboxTriageSettings,
        credential_store: Callable[[Any], Any] | None,
        reader_factory: Callable[[dict[str, Any]], MailboxReader],
        gate: CoiGate | None,
        extractor: DetailExtractor | None,
        tenant_id: int = 1,
    ) -> None:
        self.unit_of_work = unit_of_work
        self.settings = settings
        self.credential_store = credential_store
        self.reader_factory = reader_factory
        self.gate = gate
        self.extractor = extractor
        self.tenant_id = tenant_id

    @property
    def mailbox(self) -> str:
        return self.settings.mailbox

    def poll_once(self) -> PollResult:
        if not self.settings.enabled:
            return PollResult("disabled")
        if self.credential_store is None or self.extractor is None:
            # Gemini extracts details in every configuration; Jev is optional.
            return PollResult("not_configured")
        try:
            with self.unit_of_work() as uow:
                credentials = self.credential_store(uow.session).access_credentials(self.mailbox)
            reader = self.reader_factory(credentials)
            listed = reader.list_message_ids(
                lookback_days=self.settings.lookback_days, limit=self.settings.max_per_run
            )
        except (InboxProviderError, MailboxAuthorizationError) as exc:
            status = "not_connected" if exc.code == "mailbox_not_connected" else "failed"
            result = PollResult(status, error_code=exc.code)
            self._record_poll(result)
            return result

        result = PollResult("done", listed=len(listed))
        for message_id in reversed(self._ids_to_check(listed)):  # oldest first
            outcome = self._check_one(reader, message_id)
            if outcome in {"coi", "review"}:
                setattr(result, outcome, getattr(result, outcome) + 1)
            if outcome == "failed":
                result.failed += 1
            elif outcome == "skipped":
                result.skipped += 1
            else:
                result.checked += 1
        self._record_poll(result)
        return result

    def _ids_to_check(self, listed: list[str]) -> list[str]:
        """New ids, plus earlier failures that still have attempts left."""

        if not listed:
            return []
        with self.unit_of_work() as uow:
            rows = (
                uow.session.query(
                    InboxTriageMessage.gmail_message_id,
                    InboxTriageMessage.status,
                    InboxTriageMessage.attempts,
                    InboxTriageMessage.updated_at,
                )
                .filter(
                    InboxTriageMessage.tenant_id == self.tenant_id,
                    InboxTriageMessage.mailbox_email == self.mailbox,
                    InboxTriageMessage.gmail_message_id.in_(listed),
                )
                .all()
            )
        known = {row[0]: row for row in rows}
        stale = datetime.utcnow() - timedelta(minutes=15)
        todo = []
        for message_id in listed:
            row = known.get(message_id)
            if row is None:
                todo.append(message_id)
                continue
            _, status, attempts, updated_at = row
            retryable = status == "failed" or (status == "pending" and updated_at < stale)
            if retryable and attempts < self.settings.max_attempts:
                todo.append(message_id)
        return todo

    def _check_one(self, reader: MailboxReader, message_id: str) -> str:
        try:
            message = reader.get_message(message_id)
        except InboxProviderError as exc:
            logger.warning("inbox_triage message fetch failed: %s", exc.code)
            return "failed"
        row_id = self._claim(message)
        if row_id is None:
            return "skipped"
        try:
            gate, extraction, classifier = self._classify(message)
        except InboxProviderError as exc:
            self._fail(row_id, exc.code)
            return "failed"
        except Exception as exc:
            logger.warning("inbox_triage classification failed: %s", type(exc).__name__)
            self._fail(row_id, "unexpected_error")
            return "failed"
        decision = decide(gate.coi_probability, self.settings)
        try:
            self._finish(row_id, gate, extraction, classifier, decision)
        except Exception as exc:
            # One bad match or precheck must not stop the rest of the run.
            logger.warning("inbox_triage finish failed: %s", type(exc).__name__)
            self._fail(row_id, "finish_failed")
            return "failed"
        return decision

    def _classify(self, message: InboxMessage) -> tuple[GateResult, ExtractionResult | None, str]:
        """Jev gates when configured; Gemini extracts what passes (or classifies too)."""

        if self.extractor is None:
            raise InboxProviderError("extractor_not_configured")
        if self.gate is not None:
            gate = self.gate.assess(message)
            if decide(gate.coi_probability, self.settings) == "not_coi":
                return gate, None, "jev"
            return gate, self.extractor.extract(message), "jev"
        extraction = self.extractor.extract(message)
        gate = GateResult(
            coi_probability=1.0 if extraction.is_coi_request else 0.0,
            endorsement_probability=(
                None
                if extraction.is_endorsement_request is None
                else float(extraction.is_endorsement_request)
            ),
        )
        return gate, extraction, "gemini"

    def _claim(self, message: InboxMessage) -> int | None:
        now = datetime.utcnow()
        with self.unit_of_work() as uow:
            row = (
                uow.session.query(InboxTriageMessage)
                .filter(
                    InboxTriageMessage.tenant_id == self.tenant_id,
                    InboxTriageMessage.mailbox_email == self.mailbox,
                    InboxTriageMessage.gmail_message_id == message.message_id,
                )
                .one_or_none()
            )
            if row is not None:
                if row.status == "done" or row.attempts >= self.settings.max_attempts:
                    return None
                row.status = "pending"
                row.attempts += 1
                row.error_code = None
                row.updated_at = now
                uow.commit()
                return int(row.id)
            row = InboxTriageMessage(
                tenant_id=self.tenant_id,
                mailbox_email=self.mailbox,
                gmail_message_id=message.message_id,
                gmail_thread_id=message.thread_id,
                received_at=message.received_at,
                sender_email=message.sender[:SENDER_MAX],
                subject=message.subject[:SUBJECT_MAX],
                status="pending",
                attempts=1,
                candidate_count=0,
                created_at=now,
                updated_at=now,
            )
            uow.session.add(row)
            try:
                uow.commit()
            except IntegrityError:
                # Another worker claimed it between our read and insert.
                uow.rollback()
                return None
            return int(row.id)

    def _fail(self, row_id: int, code: str) -> None:
        with self.unit_of_work() as uow:
            row = uow.session.get(InboxTriageMessage, row_id)
            if row is None:
                return
            row.status = "failed"
            row.error_code = code[:64]
            row.updated_at = datetime.utcnow()
            uow.commit()

    def _finish(
        self,
        row_id: int,
        gate: GateResult,
        extraction: ExtractionResult | None,
        classifier: str,
        decision: str,
    ) -> None:
        with self.unit_of_work() as uow:
            session = uow.session
            row = session.get(InboxTriageMessage, row_id)
            if row is None:
                return
            row.classifier = classifier
            row.coi_probability = gate.coi_probability
            row.endorsement_probability = gate.endorsement_probability
            row.automated_probability = gate.automated_probability
            row.urgency_level = gate.urgency_level
            row.gate_input_tokens = gate.input_tokens if classifier == "jev" else None
            row.decision = decision
            if extraction is not None:
                row.extract_input_tokens = extraction.input_tokens
                row.extract_output_tokens = extraction.output_tokens
            if extraction is not None and decision != "not_coi":
                details = extraction.details
                row.details = details.to_dict()
                outcome = match_policy(session, details)
                row.match_status = outcome.status
                row.candidate_count = outcome.candidate_count
                row.matched_policy_id = outcome.policy.id if outcome.policy is not None else None
                row.precheck = (
                    precheck(session, outcome.policy, details)
                    if outcome.policy is not None
                    else None
                )
            row.status = "done"
            row.error_code = None
            row.updated_at = datetime.utcnow()
            uow.commit()
        if extraction is not None and extraction.model:
            self._log_usage(extraction)

    def _log_usage(self, extraction: ExtractionResult) -> None:
        """Gemini spend shows with the app's other usage. Best effort."""

        try:
            with self.unit_of_work() as uow:
                UsageService(uow.session).log_usage(
                    extraction.model,
                    extraction.input_tokens,
                    extraction.output_tokens,
                    request_type="inbox_triage",
                )
        except Exception:
            logger.exception("inbox_triage usage logging failed")

    def _record_poll(self, result: PollResult) -> None:
        if self.credential_store is None:
            return
        try:
            with self.unit_of_work() as uow:
                self.credential_store(uow.session).record_poll(self.mailbox, result.status)
        except Exception:
            logger.exception("inbox_triage could not record the poll time")

    def purge_expired(self) -> int:
        """Delete rows older than the retention window (by received time)."""

        cutoff = datetime.utcnow() - timedelta(days=self.settings.retention_days)
        with self.unit_of_work() as uow:
            deleted = (
                uow.session.query(InboxTriageMessage)
                .filter(
                    InboxTriageMessage.tenant_id == self.tenant_id,
                    InboxTriageMessage.received_at < cutoff,
                )
                .delete(synchronize_session=False)
            )
            uow.commit()
        return int(deleted or 0)
