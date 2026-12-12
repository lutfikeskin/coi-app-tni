"""Hand-written minimal one-page PDFs with known text, for replay tests.

The output is byte-for-byte deterministic for the same lines: no dates, ids
or random values are written, so the document hash the pipeline records is
stable across runs and machines.
"""

from __future__ import annotations

_PAGE_WIDTH = 612
_PAGE_HEIGHT = 792
_LEFT_MARGIN = 40
_TOP_Y = 750
_LINE_HEIGHT = 14


def _escape(line: str) -> str:
    """Escape a line for a PDF literal string; only printable ASCII is accepted."""
    if any(not (32 <= ord(char) < 127) for char in line):
        raise ValueError("build_text_pdf accepts printable ASCII lines only")
    return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content_stream(lines: list[str]) -> bytes:
    # One self-contained text object per line, each positioned absolutely
    # (Td inside a fresh BT starts from the origin), so line order is the
    # reading order a text extractor reports.
    operations = []
    for index, line in enumerate(lines):
        y = _TOP_Y - index * _LINE_HEIGHT
        operations.append(f"BT /F1 10 Tf {_LEFT_MARGIN} {y} Td ({_escape(line)}) Tj ET")
    return ("\n".join(operations) + "\n").encode("ascii")


def build_text_pdf(lines: list[str]) -> bytes:
    """Return a valid one-page PDF showing each entry of ``lines`` on its own line."""
    if not lines:
        raise ValueError("build_text_pdf needs at least one line")
    if _TOP_Y - (len(lines) - 1) * _LINE_HEIGHT < _LINE_HEIGHT:
        raise ValueError("too many lines for one page")

    content = _content_stream(list(lines))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_WIDTH} {_PAGE_HEIGHT}] "
            "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ).encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length "
        + str(len(content)).encode("ascii")
        + b" >>\nstream\n"
        + content
        + b"endstream",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"

    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    # Each cross-reference entry is exactly 20 bytes, including its EOL.
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


__all__ = ["build_text_pdf"]
