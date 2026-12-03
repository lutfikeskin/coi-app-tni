"""Turn an assistant answer into Bitrix chat messages.

Bitrix renders BB-code, not Markdown. The model's text is made inert first:
square brackets become parentheses, so it can never write a tag (Bitrix
``[send=...]`` and ``[put=...]`` render as buttons that post text as whoever
clicks them, and ``[url=...]`` makes links); web addresses are defanged
(``hxxps://``); ``>>`` quote markers are dropped. Only then is the Markdown
subset the assistant writes converted to Bitrix tags, and the only links in a
reply are the server-built ones added here: Bitrix CRM records. A reply never
links into TNI Ops, because everyone in a group chat sees it, including
Bitrix-only people who cannot sign in there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_MESSAGE_CHARS = 4000

_BOLD = re.compile(r"\*\*(.+?)\*\*")
# Same linear pattern as the panel's renderer: no "*" inside an italic span.
_ITALIC = re.compile(r"(?<![*\w])\*(?!\s)([^*]+?)(?<!\s)\*(?![*\w])")
_CODE = re.compile(r"`([^`]+)`")
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")
_HEADING = re.compile(r"^\s*#{1,6}\s+(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_QUOTE = re.compile(r"^(\s*)>+\s?")
_SCHEMES = (
    (re.compile(r"https://", re.IGNORECASE), "hxxps://"),
    (re.compile(r"http://", re.IGNORECASE), "hxxp://"),
    (re.compile(r"\bwww\.", re.IGNORECASE), "www(.)"),
)


@dataclass(frozen=True)
class ReplyLink:
    label: str
    url: str


def inert(text: str) -> str:
    """Model or record text with no Bitrix tags, quote markers or live web addresses."""

    text = text.replace("\x00", "").replace("[", "(").replace("]", ")")
    for pattern, replacement in _SCHEMES:
        text = pattern.sub(replacement, text)
    return "\n".join(_QUOTE.sub(r"\1", line) for line in text.split("\n"))


def _inline(text: str) -> str:
    # NUL is the inline-code placeholder delimiter; it never belongs in a message.
    text = text.replace("\x00", "")
    codes: list[str] = []

    def keep(match: re.Match[str]) -> str:
        codes.append(match.group(1))
        return f"\x00{len(codes) - 1}\x00"

    text = _CODE.sub(keep, text)
    text = _BOLD.sub(r"[b]\1[/b]", text)
    text = _ITALIC.sub(r"[i]\1[/i]", text)
    return re.sub(r"\x00(\d+)\x00", lambda match: codes[int(match.group(1))], text)


def markdown_to_bbcode(text: str) -> str:
    """The assistant's Markdown subset as Bitrix BB-code, after making the text inert."""

    lines = inert(text.replace("\r\n", "\n")).split("\n")
    out: list[str] = []
    in_code = False
    for line in lines:
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            out.append(line)
            continue
        if _TABLE_RULE.match(line) and "|" in line:
            continue
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if heading:
            out.append(f"[b]{_inline(heading.group(1).strip())}[/b]")
        elif bullet:
            out.append(f"• {_inline(bullet.group(1))}")
        elif line.strip().startswith("|") and line.strip().endswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            out.append(" | ".join(_inline(cell) for cell in cells))
        else:
            out.append(_inline(line))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _split(text: str, limit: int) -> list[str]:
    """Split at blank lines, then lines, then hard at ``limit``."""

    chunks: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        # (piece, separator before it): a paragraph's first piece follows a blank line.
        pieces: list[tuple[str, str]] = []
        for line in paragraph.split("\n") if len(paragraph) > limit else [paragraph]:
            for start in range(0, max(len(line), 1), limit):
                pieces.append((line[start : start + limit], "\n" if pieces else "\n\n"))
        for piece, joiner in pieces:
            candidate = f"{current}{joiner}{piece}" if current else piece
            if len(candidate) <= limit:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = piece
    if current:
        chunks.append(current)
    return chunks


def footer(
    *,
    prepared: list[str],
    can_confirm: bool,
    sources: list[ReplyLink],
) -> str:
    parts: list[str] = []
    if prepared and can_confirm:
        parts.append("Only TNI Ops users can do this: confirm it in TNI Ops within 10 minutes.")
    elif prepared:
        parts.append("Only TNI Ops users can do this, in TNI Ops.")
    if sources:
        parts.append("\n".join(f"• [url={link.url}]{inert(link.label)}[/url]" for link in sources))
    return "\n\n".join(parts)


_RECORD_ID = re.compile(r"#(\d{1,12})\b")


def linked_card(text: str, links: dict[str, str], limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """A server-written card with each ``#id`` in ``links`` made a link in place.

    The text is made inert first, so record text inside it (deal titles) can add no
    tag; only the links built here, from the portal address and a record id, are live.
    """

    body = markdown_to_bbcode(text) or "(No summary text.)"

    def link(match: re.Match[str]) -> str:
        url = links.get(match.group(1))
        return f"[url={url}]{match.group(0)}[/url]" if url else match.group(0)

    # Messages split between lines, and a card line is far shorter than a message.
    return _split(_RECORD_ID.sub(link, body), limit)


def to_bitrix(
    text: str,
    *,
    prepared: list[str] | None = None,
    can_confirm: bool = False,
    sources: list[ReplyLink] | None = None,
    limit: int = MAX_MESSAGE_CHARS,
) -> list[str]:
    """The messages to send, in order, each at most ``limit`` characters."""

    body = markdown_to_bbcode(text) or "(No answer text.)"
    tail = footer(
        prepared=list(prepared or []),
        can_confirm=can_confirm,
        sources=list(sources or []),
    )
    messages = _split(body, limit)
    if tail:
        if len(messages[-1]) + 2 + len(tail) <= limit:
            messages[-1] = f"{messages[-1]}\n\n{tail}"
        else:
            messages.extend(_split(tail, limit))
    return messages
