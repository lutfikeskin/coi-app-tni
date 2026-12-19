"""Read untrusted PDFs in a child process with a deadline and resource limits.

pypdf runs in this process's memory and CPU. A compressed or crafted PDF can
make one page's text decode for minutes or grow without bound, tying up an
extraction worker (or, inline, the web process). :func:`read_pdf` parses the
document once, in ``_sandbox_child.py``, and returns plain data: page count,
per-page text and size, and bounded metadata.

The child is started with ``subprocess`` (``sys.executable -I -B`` and the
child's file path), not ``multiprocessing``: Celery prefork workers are daemonic
and may not have multiprocessing children, and a fresh interpreter shares no
host state. It is started by file path rather than ``-m``, because ``-I``
ignores ``PYTHONPATH`` and the working directory, so a module name resolves only
when the package is installed; a path works from a source checkout and from an
installed wheel alike. On timeout ``subprocess.run`` kills and reaps the child.

Limits are arguments; the library reads no environment variables. The host
passes them (the application reads ``PDF_SANDBOX_TIMEOUT_SECONDS`` and
``PDF_SANDBOX_MAX_MEMORY_MB`` in ``core/platform/pdf_sandbox.py``):

- ``timeout_seconds`` (default 60): wall-clock deadline everywhere, and the
  child's ``RLIMIT_CPU`` where the ``resource`` module exists.
- ``max_memory_mb`` (default 1024): the child's ``RLIMIT_AS``, on Linux only
  (macOS ignores it; Windows has no ``resource``).
- ``child_env``: the child's whole environment. :func:`child_environment` picks
  the few variables an interpreter needs from a mapping the host supplies; with
  ``None`` the child gets only ``LANG``. The child never gets secrets.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from policyextract._logging import logger
from policyextract.config import ExtractorConfig
from policyextract.errors import PageLimitExceeded, UnsafePdfError, UnsupportedMediaError

__all__ = [
    "CHILD_ENV_KEYS",
    "PAGE_TEXT_CHAR_BUDGET",
    "UNSAFE_PDF_MESSAGE",
    "PdfPage",
    "SandboxedPdf",
    "child_environment",
    "read_pdf",
    "validate_page_count",
]

_DEFAULTS = ExtractorConfig()
# Characters kept per page. Real policy pages are a few thousand characters.
PAGE_TEXT_CHAR_BUDGET = 200_000
UNSAFE_PDF_MESSAGE = (
    "This PDF could not be read safely. It may be damaged or built in an unusual way; "
    "save or print it to a new PDF and upload that copy."
)
_CHILD_SCRIPT = Path(__file__).with_name("_sandbox_child.py")
# The child gets no secrets: only what an interpreter needs to start.
CHILD_ENV_KEYS = ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")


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


def child_environment(source: Mapping[str, str]) -> dict[str, str]:
    """The child's environment: ``CHILD_ENV_KEYS`` from ``source``, plus ``LANG``."""
    env = {key: source[key] for key in CHILD_ENV_KEYS if source.get(key)}
    env["LANG"] = "C.UTF-8"
    return env


def validate_page_count(page_count: int, *, max_pages: int = _DEFAULTS.max_pages) -> None:
    """Refuse a PDF with no pages or more than ``max_pages`` pages."""
    if page_count < 1:
        raise UnsupportedMediaError("The PDF has no readable pages.")
    if page_count > max_pages:
        raise PageLimitExceeded(
            f"This PDF contains {page_count} pages. The maximum is {max_pages} pages. "
            "Please upload the declarations and relevant coverage schedules, including "
            "any endorsements that change the limits."
        )


def _refuse(reason: str, *, byte_count: int, started: float) -> UnsafePdfError:
    # Sizes and timings only: never content, filenames or reader output.
    logger.warning(
        "pdf.sandbox_refused reason=%s byte_count=%s elapsed_ms=%s",
        reason,
        byte_count,
        round((time.monotonic() - started) * 1000),
    )
    return UnsafePdfError(UNSAFE_PDF_MESSAGE)


def read_pdf(
    content: bytes,
    *,
    max_pages: int | None = _DEFAULTS.max_pages,
    text_pages: int | None = None,
    page_char_budget: int = PAGE_TEXT_CHAR_BUDGET,
    timeout_seconds: int = _DEFAULTS.pdf_sandbox_timeout_seconds,
    max_memory_mb: int = _DEFAULTS.pdf_sandbox_max_memory_mb,
    child_env: Mapping[str, str] | None = None,
    _child_script: Path | None = None,
) -> SandboxedPdf:
    """Validate and read ``content`` in the sandbox.

    ``max_pages`` refuses longer documents before any page text is decoded
    (``None`` accepts any count, as a verification lookup would); ``text_pages``
    reads only the leading pages. Raises :class:`UnsupportedMediaError` for an
    unparseable, encrypted or empty PDF, :class:`PageLimitExceeded` for an
    over-long one, and :class:`UnsafePdfError` when the reader overran its
    deadline or limits. Failing to start the child at all is the server's
    problem, not the PDF's, and raises ``OSError``.

    ``_child_script`` replaces the child program; it exists for the host's tests.
    """
    payload = bytes(content)
    options = {
        "max_pages": max_pages,
        "text_pages": text_pages,
        "page_chars": int(page_char_budget),
        "cpu_seconds": timeout_seconds,
        "memory_bytes": max_memory_mb * 1024 * 1024,
    }
    script = _child_script if _child_script is not None else _CHILD_SCRIPT
    env = dict(child_env) if child_env is not None else child_environment({})
    started = time.monotonic()
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-B", str(script), json.dumps(options)],
            input=payload,
            capture_output=True,
            timeout=timeout_seconds,
            env=env,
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
        validate_page_count(page_count, max_pages=max_pages)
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
