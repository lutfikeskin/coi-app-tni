"""Normalization for model-written text that a person confirms before it is used.

A confirmation card must show exactly what will be printed or posted. Long
runs of blank lines could push part of the text out of sight, so they are
collapsed before the text is staged.
"""

from __future__ import annotations

import re

_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)
_BBCODE = re.compile(r"\[/?[a-z][a-z0-9]*(?:=[^\]]*)?\]", re.IGNORECASE)


def collapse_lines(text: str) -> str:
    """Trim every line and keep at most one blank line between paragraphs."""

    lines = [" ".join(line.split()) for line in text.strip().splitlines()]
    kept: list[str] = []
    for line in lines:
        if line or (kept and kept[-1]):
            kept.append(line)
    return "\n".join(kept).strip()


def link_or_markup_problem(text: str) -> str | None:
    """Why plain text is required: links and BBCode render or load when displayed."""

    if _LINK.search(text):
        return "Remove web addresses; write plain text."
    if _BBCODE.search(text):
        return "Remove [tags]; write plain text."
    return None
