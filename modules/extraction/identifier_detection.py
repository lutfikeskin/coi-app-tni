"""Deterministic detection of regulated identifiers in reconstructed text rows.

This module is provider-free and PDF-library-free.  It works on ``TextRow``
objects (one physical row of text with a bounding box per character) and
returns ``Detection`` spans.  Redaction and token bookkeeping live in
``identifier_protection``.

Protected identifier kinds:

``SSN``  social security numbers
``VIN``  vehicle identification numbers
``DL``   driver license numbers
``POL``  policy numbers
``ID``   unclassified identifier-like strings on OCR pages (recall-favoring)

Detection is recall-favoring by design: an over-redacted look-alike costs only a
little model context, because every token is restored verbatim from the vault,
while a missed identifier is a disclosure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Iterator

KIND_SSN = "SSN"
KIND_VIN = "VIN"
KIND_DL = "DL"
KIND_POL = "POL"
KIND_ID = "ID"
KINDS = (KIND_SSN, KIND_VIN, KIND_DL, KIND_POL, KIND_ID)

CONFIDENCE_HIGH = "high"
CONFIDENCE_LOW = "low"

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class TextRow:
    """One physical row of text with one bounding box per character.

    ``boxes[i]`` is ``None`` for synthetic spaces inserted between separated
    fragments.  ``source`` is ``native`` for text-layer rows and ``ocr`` for
    rows recognised from raster images.
    """

    page_index: int
    text: str
    boxes: tuple[Box | None, ...]
    source: str = "native"

    def span_box(self, start: int, end: int) -> Box | None:
        boxes = [box for box in self.boxes[start:end] if box is not None]
        if not boxes:
            return None
        return (
            min(box[0] for box in boxes),
            min(box[1] for box in boxes),
            max(box[2] for box in boxes),
            max(box[3] for box in boxes),
        )

    @property
    def y_range(self) -> tuple[float, float] | None:
        box = self.span_box(0, len(self.text))
        return (box[1], box[3]) if box else None


Fragment = tuple[str, tuple[Box, ...]]


def assemble_rows(page_index: int, fragments: Iterable[Fragment], *, source: str) -> list[TextRow]:
    """Merge text fragments that share a baseline into physical rows.

    PDF text layers and OCR engines both emit fragments (spans, cells, line
    segments).  Table cells on one baseline become a single row so that labels
    and their values, or a header and the column beneath it, can be related by
    horizontal position.  Gaps wider than a character become a double space so
    column boundaries remain visible to the detectors.
    """
    items = []
    for text, boxes in fragments:
        if not text or len(text) != len(boxes) or not any(boxes):
            continue
        real = [box for box in boxes if box is not None]
        y0 = min(box[1] for box in real)
        y1 = max(box[3] for box in real)
        x0 = min(box[0] for box in real)
        items.append((y0, y1, x0, text, tuple(boxes)))
    items.sort(key=lambda item: ((item[0] + item[1]) / 2, item[2]))

    groups: list[list[tuple]] = []
    for item in items:
        y0, y1 = item[0], item[1]
        if groups:
            g_y0 = min(member[0] for member in groups[-1])
            g_y1 = max(member[1] for member in groups[-1])
            overlap = min(y1, g_y1) - max(y0, g_y0)
            smaller = max(0.1, min(y1 - y0, g_y1 - g_y0))
            if overlap >= 0.5 * smaller:
                groups[-1].append(item)
                continue
        groups.append([item])

    rows: list[TextRow] = []
    for group in groups:
        group.sort(key=lambda item: item[2])
        text_parts: list[str] = []
        box_parts: list[Box | None] = []
        previous_x1: float | None = None
        previous_char_width = 4.0
        for _y0, _y1, x0, text, boxes in group:
            if previous_x1 is not None:
                gap = x0 - previous_x1
                if gap > 1.5 * previous_char_width:
                    text_parts.append("  ")
                    box_parts.extend((None, None))
                elif gap > 0.1 * previous_char_width:
                    text_parts.append(" ")
                    box_parts.append(None)
            text_parts.append(text)
            box_parts.extend(boxes)
            real = [box for box in boxes if box is not None]
            previous_x1 = max(box[2] for box in real)
            previous_char_width = max(0.5, (previous_x1 - min(box[0] for box in real)) / max(1, len(text)))
        rows.append(TextRow(page_index, "".join(text_parts), tuple(box_parts), source))
    return rows


@dataclass(frozen=True)
class Detection:
    kind: str
    value: str
    page_index: int
    row_index: int
    start: int
    end: int
    confidence: str
    source: str


_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-/.]*")
_DATE_RE = re.compile(r"^\d{1,4}[/\-.]\d{1,2}[/\-.]\d{1,4}$")
_DATE_INSIDE_RE = re.compile(r"\d{1,4}[/\-.]\d{1,2}[/\-.]\d{1,4}")
_GLUED_WORD_RE = re.compile(r"(?<=\d)[A-Za-z]*[a-z]{2,}")
_MONEY_RE = re.compile(r"^\$?\d{1,3}(?:,\d{3})+(?:\.\d+)?$|^\$\d+(?:\.\d+)?$")
_PERCENT_RE = re.compile(r"^\d+(?:\.\d+)?%$")
_PHONE_RE = re.compile(r"^\(?\d{3}\)?[\-.]?\d{3}[\-.]\d{4}$")
_TIME_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")
_ZIP_PLUS4_RE = re.compile(r"^\d{5}-\d{4}$")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
_ALNUM_RE = re.compile(r"[^A-Za-z0-9]")

SSN_FORMATTED_RE = re.compile(r"(?<![\dA-Za-z-])\d{3}[- ]\d{2}[- ]\d{4}(?![\dA-Za-z-])")
SSN_BARE_RE = re.compile(r"(?<![\dA-Za-z-])\d{9}(?![\dA-Za-z-])")
_SSN_LOOSE_RE = re.compile(r"[\s:#.]*(\d[\d\s\-]{7,12}\d)(?![\dA-Za-z])")
SSN_LABEL_RE = re.compile(
    r"(?i)\b(?:ssn|ss\s*#|soc(?:ial)?\.?\s*sec(?:urity)?\.?(?:\s*(?:number|num|no|#))?"
    r"|tax(?:payer)?\s*id(?:entification)?(?:\s*(?:number|num|no|#))?|tin)\b"
)
VIN_RE = re.compile(r"(?<![A-Za-z0-9])[A-HJ-NPR-Za-hj-npr-z0-9]{17}(?![A-Za-z0-9])")
POLICY_LABEL_RE = re.compile(
    r"(?i)\b(?:policy|pol)\.?\s*(?:(?:number|num|no|nbr|id)\b\.?|#)"
    r"|\bpolicy\s*:"
    r"|\b(?:renewal\s+of|prior\s+policy|previous\s+policy|replaces\s+policy|expiring\s+policy)\b\s*:?"
)
DL_LABEL_RE = re.compile(
    r"(?i)\b(?:(?:driver'?s?|operator'?s?)\s*)?"
    r"(?:lic\.?|licen[cs]e|d\.?l\.?|cdl|dln)"
    r"\s*(?:(?:number|num|no|nbr|id)\b\.?|#)?(?=[\s:#.]|$)"
)
DRIVER_PAGE_RE = re.compile(
    r"(?i)\b(?:schedule\s+of\s+drivers?|drivers?\s+(?:schedule|information|list|section)"
    r"|date\s+of\s+birth|dob|yrs?\.?\s*(?:of\s+)?(?:driving\s+)?exp|years?\s+(?:of\s+)?(?:driving\s+)?experience"
    r"|date\s+of\s+hire|hire\s+date|excluded\s+drivers?)\b"
)
_SEPARATOR_RE = re.compile(r"[\s:#.\-\u2013]*")
_VIN_TRANSLITERATION = {
    **{str(digit): digit for digit in range(10)},
    "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6, "G": 7, "H": 8,
    "J": 1, "K": 2, "L": 3, "M": 4, "N": 5, "P": 7, "R": 9,
    "S": 2, "T": 3, "U": 4, "V": 5, "W": 6, "X": 7, "Y": 8, "Z": 9,
}
_VIN_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)

MIN_POLICY_ALNUM = 5
MIN_DL_ALNUM = 5
MIN_GENERIC_ALNUM = 6
MAX_VALUE_TOKENS = 5
MAX_VALUE_CHARS = 40
POLICY_COLUMN_ROWS = 3
DL_COLUMN_ROWS = 60


def compact(value: str) -> str:
    """Uppercase alphanumeric form used for identity and leak checks."""
    return _ALNUM_RE.sub("", value).upper()


def vin_check_digit_valid(vin: str) -> bool:
    candidate = compact(vin)
    if len(candidate) != 17:
        return False
    total = 0
    for char, weight in zip(candidate, _VIN_WEIGHTS):
        value = _VIN_TRANSLITERATION.get(char)
        if value is None:
            return False
        total += value * weight
    remainder = total % 11
    expected = "X" if remainder == 10 else str(remainder)
    return candidate[8] == expected


def _is_non_identifier_token(token: str) -> bool:
    if (
        _DATE_RE.match(token)
        or _MONEY_RE.match(token)
        or _PERCENT_RE.match(token)
        or _PHONE_RE.match(token)
        or _TIME_RE.match(token)
        or _ZIP_PLUS4_RE.match(token)
        or _YEAR_RE.match(token)
    ):
        return True
    # OCR may glue a date range into one token ("01/01/2025to01/01/2026");
    # once the dates are removed no digits should remain.
    stripped = _DATE_INSIDE_RE.sub("", token)
    return stripped != token and not _has_digit(stripped)


def _has_digit(token: str) -> bool:
    return any(char.isdigit() for char in token)


def _tokens(text: str, start: int = 0, end: int | None = None) -> list[tuple[str, int, int]]:
    end = len(text) if end is None else end
    return [
        (match.group(0), match.start(), match.end())
        for match in _TOKEN_RE.finditer(text, start, end)
    ]


def _contiguous(previous_end: int, next_start: int, text: str) -> bool:
    gap = text[previous_end:next_start]
    return gap in ("", " ")


def _value_run(
    tokens: list[tuple[str, int, int]],
    text: str,
    kind: str,
) -> tuple[int, int] | None:
    """Select the identifier value from tokens that start right after a label."""
    run: list[tuple[str, int, int]] = []
    tentative_prefix = False
    previous_end: int | None = None
    for token, start, end in tokens[:MAX_VALUE_TOKENS]:
        if previous_end is not None and not _contiguous(previous_end, start, text):
            break
        if _is_non_identifier_token(token):
            break
        if _has_digit(token):
            glued = _GLUED_WORD_RE.search(token)
            if glued:
                # OCR can glue the next word onto a value ("1234567-01Page");
                # keep the identifier part and stop the run there.
                token, end = token[: glued.start()], start + glued.start()
                if _has_digit(token):
                    run.append((token, start, end))
                tentative_prefix = False
                break
            run.append((token, start, end))
            tentative_prefix = False
        elif not run and token.isalpha() and token.isupper() and len(token) <= 4:
            # Short uppercase prefixes such as "CA 1234567" belong to the value;
            # a two-letter prefix on a license row is the state column.
            if kind == KIND_DL and len(token) == 2:
                break
            run.append((token, start, end))
            tentative_prefix = True
        else:
            break
        previous_end = end
    if tentative_prefix:
        run.pop()
    if not run:
        return None
    value_start, value_end = run[0][1], run[-1][2]
    value = text[value_start:value_end]
    if len(value) > MAX_VALUE_CHARS:
        return None
    alnum = compact(value)
    minimum = MIN_POLICY_ALNUM if kind == KIND_POL else MIN_DL_ALNUM
    if len(alnum) < minimum or not _has_digit(alnum):
        return None
    if kind == KIND_POL and sum(char.isdigit() for char in alnum) < 2:
        return None
    return value_start, value_end


def _value_after_label(text: str, label_end: int, kind: str) -> tuple[int, int] | None:
    position = _SEPARATOR_RE.match(text, label_end).end()
    if position >= len(text):
        return None
    tokens = _tokens(text, position)
    if not tokens or tokens[0][1] != position:
        return None
    return _value_run(tokens, text, kind)


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _column_values(
    rows: list[TextRow],
    row_index: int,
    x_range: tuple[float, float],
    kind: str,
    max_rows: int,
) -> Iterator[tuple[int, int, int]]:
    """Yield ``(row_index, start, end)`` values under a column header."""
    x0, x1 = x_range
    tolerance = max(6.0, 0.35 * (x1 - x0))
    empty_streak = 0
    previous = rows[row_index].y_range
    for index in range(row_index + 1, min(len(rows), row_index + 1 + max_rows)):
        row = rows[index]
        current = row.y_range
        if previous and current:
            row_height = max(1.0, current[1] - current[0])
            if current[0] - previous[1] > 2.5 * row_height:
                break
        previous = current or previous
        tokens = _tokens(row.text)
        first = None
        best_overlap = 0.0
        for position, (token, start, end) in enumerate(tokens):
            box = row.span_box(start, end)
            if box is None:
                continue
            overlap = _overlap(box[0], box[2], x0 - tolerance, x1 + tolerance)
            if overlap > best_overlap:
                first, best_overlap = position, overlap
        value = None
        if first is not None:
            # Walk back over a contiguous short prefix (e.g. "CA 1234567").
            begin = first
            while begin > 0 and _contiguous(tokens[begin - 1][2], tokens[begin][1], row.text):
                prior = tokens[begin - 1][0]
                if prior.isalpha() and prior.isupper() and len(prior) <= 4:
                    begin -= 1
                else:
                    break
            value = _value_run(tokens[begin:], row.text, kind)
        if value is None:
            empty_streak += 1
            if empty_streak >= 2:
                break
            continue
        empty_streak = 0
        yield index, value[0], value[1]


class Claims:
    """Character spans already assigned on each row, to avoid double detection."""

    def __init__(self) -> None:
        self._spans: dict[int, list[tuple[int, int]]] = {}

    def free(self, row_index: int, start: int, end: int) -> bool:
        return all(
            end <= s or start >= e for s, e in self._spans.get(row_index, ())
        )

    def add(self, row_index: int, start: int, end: int) -> None:
        self._spans.setdefault(row_index, []).append((start, end))


def _detect_ssn(rows: list[TextRow], claims: Claims) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        for match in SSN_FORMATTED_RE.finditer(row.text):
            if claims.free(index, match.start(), match.end()):
                claims.add(index, match.start(), match.end())
                yield _detection(KIND_SSN, row, index, match.start(), match.end(), CONFIDENCE_HIGH)
        context = row.text + " " + (rows[index - 1].text if index else "")
        if SSN_LABEL_RE.search(context):
            for match in SSN_BARE_RE.finditer(row.text):
                if claims.free(index, match.start(), match.end()):
                    claims.add(index, match.start(), match.end())
                    yield _detection(KIND_SSN, row, index, match.start(), match.end(), CONFIDENCE_HIGH)
        # Directly after a label, accept any nine digits with irregular
        # separators (OCR often drops or moves a hyphen).
        for label in SSN_LABEL_RE.finditer(row.text):
            loose = _SSN_LOOSE_RE.match(row.text, label.end())
            if loose is None:
                continue
            start, end = loose.start(1), loose.end(1)
            if sum(char.isdigit() for char in loose.group(1)) == 9 and claims.free(index, start, end):
                claims.add(index, start, end)
                yield _detection(KIND_SSN, row, index, start, end, CONFIDENCE_HIGH)


def _detect_vin(rows: list[TextRow], claims: Claims) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        for match in VIN_RE.finditer(row.text):
            value = match.group(0)
            if not (_has_digit(value) and any(char.isalpha() for char in value)):
                continue
            if not claims.free(index, match.start(), match.end()):
                continue
            claims.add(index, match.start(), match.end())
            confidence = CONFIDENCE_HIGH if vin_check_digit_valid(value) else CONFIDENCE_LOW
            yield _detection(KIND_VIN, row, index, match.start(), match.end(), confidence)


def _detect_labeled(
    rows: list[TextRow],
    claims: Claims,
    *,
    kind: str,
    label_re: re.Pattern[str],
    column_rows: int,
) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        for label in label_re.finditer(row.text):
            span = _value_after_label(row.text, label.end(), kind)
            if span is not None:
                if claims.free(index, *span):
                    claims.add(index, *span)
                    yield _detection(kind, row, index, span[0], span[1], CONFIDENCE_HIGH)
                continue
            label_box = row.span_box(label.start(), label.end())
            if label_box is None:
                continue
            for value_row, start, end in _column_values(
                rows, index, (label_box[0], label_box[2]), kind, column_rows
            ):
                if claims.free(value_row, start, end):
                    claims.add(value_row, start, end)
                    yield _detection(kind, rows[value_row], value_row, start, end, CONFIDENCE_HIGH)


def _detect_generic(
    rows: list[TextRow],
    claims: Claims,
    *,
    kind: str,
    min_alnum: int,
    source: str | None = None,
) -> Iterator[Detection]:
    """Recall-favoring pass: any unclaimed identifier-like token."""
    for index, row in enumerate(rows):
        if source is not None and row.source != source:
            continue
        for token, start, end in _tokens(row.text):
            if not _has_digit(token) or _is_non_identifier_token(token):
                continue
            if len(compact(token)) < min_alnum:
                continue
            if not claims.free(index, start, end):
                continue
            claims.add(index, start, end)
            yield _detection(kind, row, index, start, end, CONFIDENCE_LOW)


def _detection(kind, row: TextRow, row_index: int, start: int, end: int, confidence: str) -> Detection:
    return Detection(
        kind=kind,
        value=row.text[start:end],
        page_index=row.page_index,
        row_index=row_index,
        start=start,
        end=end,
        confidence=confidence,
        source=row.source,
    )


def is_driver_schedule_page(rows: Iterable[TextRow]) -> bool:
    text = " ".join(row.text for row in rows)
    return bool(DRIVER_PAGE_RE.search(text)) and "driver" in text.lower()


def _ordered(found: Iterable[Detection]) -> list[Detection]:
    return sorted(found, key=lambda item: (item.page_index, item.row_index, item.start))


def detect_classified(rows: list[TextRow], claims: Claims) -> list[Detection]:
    """Pattern- and label-driven detections for one page, in a fixed order."""
    found: list[Detection] = list(_detect_ssn(rows, claims))
    found.extend(_detect_vin(rows, claims))
    found.extend(
        _detect_labeled(rows, claims, kind=KIND_POL, label_re=POLICY_LABEL_RE, column_rows=POLICY_COLUMN_ROWS)
    )
    found.extend(
        _detect_labeled(rows, claims, kind=KIND_DL, label_re=DL_LABEL_RE, column_rows=DL_COLUMN_ROWS)
    )
    return _ordered(found)


def detect_generic(rows: list[TextRow], claims: Claims) -> list[Detection]:
    """Recall-favoring detections; run after classified values were swept."""
    found: list[Detection] = []
    native_rows = [row for row in rows if row.source == "native"]
    if native_rows and is_driver_schedule_page(native_rows):
        found.extend(
            _detect_generic(rows, claims, kind=KIND_DL, min_alnum=MIN_GENERIC_ALNUM, source="native")
        )
    # Labels on raster pages may be misread, so every identifier-like token
    # recognised there is protected, not only the classified ones.
    found.extend(
        _detect_generic(rows, claims, kind=KIND_ID, min_alnum=MIN_GENERIC_ALNUM, source="ocr")
    )
    return _ordered(found)


def detect_identifiers(rows: list[TextRow]) -> list[Detection]:
    """Single-page convenience: classified detections followed by generic ones."""
    claims = Claims()
    found = detect_classified(rows, claims)
    found.extend(detect_generic(rows, claims))
    return _ordered(found)


def value_pattern(value: str) -> re.Pattern[str] | None:
    """Boundary-aware pattern matching a value with optional separators.

    ``"CA 1234567-01"`` and ``"CA1234567 01"`` both match the pattern built
    from either spelling, so repeated occurrences in headers, footers and
    schedules are found regardless of formatting.
    """
    chars = compact(value)
    if len(chars) < 4:
        return None
    body = r"[\s\-\u2013.]{0,2}".join(re.escape(char) for char in chars)
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)


def sweep_values(
    rows: list[TextRow],
    patterns: dict[str, tuple[str, re.Pattern[str]]],
    claims: Claims,
) -> list[Detection]:
    """Find further occurrences of already-detected values on one page."""
    found: list[Detection] = []
    for index, row in enumerate(rows):
        for kind, pattern in patterns.values():
            for match in pattern.finditer(row.text):
                if not claims.free(index, match.start(), match.end()):
                    continue
                claims.add(index, match.start(), match.end())
                found.append(_detection(kind, row, index, match.start(), match.end(), CONFIDENCE_HIGH))
    return found


def find_leaks(rows: Iterable[TextRow], patterns: Iterable[re.Pattern[str]]) -> int:
    """Count rows on which any protected value is still readable."""
    leaks = 0
    for row in rows:
        if any(pattern.search(row.text) for pattern in patterns):
            leaks += 1
    return leaks


__all__ = [
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "Claims",
    "Detection",
    "assemble_rows",
    "detect_classified",
    "detect_generic",
    "KINDS",
    "KIND_DL",
    "KIND_ID",
    "KIND_POL",
    "KIND_SSN",
    "KIND_VIN",
    "TextRow",
    "compact",
    "detect_identifiers",
    "find_leaks",
    "is_driver_schedule_page",
    "sweep_values",
    "value_pattern",
    "vin_check_digit_valid",
]
