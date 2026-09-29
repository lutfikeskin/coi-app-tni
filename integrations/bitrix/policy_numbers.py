"""Read the policy number out of a Bitrix deal's policy number field.

People sometimes type a note into the field: "9300157018 (switched over to
Geico)", "CA123456 - renewal", "123456 old carrier". Matching on the whole
text would never find the policy, so a single number followed by a note is
read as that number. A field that cannot be read safely (two numbers, words
first) is left unmatched and listed for someone to fix in Bitrix. Nothing is
guessed: a clean field is used exactly as before.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# How a field was read. CLEAN is the usual case and changes nothing.
CLEAN = "clean"
NOTE = "note"
UNREADABLE = "unreadable"

# A number has at least this many digits; "Unit 12" is not a policy number.
_MIN_DIGITS = 4
# A word of this many letters is a note, not part of a number ("CA", "PPA",
# "FAO" can be number prefixes or suffixes; "Geico", "renewal" are notes).
_NOTE_WORD = re.compile(r"^[^\W\d_]{4,}$")
_BRACKET = re.compile(r"[\(\[\{]")
# Separators between two numbers: "123456 / 789012", "123456 & 789012".
_NUMBER_LIST = re.compile(r"\s*(?:[/&,;|+]|\band\b|\bor\b)\s*", re.IGNORECASE)
_TRAILING = " -–—:/|,;."
# Dates and amounts belong to notes ("cancelled 01/02/2026", "$1,200").
_DATE = re.compile(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}$|^\d{4}-\d{2}-\d{2}$")
_MONEY = re.compile(r"^\$[\d,.]+-?$")
_SECOND_NUMBER = re.compile(rf"\d{{{_MIN_DIGITS},}}")
# Two long numbers side by side ("123456789 9876543210") are two policies.
_LONG_PART = re.compile(r"\d{6,}")


@dataclass(frozen=True)
class PolicyNumberReading:
    number: str | None
    status: str

    @property
    def has_issue(self) -> bool:
        return self.status != CLEAN


def _digits(text: str) -> int:
    return sum(ch.isdigit() for ch in text)


def _single_number(text: str) -> bool:
    """One number, possibly with spaces or a short prefix ("CA 1234567")."""
    parts = [part for part in _NUMBER_LIST.split(text) if part.strip()]
    long_parts = [token for token in text.split() if _LONG_PART.search(token)]
    return len(parts) == 1 and len(long_parts) <= 1 and _digits(text) >= _MIN_DIGITS


def _is_note_token(token: str) -> bool:
    return bool(_NOTE_WORD.match(token) or _DATE.match(token) or _MONEY.match(token))


def read_policy_number(raw: object) -> PolicyNumberReading:
    text = " ".join(str(raw or "").split())
    if not text:
        return PolicyNumberReading(None, CLEAN)
    bracket = _BRACKET.search(text)
    tokens = text.split(" ")
    note_at = next((i for i, token in enumerate(tokens) if _is_note_token(token)), None)
    if bracket is None and note_at is None:
        if _single_number(text) or _digits(text) < _MIN_DIGITS:
            # Short or unusual values are passed on as before; they simply
            # match nothing unless a policy has that exact number.
            return PolicyNumberReading(text, CLEAN)
        return PolicyNumberReading(None, UNREADABLE)
    cut = len(text)
    if bracket is not None:
        cut = bracket.start()
    if note_at is not None:
        cut = min(cut, len(" ".join(tokens[:note_at])))
    # The number ends at its last part with a digit: "123456 old carrier" is
    # 123456, "CA 1234567 renewal" is CA 1234567.
    head_tokens = text[:cut].split()
    last_digit = max((i for i, token in enumerate(head_tokens) if _digits(token)), default=-1)
    head = " ".join(head_tokens[: last_digit + 1]).strip().rstrip(_TRAILING).strip()
    tail = text[len(" ".join(head_tokens[: last_digit + 1])) :] if head else text
    tail = " ".join(
        t
        for t in tail.split()
        if not (_DATE.match(t.strip("()[],.")) or _MONEY.match(t.strip("()[],.")))
    )
    # A second number in the note ("123456 renewed as 789012") is ambiguous.
    if head and _single_number(head) and not _SECOND_NUMBER.search(tail):
        return PolicyNumberReading(head, NOTE)
    return PolicyNumberReading(None, UNREADABLE)
