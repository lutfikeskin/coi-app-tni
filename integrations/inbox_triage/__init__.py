"""Provider adapters for inbox triage: Gmail (read-only), Jev and Gemini."""

from integrations.inbox_triage.gemini_extractor import GeminiDetailExtractor
from integrations.inbox_triage.gmail_reader import GmailMailboxReader
from integrations.inbox_triage.jev import JevGate

__all__ = ["GeminiDetailExtractor", "GmailMailboxReader", "JevGate"]
