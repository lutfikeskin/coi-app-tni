"""Read untrusted PDFs in a child process with a deadline and resource limits.

pypdf runs in this process's memory and CPU. A compressed or crafted PDF can
make one page's text decode for minutes or grow without bound, tying up an
extraction worker (or, inline, the web process). :func:`read_pdf` parses the
document once, in ``pdf_sandbox_child.py``, and returns plain data: page count,
per-page text and size, and bounded metadata.

The child is started with ``subprocess`` (``sys.executable -I``), not
``multiprocessing``: Celery prefork workers are daemonic and may not have
multiprocessing children, and a fresh interpreter shares no application state.
On timeout ``subprocess.run`` kills and reaps the child.

Limits (environment, read per call):

- ``PDF_SANDBOX_TIMEOUT_SECONDS`` (default 60): wall-clock deadline everywhere,
  and the child's ``RLIMIT_CPU`` where the ``resource`` module exists.
- ``PDF_SANDBOX_MAX_MEMORY_MB`` (default 1024): the child's ``RLIMIT_AS``, on
  Linux only (macOS ignores it; Windows has no ``resource``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from core.application.errors import UnsupportedMediaError
from core.application.pdf_upload import DEFAULT_MAX_PDF_PAGES, validate_pdf_page_count
from core.logger import logger

DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_MAX_MEMORY_MB = 1024
# Characters kept per page. Real policy pages are a few thousand characters.
PAGE_TEXT_CHAR_BUDGET = 200_000
UNSAFE_PDF_MESSAGE = (
    "This PDF could not be read safely. It may be damaged or built in an unusual way; "
    "save or print it to a new PDF and upload that copy."
)
_CHILD_SCRIPT = Path(__file__).with_name("pdf_sandbox_child.py")
# The child gets no secrets: only what an interpreter needs to start.
_CHILD_ENV_KEYS = ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")


class UnsafePdfError(UnsupportedMediaError):
    """The PDF ran past the sandbox deadline or limits, or crashed its reader."""

    default_error_code = "upload.unsafe_pdf"


def _bounded_int(value: str | None, default: int, *, minimum: int, maximum: int) -> int:
    try:
        parsed = int(str(value or "").strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


@dataclass(frozen=True)
class PdfSandboxLimits:
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_memory_mb: int = DEFAULT_MAX_MEMORY_MB

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PdfSandboxLimits:
        source = env if env is not None else os.environ
        return cls(
            # Well under the Celery soft limit, which also covers Gemini calls.
            timeout_seconds=_bounded_int(
                source.get("PDF_SANDBOX_TIMEOUT_SECONDS"),
                DEFAULT_TIMEOUT_SECONDS,
                minimum=5,
                maximum=300,
            ),
            max_memory_mb=_bounded_int(
                source.get("PDF_SANDBOX_MAX_MEMORY_MB"),
                DEFAULT_MAX_MEMORY_MB,
                minimum=256,
                maximum=16_384,
            ),
        )


@dataclass(frozen=True)
class PdfPage:
    text: str
    width: float
    height: float


@dataclass(frozen=True)
class SandboxedPdf:
    """What the sandbox read. ``pages`` is empty when the page cap refused it."""

    page_count: int
    pages: tuple[PdfPage, ...]
    metadata: Mapping[str, str]


def _child_env() -> dict[str, str]:
    env = {key: os.environ[key] for key in _CHILD_ENV_KEYS if os.environ.get(key)}
    env["LANG"] = "C.UTF-8"
    return env


def _refuse(reason: str, *, byte_count: int, started: float) -> UnsafePdfError:
    # Sizes and timings only: never content, filenames or reader output.
    logger.warning(
        "pdf.sandbox_refused reason={reason} byte_count={byte_count} elapsed_ms={elapsed_ms}",
        reason=reason,
        byte_count=byte_count,
        elapsed_ms=round((time.monotonic() - started) * 1000),
    )
    return UnsafePdfError(UNSAFE_PDF_MESSAGE)


def read_pdf(
    content: bytes,
    *,
    max_pages: int | None = DEFAULT_MAX_PDF_PAGES,
    text_pages: int | None = None,
    page_char_budget: int = PAGE_TEXT_CHAR_BUDGET,
    limits: PdfSandboxLimits | None = None,
) -> SandboxedPdf:
    """Validate and read ``content`` in the sandbox.

    ``max_pages`` refuses longer documents before any page text is decoded
    (``None`` accepts any count, as a verification lookup would); ``text_pages``
    reads only the leading pages. Raises :class:`UnsupportedMediaError` for an
    unparseable, encrypted or over-long PDF, and :class:`UnsafePdfError` when
    the reader overran its deadline or limits. Failing to start the child at
    all is the server's problem, not the PDF's, and raises ``OSError``.
    """
    limits = limits or PdfSandboxLimits.from_env()
    payload = bytes(content)
    options = {
        "max_pages": max_pages,
        "text_pages": text_pages,
        "page_chars": int(page_char_budget),
        "cpu_seconds": limits.timeout_seconds,
        "memory_bytes": limits.max_memory_mb * 1024 * 1024,
    }
    started = time.monotonic()
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-B", str(_CHILD_SCRIPT), json.dumps(options)],
            input=payload,
            capture_output=True,
            timeout=limits.timeout_seconds,
            env=_child_env(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise _refuse("deadline", byte_count=len(payload), started=started) from None
    if completed.returncode != 0:
        # Killed by RLIMIT_CPU (SIGXCPU) or the OOM killer, out of memory or
        # recursion, or crashed. stderr is discarded: it can quote the PDF.
        raise _refuse(
            f"exit_{completed.returncode}", byte_count=len(payload), started=started
        ) from None
    try:
        result = json.loads(completed.stdout)
    except ValueError:
        raise _refuse("bad_output", byte_count=len(payload), started=started) from None
    status = result.get("status") if isinstance(result, dict) else None
    if status == "unparseable":
        raise UnsupportedMediaError("The PDF could not be parsed.")
    if status == "encrypted":
        raise UnsupportedMediaError("Encrypted PDFs are not accepted.")
    if status != "ok":
        raise _refuse(str(status)[:32], byte_count=len(payload), started=started)
    page_count = int(result.get("page_count") or 0)
    if max_pages is not None:
        validate_pdf_page_count(page_count, max_pages=max_pages)
    pages = tuple(
        PdfPage(
            text=str(page.get("text") or ""),
            width=float(page.get("width") or 0.0),
            height=float(page.get("height") or 0.0),
        )
        for page in result.get("pages") or ()
    )
    metadata = {str(key): str(value) for key, value in (result.get("metadata") or {}).items()}
    return SandboxedPdf(page_count=page_count, pages=pages, metadata=metadata)
