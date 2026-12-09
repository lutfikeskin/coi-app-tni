"""Shared memorandum text normalization for deterministic coverage repairs."""

from __future__ import annotations

import re

# GEICO memoranda often collapse headers without whitespace (INCLSchedule, LIABILITYEach).
_COLLAPSED_HEADER_FIXES = (
    (re.compile(r"(?i)incl(?=schedule\b)"), "INCL "),
    (re.compile(r"(?i)aggregate(?=cargo\b)"), "aggregate "),
    (re.compile(r"(?i)limit(?=personal\b)"), "Limit "),
    (re.compile(r"(?i)limit(?=product)"), "Limit "),
    (re.compile(r"(?i)liability(?=each\b)"), "Liability "),
    (re.compile(r"(?i)coverage(?=motor\b)"), "Coverage "),
    (re.compile(r"(?i)refrigeration(?=\$)"), "Refrigeration "),
    (re.compile(r"(?i)deductible(?=\$)"), "deductible "),
    (re.compile(r"(?<=[a-z])(?=[A-Z])"), " "),
)


def normalize_memo_collapsed_text(line: str) -> str:
    """Insert boundaries so section/label regexes match GEICO collapsed lines."""
    text = str(line or "")
    for pattern, replacement in _COLLAPSED_HEADER_FIXES:
        text = pattern.sub(replacement, text)
    return re.sub(r"\s+", " ", text).strip()
