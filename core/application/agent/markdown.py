"""A deliberately small Markdown subset rendered to safe HTML on the server.

Everything is HTML-escaped first; only the markup produced here is emitted.
Supported: paragraphs, headings (as bold lines), bold, italic, inline code,
bullet and numbered lists, simple pipe tables and fenced code. Links, images
and raw HTML are never produced, so model output cannot inject markup, remote
images or script URLs.
"""

from __future__ import annotations

import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*")
# No "*" inside an italic span: each opening "*" scans only to the next one, so
# the pattern stays linear (".+?" made "*a *a *a ..." quadratic: 4.9 s at 40,000).
_ITALIC = re.compile(r"(?<![*\w])\*(?!\s)([^*]+?)(?<!\s)\*(?![*\w])")
_CODE = re.compile(r"`([^`]+)`")
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_HEADING = re.compile(r"^\s*#{1,6}\s+(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")

MAX_INPUT = 40_000


def _inline(text: str) -> str:
    escaped = html.escape(text, quote=True)
    codes: list[str] = []

    def keep(match: re.Match[str]) -> str:
        codes.append(f"<code>{match.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    escaped = _CODE.sub(keep, escaped)
    escaped = _BOLD.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC.sub(r"<em>\1</em>", escaped)
    return re.sub(r"\x00(\d+)\x00", lambda match: codes[int(match.group(1))], escaped)


def _cells(line: str) -> list[str]:
    stripped = line.strip()
    stripped = stripped.removeprefix("|")
    stripped = stripped.removesuffix("|")
    return [cell.strip() for cell in stripped.split("|")]


def render(markdown: str) -> str:
    # NUL is the inline-code placeholder delimiter; it never belongs in an answer.
    lines = (markdown or "")[:MAX_INPUT].replace("\x00", "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []
    index = 0

    def flush() -> None:
        if paragraph:
            out.append("<p>" + "<br>".join(_inline(line) for line in paragraph) + "</p>")
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        if line.strip().startswith("```"):
            flush()
            index += 1
            block = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                block.append(lines[index])
                index += 1
            out.append("<pre><code>" + html.escape("\n".join(block)) + "</code></pre>")
            index += 1
            continue
        if not line.strip():
            flush()
            index += 1
            continue
        heading = _HEADING.match(line)
        if heading:
            flush()
            out.append(
                f'<p class="agent-md-heading"><strong>{_inline(heading.group(1))}</strong></p>'
            )
            index += 1
            continue
        if "|" in line and index + 1 < len(lines) and _TABLE_RULE.match(lines[index + 1]):
            flush()
            header = _cells(line)
            index += 2
            rows = []
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                rows.append(_cells(lines[index]))
                index += 1
            head = "".join(f"<th>{_inline(cell)}</th>" for cell in header)
            body = "".join(
                "<tr>"
                + "".join(f"<td>{_inline(cell)}</td>" for cell in row[: len(header)])
                + "</tr>"
                for row in rows
            )
            out.append(
                '<div class="agent-md-table"><table><thead><tr>'
                f"{head}</tr></thead><tbody>{body}</tbody></table></div>"
            )
            continue
        for pattern, tag in ((_BULLET, "ul"), (_NUMBERED, "ol")):
            if pattern.match(line):
                flush()
                items = []
                while index < len(lines) and pattern.match(lines[index]):
                    items.append(f"<li>{_inline(pattern.match(lines[index]).group(1))}</li>")
                    index += 1
                out.append(f"<{tag}>{''.join(items)}</{tag}>")
                break
        else:
            paragraph.append(line.strip())
            index += 1
    flush()
    return "".join(out)
