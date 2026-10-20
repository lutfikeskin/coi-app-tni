"""Read-only Gmail adapter for the shared mailbox.

Lists inbox messages from people other than the mailbox itself and reduces
each one to sender, subject, received time and a plain-text body. It never
labels, moves, sends or deletes.
"""

from __future__ import annotations

import base64
import html
import re
from datetime import UTC, datetime
from email.utils import parseaddr
from typing import Any

from core.application.inbox_triage.contracts import InboxMessage, InboxProviderError

BODY_MAX_CHARS = 6000
LIST_PAGE_SIZE = 100

_TAG = re.compile(r"<[^>]+>")
_STYLE_OR_SCRIPT = re.compile(r"<(style|script)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_BREAK = re.compile(r"<\s*(br|/p|/div|/tr|/li)\b[^>]*>", re.IGNORECASE)
_SPACES = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n\s*\n\s*\n+")


def inbox_query(lookback_days: int) -> str:
    # Mail the mailbox sent itself (replies, forwards) is not a request.
    return f"in:inbox -from:me newer_than:{int(lookback_days)}d"


class GmailMailboxReader:
    def __init__(self, service: Any) -> None:
        self.service = service

    def list_message_ids(self, *, lookback_days: int, limit: int) -> list[str]:
        ids: list[str] = []
        page_token = None
        try:
            while len(ids) < limit:
                response = (
                    self.service.users()
                    .messages()
                    .list(
                        userId="me",
                        q=inbox_query(lookback_days),
                        maxResults=min(LIST_PAGE_SIZE, limit - len(ids)),
                        pageToken=page_token,
                    )
                    .execute()
                )
                ids.extend(
                    str(item["id"]) for item in response.get("messages") or [] if item.get("id")
                )
                page_token = response.get("nextPageToken")
                if not page_token:
                    break
        except InboxProviderError:
            raise
        except Exception as exc:
            raise InboxProviderError("gmail_list_failed") from exc
        return ids[:limit]

    def get_message(self, message_id: str) -> InboxMessage:
        try:
            payload = (
                self.service.users()
                .messages()
                .get(userId="me", id=message_id, format="full")
                .execute()
            )
        except Exception as exc:
            raise InboxProviderError("gmail_get_failed") from exc
        return parse_message(payload)


def parse_message(payload: dict[str, Any]) -> InboxMessage:
    part = payload.get("payload") or {}
    headers = {
        str(item.get("name") or "").lower(): str(item.get("value") or "")
        for item in part.get("headers") or []
    }
    sender = parseaddr(headers.get("from", ""))[1].strip().lower()
    try:
        received = datetime.fromtimestamp(
            int(payload.get("internalDate") or 0) / 1000, tz=UTC
        ).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError):
        received = datetime.utcnow()
    return InboxMessage(
        message_id=str(payload.get("id") or ""),
        thread_id=str(payload.get("threadId") or payload.get("id") or ""),
        received_at=received,
        sender=sender,
        subject=" ".join(headers.get("subject", "").split()),
        body=extract_body(part)[:BODY_MAX_CHARS],
    )


def extract_body(part: dict[str, Any]) -> str:
    """Prefer text/plain; fall back to text/html turned into text. Attachments are skipped."""

    plain = _find(part, "text/plain")
    if plain:
        return _tidy(plain)
    rich = _find(part, "text/html")
    return _tidy(html_to_text(rich)) if rich else ""


def _find(part: dict[str, Any], mime_type: str) -> str:
    if (part.get("filename") or "").strip():
        return ""
    if part.get("mimeType") == mime_type:
        return _decode((part.get("body") or {}).get("data"))
    for child in part.get("parts") or []:
        found = _find(child, mime_type)
        if found:
            return found
    return ""


def _decode(data: str | None) -> str:
    if not data:
        return ""
    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (ValueError, TypeError):
        return ""
    return raw.decode("utf-8", errors="replace")


def html_to_text(markup: str) -> str:
    text = _STYLE_OR_SCRIPT.sub(" ", markup)
    text = _BREAK.sub("\n", text)
    text = _TAG.sub(" ", text)
    return html.unescape(text)


def _tidy(text: str) -> str:
    lines = [_SPACES.sub(" ", line).strip() for line in text.replace("\r\n", "\n").split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()
