"""Inbox triage (shadow mode): spot COI requests in the shared mailbox.

See docs/INBOX_TRIAGE.md. Reads the mailbox, classifies and extracts each
email, matches the policy, and records the result for review. It writes
nothing to Bitrix and sends nothing.
"""

from core.application.inbox_triage.contracts import InboxProviderError, PollResult
from core.application.inbox_triage.mailbox import (
    MailboxAuthorizationError,
    MailboxConnectionService,
    MailboxCredentialStore,
    MailboxStatus,
)
from core.application.inbox_triage.review import InboxTriageReviewService, TriageMetrics
from core.application.inbox_triage.service import InboxTriageService, decide
from core.application.inbox_triage.settings import InboxTriageSettings

__all__ = [
    "InboxProviderError",
    "InboxTriageReviewService",
    "InboxTriageService",
    "InboxTriageSettings",
    "MailboxAuthorizationError",
    "MailboxConnectionService",
    "MailboxCredentialStore",
    "MailboxStatus",
    "PollResult",
    "TriageMetrics",
    "decide",
]
