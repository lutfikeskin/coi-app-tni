"""The PDF sandbox: one child-process read with a deadline and resource limits."""

from __future__ import annotations

import ctypes
import io
import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pymupdf
import pypdf
import pytest

from core.application.errors import UnsupportedMediaError
from core.platform import pdf_sandbox
from core.platform.pdf_sandbox import PdfSandboxLimits, UnsafePdfError, read_pdf
from modules.extraction.pdf_ops import PdfProcessor
from policyextract.pdf import sandbox as library_sandbox
from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET
from policyextract.pdf.sandbox import UNSAFE_PDF_MESSAGE, PdfPage, SandboxedPdf

# The child program moved into the library (Milestone 3a of the extraction library
# ExecPlan); the shim starts the same file.
REAL_CHILD = Path(library_sandbox.__file__).with_name("_sandbox_child.py")


def _text_pdf(pages: list[str], *, width: float = 612, height: float = 792) -> bytes:
    document = pymupdf.open()
    for text in pages:
        page = document.new_page(width=width, height=height)
        page.insert_text((72, 72), text)
    return document.tobytes()


def _fake_child(tmp_path: Path, monkeypatch, body: str) -> Path:
    """Swap the child script for ``body``; options arrive in ``sys.argv[1]``."""
    script = tmp_path / "fake_child.py"
    script.write_text(
        "import importlib.util, json, os, sys, time\n"
        f"REAL_CHILD = {str(REAL_CHILD)!r}\n" + textwrap.dedent(body),
        encoding="utf-8",
    )
    monkeypatch.setattr(pdf_sandbox, "_CHILD_SCRIPT", script)
    return script


def _process_gone(pid: int) -> bool:
    if sys.platform == "win32":
        # os.kill(pid, 0) means TerminateProcess on Windows, and a pid that is gone
        # raises WinError 87, so ask whether the process is still running instead.
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return True
        try:
            exit_code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return exit_code.value != 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:  # pragma: no cover - the pid was reused by another user
        return True
    return False


def test_normal_pdf_reads_the_same_text_and_sizes_as_in_process():
    pdf = _text_pdf(
        [
            "DECLARATIONS PAGE\nPolicy Number: ABC-12345\nNamed Insured: Acme Freight LLC",
            "Auto Liability $1,000,000 CSL\nPhysical Damage Deductible $2,500",
            "Endorsements\nAdditional Insured - Blanket",
        ],
        width=595,
        height=842,
    )
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    expected = [page.extract_text() for page in reader.pages]

    document = read_pdf(pdf)

    assert document.page_count == 3
    assert [page.text for page in document.pages] == expected
    assert "ABC-12345" in document.pages[0].text
    assert [(page.width, page.height) for page in document.pages] == [(595.0, 842.0)] * 3

    # The pipeline's processor gives the same answers it gave from pypdf.
    processor = PdfProcessor(pdf)
    assert processor.get_page_count() == 3
    assert processor.extract_text([0, 1]) == "\n\n".join(expected[:2])
    assert processor.extract_text([2, 9]) == expected[2]
    assert processor.early_page_text() == "\n\n".join(expected[:2])
    assert processor.get_dimensions() == [{"width": 595.0, "height": 842.0}] * 3
    assert processor.layout_fingerprint() == PdfProcessor(pdf).layout_fingerprint()


def test_processor_reads_once_and_uses_a_document_it_is_given(monkeypatch):
    calls: list[bytes] = []
    real_read = pdf_sandbox.read_pdf

    def counting_read(content, **kwargs):
        calls.append(content)
        return real_read(content, **kwargs)

    monkeypatch.setattr("modules.extraction.pdf_ops.read_pdf", counting_read)
    pdf = _text_pdf(["Page one", "Page two"])
    processor = PdfProcessor(pdf)
    processor.get_page_count()
    processor.extract_text([0])
    processor.extract_text([1])
    processor.get_dimensions()
    assert len(calls) == 1

    given = SandboxedPdf(
        page_count=3,
        pages=tuple(PdfPage("x" * 150_000, 612.0, 792.0) for _ in range(3)),
        metadata={},
    )
    text = PdfProcessor(b"", document=given).extract_text([0, 1, 2])
    assert len(calls) == 1
    # The character budget still holds across the pages of one call.
    assert len(text) <= EXTRACTED_TEXT_CHAR_BUDGET
    assert text.startswith("x" * 150_000 + "\n\n")


def test_host_slice_maps_child_failure_to_unsafe_pdf(tmp_path, monkeypatch):
    pdf = _text_pdf(["first", "second"])
    processor = PdfProcessor(pdf, document=read_pdf(pdf))
    _fake_child(tmp_path, monkeypatch, "sys.exit(3)")
    with pytest.raises(UnsafePdfError, match="could not be read safely"):
        processor.create_slice([1], strict=True)


def test_unreadable_encrypted_and_long_pdfs_are_refused_as_before():
    with pytest.raises(UnsupportedMediaError, match="could not be parsed") as unparsed:
        read_pdf(b"%PDF-1.7 not really a pdf")
    assert not isinstance(unparsed.value, UnsafePdfError)

    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("secret")
    encrypted = io.BytesIO()
    writer.write(encrypted)
    with pytest.raises(UnsupportedMediaError, match="Encrypted PDFs are not accepted."):
        read_pdf(encrypted.getvalue())

    long_pdf = _text_pdf([f"Page {index}" for index in range(51)])
    with pytest.raises(UnsupportedMediaError, match="contains 51 pages. The maximum is 50"):
        read_pdf(long_pdf)
    # Without a page cap (a verification lookup), only the leading pages are read.
    head = read_pdf(long_pdf, max_pages=None, text_pages=2)
    assert head.page_count == 51
    assert [page.text.strip() for page in head.pages] == ["Page 0", "Page 1"]


def test_deadline_overrun_raises_the_clean_error_and_leaves_no_child(tmp_path, monkeypatch):
    pid_file = tmp_path / "child.pid"
    _fake_child(
        tmp_path,
        monkeypatch,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(60)
        """,
    )

    started = time.monotonic()
    with pytest.raises(UnsafePdfError) as refused:
        read_pdf(_text_pdf(["slow"]), limits=PdfSandboxLimits(timeout_seconds=1))

    assert time.monotonic() - started < 15
    assert str(refused.value) == UNSAFE_PDF_MESSAGE
    assert str(refused.value).startswith("This PDF could not be read safely.")
    # A worker reports it as a refused upload, like any unreadable PDF.
    assert isinstance(refused.value, UnsupportedMediaError)
    assert _process_gone(int(pid_file.read_text()))


@pytest.mark.skipif(sys.platform == "win32", reason="no resource limits on Windows")
def test_cpu_limit_stops_a_reader_that_spins(tmp_path, monkeypatch):
    _fake_child(
        tmp_path,
        monkeypatch,
        """
        spec = importlib.util.spec_from_file_location("child", REAL_CHILD)
        child = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(child)
        child._apply_limits(1, 0)
        while True:
            pass
        """,
    )

    started = time.monotonic()
    with pytest.raises(UnsafePdfError):
        read_pdf(_text_pdf(["spin"]), limits=PdfSandboxLimits(timeout_seconds=60))
    # SIGXCPU after one CPU second, long before the 60 s deadline.
    assert time.monotonic() - started < 30


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="RLIMIT_AS is Linux-only")
def test_memory_limit_stops_a_reader_that_balloons(tmp_path, monkeypatch):
    _fake_child(
        tmp_path,
        monkeypatch,
        """
        spec = importlib.util.spec_from_file_location("child", REAL_CHILD)
        child = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(child)
        child._apply_limits(0, 256 * 1024 * 1024)
        blob = bytearray(2 * 1024 * 1024 * 1024)
        """,
    )

    with pytest.raises(UnsafePdfError):
        read_pdf(_text_pdf(["big"]), limits=PdfSandboxLimits(timeout_seconds=30))


def test_crash_or_garbled_output_is_refused_as_unsafe(tmp_path, monkeypatch):
    _fake_child(tmp_path, monkeypatch, "sys.stdout.write('not json')\n")
    with pytest.raises(UnsafePdfError):
        read_pdf(_text_pdf(["x"]))
    _fake_child(tmp_path, monkeypatch, "raise SystemExit(3)\n")
    with pytest.raises(UnsafePdfError):
        read_pdf(_text_pdf(["x"]))


def test_child_inherits_no_application_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-secret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db/app")
    _fake_child(
        tmp_path,
        monkeypatch,
        """
        sys.stdin.buffer.read()
        page = {"text": json.dumps(sorted(os.environ)), "width": 1, "height": 1}
        sys.stdout.write(json.dumps({"status": "ok", "page_count": 1, "pages": [page]}))
        """,
    )

    names = json.loads(read_pdf(_text_pdf(["x"])).pages[0].text)

    assert "GEMINI_API_KEY" not in names
    assert "DATABASE_URL" not in names


def test_limits_come_from_the_environment_within_bounds():
    assert PdfSandboxLimits.from_env({}) == PdfSandboxLimits(60, 1024)
    assert PdfSandboxLimits.from_env(
        {"PDF_SANDBOX_TIMEOUT_SECONDS": "90", "PDF_SANDBOX_MAX_MEMORY_MB": "2048"}
    ) == PdfSandboxLimits(90, 2048)
    assert PdfSandboxLimits.from_env(
        {"PDF_SANDBOX_TIMEOUT_SECONDS": "1", "PDF_SANDBOX_MAX_MEMORY_MB": "99999"}
    ) == PdfSandboxLimits(5, 16_384)
    assert PdfSandboxLimits.from_env(
        {"PDF_SANDBOX_TIMEOUT_SECONDS": "soon", "PDF_SANDBOX_MAX_MEMORY_MB": ""}
    ) == PdfSandboxLimits(60, 1024)


def test_pipeline_reports_an_unsafe_pdf_as_a_failed_extraction(monkeypatch):
    from unittest.mock import MagicMock

    from modules.extraction.pipeline import ExtractionPipeline

    def refuse(content, **kwargs):
        raise UnsafePdfError(UNSAFE_PDF_MESSAGE)

    monkeypatch.setattr("modules.extraction.pdf_ops.read_pdf", refuse)
    provider = MagicMock()
    pipeline = ExtractionPipeline(MagicMock(), provider=provider, usage_service=MagicMock())

    data, usage, error = pipeline.run(_text_pdf(["x"]))

    assert data is None
    assert usage == {"source": "error", "cost": 0}
    assert error == UNSAFE_PDF_MESSAGE
    provider.assert_not_called()
    assert provider.method_calls == []
