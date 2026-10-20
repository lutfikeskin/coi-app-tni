"""Provider-neutral contracts for inbox triage.

Adapters in ``integrations/inbox_triage`` implement these protocols, so the
service never sees Gmail, Jev or Gemini SDK types.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Protocol

# Interest types a COI request can ask for, in the app's own words.
INTEREST_TYPES = ("certificate_holder", "additional_insured", "lienholder", "unknown")


class InboxProviderError(RuntimeError):
    """A provider call failed. ``code`` is safe to store and show; the message is not."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class InboxMessage:
    """One inbound email, reduced to what triage needs. Customer data: never log it."""

    message_id: str
    thread_id: str
    received_at: datetime  # naive UTC
    sender: str  # address only, lower-case
    subject: str
    body: str  # plain text, already truncated by the reader


@dataclass(frozen=True)
class GateResult:
    coi_probability: float
    endorsement_probability: float | None = None
    automated_probability: float | None = None
    urgency_level: int | None = None  # 0 none, 1 soon, 2 urgent
    input_tokens: int = 0


@dataclass(frozen=True)
class RequestDetails:
    """What the email asks for. Empty string means the email does not say."""

    insured_name: str = ""
    insured_company: str = ""
    policy_number: str = ""
    usdot: str = ""
    holder_name: str = ""
    holder_address: str = ""
    holder_email: str = ""
    interest_type: str = "unknown"
    deadline: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)

    @property
    def has_identifiers(self) -> bool:
        return bool(self.policy_number or self.insured_name or self.insured_company)


@dataclass(frozen=True)
class ExtractionResult:
    details: RequestDetails
    is_coi_request: bool | None = None
    is_endorsement_request: bool | None = None
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class MailboxReader(Protocol):
    def list_message_ids(self, *, lookback_days: int, limit: int) -> list[str]:
        """Inbox message ids, newest first, sent by someone other than the mailbox."""
        ...

    def get_message(self, message_id: str) -> InboxMessage: ...


class CoiGate(Protocol):
    """Decides how likely an email is a COI request."""

    def assess(self, message: InboxMessage) -> GateResult: ...


class DetailExtractor(Protocol):
    """Pulls the request details out of an email."""

    def extract(self, message: InboxMessage) -> ExtractionResult: ...


@dataclass
class PollResult:
    status: str  # done | disabled | not_configured | not_connected | failed
    listed: int = 0
    checked: int = 0
    coi: int = 0
    review: int = 0
    failed: int = 0
    skipped: int = 0
    error_code: str = ""

    def as_log_payload(self) -> dict[str, object]:
        """Counts only: subjects, senders and details are never logged."""

        return {
            "status": self.status,
            "listed": self.listed,
            "checked": self.checked,
            "coi": self.coi,
            "review": self.review,
            "failed": self.failed,
            "skipped": self.skipped,
            "error_code": self.error_code,
        }
