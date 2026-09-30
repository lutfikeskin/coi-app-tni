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
``EIN``  employer / federal tax identification numbers
``DOB``  dates of birth
``PHONE`` phone numbers
``EMAIL`` email addresses
``ID``   unclassified identifier-like strings (recall-favoring)

Detection is recall-favoring by design: an over-redacted look-alike costs only a
little model context, because every token is restored verbatim from the vault,
while a missed identifier is a disclosure.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

KIND_SSN = "SSN"
KIND_VIN = "VIN"
KIND_DL = "DL"
KIND_POL = "POL"
KIND_EIN = "EIN"
KIND_DOB = "DOB"
KIND_PHONE = "PHONE"
KIND_EMAIL = "EMAIL"
KIND_ID = "ID"
KINDS = (KIND_SSN, KIND_VIN, KIND_DL, KIND_POL, KIND_EIN, KIND_DOB, KIND_PHONE, KIND_EMAIL, KIND_ID)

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
    vertical: bool = False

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


Fragment = tuple[str, tuple[Box, ...], bool]
"""``(text, boxes, horizontal)`` — non-horizontal (rotated) fragments never merge."""


def assemble_rows(page_index: int, fragments: Iterable[Fragment], *, source: str) -> list[TextRow]:
    """Merge text fragments that share a baseline into physical rows.

    PDF text layers and OCR engines both emit fragments (spans, cells, line
    segments).  Table cells on one baseline become a single row so that labels
    and their values, or a header and the column beneath it, can be related by
    horizontal position.  Gaps wider than a character become a double space so
    column boundaries remain visible to the detectors.  Non-horizontal
    (rotated) fragments each become their own row.
    """
    items = []
    rotated: list[TextRow] = []
    for text, boxes, horizontal in fragments:
        if not text or len(text) != len(boxes) or not any(boxes):
            continue
        if not horizontal:
            real = [box for box in boxes if box is not None]
            vertical = max(b[3] for b in real) - min(b[1] for b in real) > max(
                b[2] for b in real
            ) - min(b[0] for b in real)
            rotated.append(TextRow(page_index, text, tuple(boxes), source, vertical=vertical))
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
            previous_char_width = max(
                0.5, (previous_x1 - min(box[0] for box in real)) / max(1, len(text))
            )
        rows.append(TextRow(page_index, "".join(text_parts), tuple(box_parts), source))
    rows.extend(rotated)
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
_MONEY_CONTEXT_RE = re.compile(r"\$\s*\d[\d,]*(?:\.\d+)?[A-Za-z]*")
_LONG_OCR_VIN_FIELD_RE = re.compile(r"(?i)\bVIN\s*[:#]\s*([A-Z0-9][A-Z0-9-]{17,39})(?![A-Z0-9-])")
_PERCENT_RE = re.compile(r"^\d+(?:\.\d+)?%$")
_PHONE_RE = re.compile(r"^\(?\d{3}\)?[\-.]?\d{3}[\-.]\d{4}$")
_TIME_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")
_ZIP_PLUS4_RE = re.compile(r"^\d{5}-\d{4}$")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
_ALNUM_RE = re.compile(r"[^A-Za-z0-9]")

SSN_FORMATTED_RE = re.compile(r"(?<![\dA-Za-z-])\d{3}[- ]\d{2}[- ]\d{4}(?![\dA-Za-z-])")
SSN_DOTTED_RE = re.compile(r"(?<![\dA-Za-z.])\d{3}\.\d{2}\.\d{4}(?![\dA-Za-z.])")
SSN_BARE_RE = re.compile(r"(?<![\dA-Za-z-])\d{9}(?![\dA-Za-z-])")
_SSN_LOOSE_RE = re.compile(r"[\s:#.]*(\d[\d\s\-.]{7,12}\d)(?![\dA-Za-z])")
SSN_LABEL_RE = re.compile(
    r"(?i)\b(?:ssn|ss\s*#|soc(?:ial)?\.?\s*sec(?:urity)?\.?(?:\s*(?:number|num|no|#))?)\b"
)
EIN_FORMATTED_RE = re.compile(r"(?<![\d-])\d{2}-\d{7}(?![\d-])")
EIN_LABEL_RE = re.compile(
    r"(?i)\b(?:f\.?e\.?i\.?n\.?|e\.?i\.?n\.?"
    r"|federal\s+(?:tax\s+)?id(?:entification)?(?:\s*(?:number|num|no|#))?"
    r"|employer\s+id(?:entification)?(?:\s*(?:number|num|no|#))?"
    r"|tax(?:payer)?\s*id(?:entification)?(?:\s*(?:number|num|no|#))?|tin)\b"
)
DOB_LABEL_RE = re.compile(r"(?i)\b(?:d\.?o\.?b\.?|date\s+of\s+birth|birth\s*date|born)\b")
_MONTH_NAME_RE = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_COMPACT_MONTH_DATE = rf"{_MONTH_NAME_RE}\d{{1,2}}\d{{4}}"
_COMPACT_MONTH_DATE_RE = re.compile(rf"(?i)^(?:{_COMPACT_MONTH_DATE})(?:to{_COMPACT_MONTH_DATE})?$")
DOB_VALUE_RE = re.compile(
    rf"(?i)(?:\d{{4}}-\d{{2}}-\d{{2}}"
    rf"|\d{{1,2}}[/\-.]\d{{1,2}}[/\-.]\d{{2,4}}"
    rf"|{_MONTH_NAME_RE}\s*\d{{1,2}},?\s*\d{{4}}"
    rf"|\d{{1,2}}\s+{_MONTH_NAME_RE}\s+\d{{4}})"
)
EMAIL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9-])"
)
PHONE_VALUE_RE = re.compile(
    r"(?<![\d-])(?:\+?1[\s.\-]?)?(?:\(\d{3}\)[\s.\-]?|\d{3}[\s.\-])"
    r"\d{3}[\s.\-]\d{4}(?![\d-])"
)
PHONE_LABEL_RE = re.compile(
    r"(?i)\b(?:phone|tel|telephone|fax|cell|mobile|ph)\b\.?\s*(?:#|no\.?|number)?"
)
_PHONE_LOOSE_RE = re.compile(r"[\s:#.]*([+(\d][\d\s().\-+]{8,18}\d)")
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
    "A": 1,
    "B": 2,
    "C": 3,
    "D": 4,
    "E": 5,
    "F": 6,
    "G": 7,
    "H": 8,
    "J": 1,
    "K": 2,
    "L": 3,
    "M": 4,
    "N": 5,
    "P": 7,
    "R": 9,
    "S": 2,
    "T": 3,
    "U": 4,
    "V": 5,
    "W": 6,
    "X": 7,
    "Y": 8,
    "Z": 9,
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
        or _COMPACT_MONTH_DATE_RE.match(token)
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


_LETTER_GAP_RE = re.compile(r"^[\s.\-]{1,3}$")


def _tokens(text: str, start: int = 0, end: int | None = None) -> list[tuple[str, int, int]]:
    end = len(text) if end is None else end
    tokens = [
        (match.group(0), match.start(), match.end())
        for match in _TOKEN_RE.finditer(text, start, end)
    ]
    # Some exports letter-space values (each character its own span).  Merge a
    # run of single-character tokens separated only by small gaps of spaces,
    # hyphens or dots back into one token.
    merged: list[tuple[str, int, int]] = []
    index = 0
    while index < len(tokens):
        token, token_start, token_end = tokens[index]
        if len(token) == 1:
            run_end = index
            while (
                run_end + 1 < len(tokens)
                and len(tokens[run_end + 1][0]) == 1
                and _LETTER_GAP_RE.match(text[tokens[run_end][2] : tokens[run_end + 1][1]])
            ):
                run_end += 1
            if run_end - index + 1 >= 4:
                merged.append(
                    (text[token_start : tokens[run_end][2]], token_start, tokens[run_end][2])
                )
                index = run_end + 1
                continue
        merged.append((token, token_start, token_end))
        index += 1
    return merged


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


def _value_after_label(text: str, position: int, kind: str) -> tuple[int, int] | None:
    position = _SEPARATOR_RE.match(text, position).end()
    if position >= len(text):
        return None
    tokens = _tokens(text, position)
    if not tokens or tokens[0][1] != position:
        return None
    return _value_run(tokens, text, kind)


def _date_value_after(text: str, position: int, kind: str) -> tuple[int, int] | None:
    """Value selector for DOB: a date immediately after the label."""
    position = _SEPARATOR_RE.match(text, position).end()
    match = DOB_VALUE_RE.match(text, position)
    if match is None:
        return None
    return match.start(), match.end()


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _column_values(
    rows: list[TextRow],
    row_index: int,
    x_range: tuple[float, float],
    kind: str,
    max_rows: int,
    value_fn=None,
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
            if value_fn is not None:
                value = value_fn(row.text, tokens[first][1], kind)
            else:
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
        return all(end <= s or start >= e for s, e in self._spans.get(row_index, ()))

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
                    yield _detection(
                        KIND_SSN, row, index, match.start(), match.end(), CONFIDENCE_HIGH
                    )
        # Directly after a label, accept any nine digits with irregular
        # separators (OCR often drops or moves a hyphen).
        for label in SSN_LABEL_RE.finditer(row.text):
            loose = _SSN_LOOSE_RE.match(row.text, label.end())
            if loose is None:
                continue
            start, end = loose.start(1), loose.end(1)
            if sum(char.isdigit() for char in loose.group(1)) == 9 and claims.free(
                index, start, end
            ):
                claims.add(index, start, end)
                yield _detection(KIND_SSN, row, index, start, end, CONFIDENCE_HIGH)


_VIN_ANY_ALNUM_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{17}(?![A-Za-z0-9])")
_VIN_FULLMATCH_RE = re.compile(r"[A-HJ-NPR-Za-hj-npr-z0-9]{17}")
# VINs never contain I, O or Q; OCR reads them as those letters anyway.
_VIN_CONFUSABLES = {"I": "1", "O": "0", "Q": "0"}


def _repair_vin(read: str) -> str | None:
    """Normalise OCR-confusable I/O/Q to digits; keep the repair only when it
    yields a VIN-shaped value whose check digit validates."""
    normalised = "".join(_VIN_CONFUSABLES.get(char.upper(), char) for char in read)
    if (
        _VIN_FULLMATCH_RE.fullmatch(normalised)
        and _has_digit(normalised)
        and any(char.isalpha() for char in normalised)
        and vin_check_digit_valid(normalised)
    ):
        return normalised
    return None


def _detect_vin(rows: list[TextRow], claims: Claims) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        if row.source == "ocr":
            for match in _LONG_OCR_VIN_FIELD_RE.finditer(row.text):
                value = match.group(1)
                if len(compact(value)) <= 17 or not _has_digit(value):
                    continue
                start, end = match.span(1)
                if claims.free(index, start, end):
                    # An overlong optical field is not a validated VIN. Keep
                    # the entire reading as a reviewable fallback identifier;
                    # matching only a 17-character prefix leaves its tail.
                    claims.add(index, start, end)
                    yield _detection(KIND_ID, row, index, start, end, CONFIDENCE_LOW)
        for match in VIN_RE.finditer(row.text):
            value = match.group(0)
            if not (_has_digit(value) and any(char.isalpha() for char in value)):
                continue
            if not claims.free(index, match.start(), match.end()):
                continue
            claims.add(index, match.start(), match.end())
            if vin_check_digit_valid(value):
                yield _detection(KIND_VIN, row, index, match.start(), match.end(), CONFIDENCE_HIGH)
                continue
            repaired = _repair_vin(value) if row.source == "ocr" else None
            if repaired is not None:
                yield Detection(
                    KIND_VIN,
                    repaired,
                    row.page_index,
                    index,
                    match.start(),
                    match.end(),
                    CONFIDENCE_HIGH,
                    row.source,
                )
            else:
                yield _detection(KIND_VIN, row, index, match.start(), match.end(), CONFIDENCE_LOW)
        if row.source != "ocr":
            continue
        for match in _VIN_ANY_ALNUM_RE.finditer(row.text):
            read = match.group(0)
            # Repair must not turn ordinary all-letter labels (for example
            # "LiabilityCoverage") into VINs merely by changing I/O to digits.
            if not _has_digit(read):
                continue
            if not any(char.upper() in _VIN_CONFUSABLES for char in read):
                continue
            normalised = "".join(_VIN_CONFUSABLES.get(char.upper(), char) for char in read)
            if not _VIN_FULLMATCH_RE.fullmatch(normalised):
                continue
            if not (_has_digit(normalised) and any(char.isalpha() for char in normalised)):
                continue
            if not claims.free(index, match.start(), match.end()):
                continue
            claims.add(index, match.start(), match.end())
            repaired = _repair_vin(read)
            if repaired is not None:
                # The check digit proves the repair; store the repaired
                # value so restore returns the true VIN, not the misread.
                yield Detection(
                    KIND_VIN,
                    repaired,
                    row.page_index,
                    index,
                    match.start(),
                    match.end(),
                    CONFIDENCE_HIGH,
                    row.source,
                )
            else:
                yield _detection(KIND_VIN, row, index, match.start(), match.end(), CONFIDENCE_LOW)


def _detect_ein(rows: list[TextRow], claims: Claims) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        for match in EIN_FORMATTED_RE.finditer(row.text):
            if claims.free(index, match.start(), match.end()):
                claims.add(index, match.start(), match.end())
                yield _detection(KIND_EIN, row, index, match.start(), match.end(), CONFIDENCE_HIGH)
        for label in EIN_LABEL_RE.finditer(row.text):
            loose = _SSN_LOOSE_RE.match(row.text, label.end())
            if loose is None:
                continue
            start, end = loose.start(1), loose.end(1)
            if sum(char.isdigit() for char in loose.group(1)) == 9 and claims.free(
                index, start, end
            ):
                claims.add(index, start, end)
                yield _detection(KIND_EIN, row, index, start, end, CONFIDENCE_HIGH)


def _detect_email(rows: list[TextRow], claims: Claims) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        for match in EMAIL_RE.finditer(row.text):
            if claims.free(index, match.start(), match.end()):
                claims.add(index, match.start(), match.end())
                yield _detection(
                    KIND_EMAIL, row, index, match.start(), match.end(), CONFIDENCE_HIGH
                )


def _detect_phone(rows: list[TextRow], claims: Claims) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        for match in PHONE_VALUE_RE.finditer(row.text):
            if claims.free(index, match.start(), match.end()):
                claims.add(index, match.start(), match.end())
                yield _detection(
                    KIND_PHONE, row, index, match.start(), match.end(), CONFIDENCE_HIGH
                )
        # After a phone label accept ten digits with any separators (or eleven
        # starting with a country-code 1).
        for label in PHONE_LABEL_RE.finditer(row.text):
            loose = _PHONE_LOOSE_RE.match(row.text, label.end())
            if loose is None:
                continue
            digits = [char for char in loose.group(1) if char.isdigit()]
            if len(digits) == 10 or (len(digits) == 11 and digits[0] == "1"):
                start, end = loose.start(1), loose.end(1)
                if claims.free(index, start, end):
                    claims.add(index, start, end)
                    yield _detection(KIND_PHONE, row, index, start, end, CONFIDENCE_HIGH)


def _detect_labeled(
    rows: list[TextRow],
    claims: Claims,
    *,
    kind: str,
    label_re: re.Pattern[str],
    column_rows: int,
    value_fn=None,
) -> Iterator[Detection]:
    for index, row in enumerate(rows):
        for label in label_re.finditer(row.text):
            select = value_fn or _value_after_label
            span = select(row.text, label.end(), kind)
            if span is not None:
                if claims.free(index, *span):
                    claims.add(index, *span)
                    yield _detection(kind, row, index, span[0], span[1], CONFIDENCE_HIGH)
                continue
            label_box = row.span_box(label.start(), label.end())
            if label_box is None:
                continue
            for value_row, start, end in _column_values(
                rows, index, (label_box[0], label_box[2]), kind, column_rows, value_fn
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
        money_spans = [match.span() for match in _MONEY_CONTEXT_RE.finditer(row.text)]
        for token, start, end in _tokens(row.text):
            if any(start < right and end > left for left, right in money_spans):
                continue
            if not _has_digit(token) or _is_non_identifier_token(token):
                continue
            if len(compact(token)) < min_alnum:
                continue
            if not claims.free(index, start, end):
                continue
            claims.add(index, start, end)
            yield _detection(kind, row, index, start, end, CONFIDENCE_LOW)


def _detection(
    kind, row: TextRow, row_index: int, start: int, end: int, confidence: str
) -> Detection:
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
    found.extend(_detect_ein(rows, claims))
    found.extend(_detect_vin(rows, claims))
    found.extend(
        _detect_labeled(
            rows, claims, kind=KIND_POL, label_re=POLICY_LABEL_RE, column_rows=POLICY_COLUMN_ROWS
        )
    )
    found.extend(
        _detect_labeled(
            rows, claims, kind=KIND_DL, label_re=DL_LABEL_RE, column_rows=DL_COLUMN_ROWS
        )
    )
    found.extend(
        _detect_labeled(
            rows,
            claims,
            kind=KIND_DOB,
            label_re=DOB_LABEL_RE,
            column_rows=DL_COLUMN_ROWS,
            value_fn=_date_value_after,
        )
    )
    found.extend(_detect_email(rows, claims))
    found.extend(_detect_phone(rows, claims))
    return _ordered(found)


def detect_generic(rows: list[TextRow], claims: Claims) -> list[Detection]:
    """Recall-favoring detections; run after classified values were swept."""
    found: list[Detection] = []
    native_rows = [row for row in rows if row.source == "native"]
    if native_rows and is_driver_schedule_page(native_rows):
        found.extend(
            _detect_generic(
                rows, claims, kind=KIND_DL, min_alnum=MIN_GENERIC_ALNUM, source="native"
            )
        )
    # Labels on raster pages may be misread, so every identifier-like token
    # recognised there is protected, not only the classified ones.
    found.extend(
        _detect_generic(rows, claims, kind=KIND_ID, min_alnum=MIN_GENERIC_ALNUM, source="ocr")
    )
    # A bare nine-digit number that no label claimed is still identifier-like.
    for index, row in enumerate(rows):
        for match in SSN_BARE_RE.finditer(row.text):
            if match.start() and row.text[match.start() - 1] == "$":
                continue
            if claims.free(index, match.start(), match.end()):
                claims.add(index, match.start(), match.end())
                found.append(
                    _detection(KIND_ID, row, index, match.start(), match.end(), CONFIDENCE_LOW)
                )
    return _ordered(found)


def detect_identifiers(rows: list[TextRow]) -> list[Detection]:
    """Single-page convenience: classified detections followed by generic ones."""
    claims = Claims()
    found = detect_classified(rows, claims)
    found.extend(detect_generic(rows, claims))
    return _ordered(found)


def value_pattern(value: str, kind: str | None = None) -> re.Pattern[str] | None:
    """Boundary-aware pattern matching a value with optional separators.

    ``"CA 1234567-01"`` and ``"CA1234567 01"`` both match the pattern built
    from either spelling, so repeated occurrences in headers, footers and
    schedules are found regardless of formatting.
    """
    chars = compact(value)
    if len(chars) < 4:
        return None
    if kind == KIND_EMAIL or (kind is None and "@" in value):
        stripped = value.strip()
        local, sep, domain = stripped.rpartition("@")
        if not sep:
            return re.compile(rf"(?<![A-Za-z0-9])(?-i:{re.escape(stripped)})(?![A-Za-z0-9])")
        return re.compile(
            rf"(?<![A-Za-z0-9._%+-])(?-i:{re.escape(local)})@(?i:{re.escape(domain)})"
            rf"(?![A-Za-z0-9-]|\.[A-Za-z0-9-])"
        )
    body = r"[\s\-\u2013./()+]{0,2}".join(re.escape(char) for char in chars)
    exact = re.escape(value.strip())
    return re.compile(rf"(?<![A-Za-z0-9])(?:{exact}|{body})(?![A-Za-z0-9])", re.IGNORECASE)


def sweep_values(
    rows: list[TextRow],
    pattern: re.Pattern[str] | None,
    claims: Claims,
    kind_for=None,
) -> list[Detection]:
    """Find further occurrences of already-detected values on one page.

    ``pattern`` is the vault's combined alternation; ``kind_for`` maps matched
    text back to its identifier kind.
    """
    if pattern is None:
        return []
    found: list[Detection] = []
    for index, row in enumerate(rows):
        for match in pattern.finditer(row.text):
            if not claims.free(index, match.start(), match.end()):
                continue
            claims.add(index, match.start(), match.end())
            kind = kind_for(match.group(0)) if kind_for is not None else KIND_ID
            found.append(_detection(kind, row, index, match.start(), match.end(), CONFIDENCE_HIGH))
    return found


def find_leaks(rows: Iterable[TextRow], pattern: re.Pattern[str] | None) -> int:
    """Count rows on which any protected value is still readable."""
    if pattern is None:
        return 0
    return sum(1 for row in rows if pattern.search(row.text))


__all__ = [
    "CONFIDENCE_HIGH",
    "CONFIDENCE_LOW",
    "EIN_FORMATTED_RE",
    "EMAIL_RE",
    "KINDS",
    "KIND_DL",
    "KIND_DOB",
    "KIND_EIN",
    "KIND_EMAIL",
    "KIND_ID",
    "KIND_PHONE",
    "KIND_POL",
    "KIND_SSN",
    "KIND_VIN",
    "PHONE_VALUE_RE",
    "SSN_BARE_RE",
    "SSN_DOTTED_RE",
    "SSN_FORMATTED_RE",
    "VIN_RE",
    "Claims",
    "Detection",
    "TextRow",
    "assemble_rows",
    "compact",
    "detect_classified",
    "detect_generic",
    "detect_identifiers",
    "find_leaks",
    "is_driver_schedule_page",
    "sweep_values",
    "value_pattern",
    "vin_check_digit_valid",
]
