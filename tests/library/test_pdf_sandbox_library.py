"""Milestone 3a, PDF step: the library's PDF sandbox without the application.

These tests import only the library and the test support package. The application's
wrapper (environment limits, its error classes) is tested through
``tests/test_pdf_sandbox.py`` and ``tests/test_library_host_seams.py``.
"""

from __future__ import annotations

import ast
import ctypes
import io
import json
import logging
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pypdf
import pytest

from policyextract import errors
from policyextract.config import ExtractorConfig
from policyextract.pdf import sandbox
from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET, PdfProcessor
from policyextract.pdf.sandbox import (
    CHILD_ENV_KEYS,
    UNSAFE_PDF_MESSAGE,
    SandboxedPdf,
    child_environment,
    read_pdf,
    validate_page_count,
)
from tests.library.support.synthetic_pdf import build_text_pdf

CHILD = Path(sandbox.__file__).with_name("_sandbox_child.py")
LINES = ["DECLARATIONS PAGE", "Named Insured: Example Freight LLC", "Auto Liability 1,000,000"]


def _blank_pdf(pages: int) -> bytes:
    writer = pypdf.PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _encrypted_pdf() -> bytes:
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("secret")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _fake_child(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "fake_child.py"
    script.write_text("import json, os, sys, time\n" + textwrap.dedent(body), encoding="utf-8")
    return script


def _process_gone(pid: int) -> bool:
    if sys.platform == "win32":
        # os.kill(pid, 0) means TerminateProcess on Windows, so ask whether it runs.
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


# --- reading -----------------------------------------------------------------------


def test_library_reads_a_text_pdf_like_pypdf_in_process() -> None:
    pdf = build_text_pdf(LINES)
    expected = [page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages]

    document = read_pdf(pdf)

    assert document.page_count == 1
    assert [page.text for page in document.pages] == expected
    assert all(line in document.pages[0].text for line in LINES)

    processor = PdfProcessor(pdf)
    assert processor.get_page_count() == 1
    assert processor.early_page_text() == expected[0]
    assert len(processor.get_dimensions()) == 1


def test_processor_reads_through_its_override_point_once() -> None:
    given = SandboxedPdf(page_count=1, pages=(), metadata={})
    calls = []

    class HostProcessor(PdfProcessor):
        def _read_document(self) -> SandboxedPdf:
            calls.append(self.file_bytes)
            return given

    processor = HostProcessor(b"%PDF-host")
    assert processor.get_page_count() == 1
    assert processor.extract_text([0]) == ""
    assert processor.document is given
    assert calls == [b"%PDF-host"]
    assert EXTRACTED_TEXT_CHAR_BUDGET == sandbox.PAGE_TEXT_CHAR_BUDGET == 200_000


def test_processor_reads_with_the_limits_of_its_config(monkeypatch) -> None:
    # Milestone 4 (the Milestone 3b deferral): the default reader passes the config's
    # page cap, deadline and memory cap; without a config, the ExtractorConfig
    # defaults, which are read_pdf's own.
    from policyextract.pdf import ops

    reads = []
    given = SandboxedPdf(page_count=1, pages=(), metadata={})

    def fake_read_pdf(content, **kwargs):
        reads.append((content, kwargs))
        return given

    monkeypatch.setattr(ops, "read_pdf", fake_read_pdf)
    config = ExtractorConfig(
        max_pages=20, pdf_sandbox_timeout_seconds=45, pdf_sandbox_max_memory_mb=512
    )

    assert PdfProcessor(b"%PDF-default").document is given
    assert PdfProcessor(b"%PDF-config", config=config).document is given

    assert reads == [
        (
            b"%PDF-default",
            {
                "max_pages": 10,
                "page_char_budget": EXTRACTED_TEXT_CHAR_BUDGET,
                "timeout_seconds": 60,
                "max_memory_mb": 1024,
            },
        ),
        (
            b"%PDF-config",
            {
                "max_pages": 20,
                "page_char_budget": EXTRACTED_TEXT_CHAR_BUDGET,
                "timeout_seconds": 45,
                "max_memory_mb": 512,
            },
        ),
    ]


def test_processor_accepts_an_eleven_page_pdf_only_under_a_larger_page_cap() -> None:
    eleven = _blank_pdf(11)
    with pytest.raises(errors.PageLimitExceeded):
        PdfProcessor(eleven).get_page_count()
    assert PdfProcessor(eleven, config=ExtractorConfig(max_pages=20)).get_page_count() == 11


# --- errors ------------------------------------------------------------------------


def test_refusals_raise_library_errors_with_the_application_messages() -> None:
    with pytest.raises(errors.UnsupportedMediaError) as unparsed:
        read_pdf(b"%PDF-1.7 not really a pdf")
    assert type(unparsed.value) is errors.UnsupportedMediaError
    assert str(unparsed.value) == "The PDF could not be parsed."

    with pytest.raises(errors.UnsupportedMediaError) as encrypted:
        read_pdf(_encrypted_pdf())
    assert type(encrypted.value) is errors.UnsupportedMediaError
    assert str(encrypted.value) == "Encrypted PDFs are not accepted."

    with pytest.raises(errors.PageLimitExceeded) as too_long:
        read_pdf(_blank_pdf(11))
    assert str(too_long.value) == (
        "This PDF contains 11 pages. The maximum is 10 pages. Please upload the "
        "declarations and relevant coverage schedules, including any endorsements that "
        "change the limits."
    )
    # No cap: a verification lookup reads only the leading pages it asks for.
    head = read_pdf(_blank_pdf(11), max_pages=None, text_pages=2)
    assert head.page_count == 11
    assert len(head.pages) == 2
    assert read_pdf(_blank_pdf(3), max_pages=3).page_count == 3


def test_page_count_check_messages() -> None:
    with pytest.raises(errors.UnsupportedMediaError) as empty:
        validate_page_count(0)
    assert type(empty.value) is errors.UnsupportedMediaError
    assert str(empty.value) == "The PDF has no readable pages."
    with pytest.raises(errors.PageLimitExceeded, match=r"contains 3 pages\. The maximum is 2 "):
        validate_page_count(3, max_pages=2)
    validate_page_count(10)
    with pytest.raises(errors.PageLimitExceeded):
        validate_page_count(ExtractorConfig().max_pages + 1)


def test_deadline_overrun_is_unsafe_logs_sizes_only_and_leaves_no_child(
    tmp_path: Path, caplog
) -> None:
    pid_file = tmp_path / "child.pid"
    script = _fake_child(
        tmp_path,
        f"""
        open({str(pid_file)!r}, "w").write(str(os.getpid()))
        time.sleep(60)
        """,
    )
    pdf = build_text_pdf(LINES)

    started = time.monotonic()
    with caplog.at_level(logging.WARNING, logger="policyextract"):
        with pytest.raises(errors.UnsafePdfError) as refused:
            read_pdf(pdf, timeout_seconds=1, _child_script=script)

    assert time.monotonic() - started < 15
    assert type(refused.value) is errors.UnsafePdfError
    assert str(refused.value) == UNSAFE_PDF_MESSAGE
    assert refused.value.__cause__ is None and refused.value.__suppress_context__
    assert _process_gone(int(pid_file.read_text()))
    messages = [r.getMessage() for r in caplog.records if r.name == "policyextract"]
    assert len(messages) == 1
    assert messages[0].startswith(f"pdf.sandbox_refused reason=deadline byte_count={len(pdf)} ")
    assert messages[0].split()[-1].startswith("elapsed_ms=")


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("sys.stdout.write('not json')\n", "bad_output"),
        ("raise SystemExit(3)\n", "exit_3"),
        ("sys.stdout.write(json.dumps({'status': 'resource_limit'}))\n", "resource_limit"),
    ],
)
def test_crash_garbled_output_or_resource_limit_is_unsafe(
    tmp_path: Path, caplog, body: str, reason: str
) -> None:
    script = _fake_child(tmp_path, "sys.stdin.buffer.read()\n" + body)
    with caplog.at_level(logging.WARNING, logger="policyextract"):
        with pytest.raises(errors.UnsafePdfError):
            read_pdf(build_text_pdf(LINES), _child_script=script)
    messages = [r.getMessage() for r in caplog.records if r.name == "policyextract"]
    assert [message.split()[1] for message in messages] == [f"reason={reason}"]


# --- no environment, no secrets ------------------------------------------------------


def test_limits_and_child_environment_come_only_from_arguments(monkeypatch) -> None:
    monkeypatch.setenv("PDF_SANDBOX_TIMEOUT_SECONDS", "7")
    monkeypatch.setenv("PDF_SANDBOX_MAX_MEMORY_MB", "300")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-secret")
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        page = {"text": "x", "width": 1, "height": 1}
        stdout = json.dumps({"status": "ok", "page_count": 1, "pages": [page]})
        return subprocess.CompletedProcess(argv, 0, stdout=stdout.encode(), stderr=b"")

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)

    read_pdf(b"%PDF-default")
    read_pdf(
        b"%PDF-explicit",
        max_pages=None,
        text_pages=0,
        page_char_budget=50,
        timeout_seconds=90,
        max_memory_mb=2048,
        child_env={"PATH": "/usr/bin", "LANG": "C.UTF-8"},
    )

    (default_argv, default_kwargs), (explicit_argv, explicit_kwargs) = calls
    assert default_argv[:3] == [sys.executable, "-I", "-B"]
    assert default_argv[3] == str(CHILD)
    assert json.loads(default_argv[4]) == {
        "max_pages": 10,
        "text_pages": None,
        "page_chars": 200_000,
        "cpu_seconds": 60,
        "memory_bytes": 1024 * 1024 * 1024,
    }
    assert default_kwargs["timeout"] == 60
    assert default_kwargs["env"] == {"LANG": "C.UTF-8"}
    assert default_kwargs["input"] == b"%PDF-default"
    assert default_kwargs["capture_output"] is True
    assert default_kwargs["check"] is False
    assert json.loads(explicit_argv[4]) == {
        "max_pages": None,
        "text_pages": 0,
        "page_chars": 50,
        "cpu_seconds": 90,
        "memory_bytes": 2048 * 1024 * 1024,
    }
    assert explicit_kwargs["timeout"] == 90
    assert explicit_kwargs["env"] == {"PATH": "/usr/bin", "LANG": "C.UTF-8"}


def test_child_environment_keeps_only_what_an_interpreter_needs() -> None:
    source = {
        "PATH": "/usr/bin",
        "SYSTEMROOT": "C:\\Windows",
        "TMPDIR": "/tmp/x",
        "TEMP": "",
        "GEMINI_API_KEY": "gemini-test-secret",
        "DATABASE_URL": "postgresql://user:pw@db/app",
        "LANG": "tr_TR.UTF-8",
    }
    assert child_environment(source) == {
        "PATH": "/usr/bin",
        "SYSTEMROOT": "C:\\Windows",
        "TMPDIR": "/tmp/x",
        "LANG": "C.UTF-8",
    }
    assert CHILD_ENV_KEYS == ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")


def test_child_receives_no_secrets(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-secret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db/app")
    script = _fake_child(
        tmp_path,
        """
        sys.stdin.buffer.read()
        page = {"text": json.dumps(sorted(os.environ)), "width": 1, "height": 1}
        sys.stdout.write(json.dumps({"status": "ok", "page_count": 1, "pages": [page]}))
        """,
    )
    pdf = build_text_pdf(LINES)

    default_names = json.loads(read_pdf(pdf, _child_script=script).pages[0].text)
    host_env = child_environment({**os.environ, "EXTRA_SECRET": "x"})
    host_names = json.loads(read_pdf(pdf, child_env=host_env, _child_script=script).pages[0].text)

    for names in (default_names, host_names):
        assert "GEMINI_API_KEY" not in names
        assert "DATABASE_URL" not in names
        assert "EXTRA_SECRET" not in names
    # Windows may add its own process variables; nothing beyond the allowed names
    # and those comes from the parent.
    assert set(host_names) - {"LANG", *CHILD_ENV_KEYS} <= set(default_names)


# --- the child program ---------------------------------------------------------------


def test_child_imports_only_the_standard_library_and_pypdf() -> None:
    # The child runs under -I by file path: it cannot import its own package, and it
    # must not import library or application code.
    tree = ast.parse(CHILD.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in the child"
            imported.add((node.module or "").split(".")[0])
    third_party = imported - set(sys.stdlib_module_names) - {"__future__"}
    assert third_party == {"pypdf"}, sorted(third_party)


def test_child_starts_by_file_path_from_a_neutral_directory(tmp_path: Path) -> None:
    # A fresh isolated interpreter in an empty directory, with no PYTHONPATH and only
    # the variables the sandbox passes: what a worker running an installed wheel does.
    neutral = tmp_path / "neutral"
    neutral.mkdir()
    options = {
        "max_pages": 10,
        "text_pages": None,
        "page_chars": 200_000,
        "cpu_seconds": 30,
        "memory_bytes": 1024 * 1024 * 1024,
    }
    completed = subprocess.run(
        [sys.executable, "-I", "-B", str(CHILD), json.dumps(options)],
        input=build_text_pdf(LINES),
        capture_output=True,
        timeout=60,
        cwd=neutral,
        env=child_environment(os.environ),
        check=False,
    )

    assert completed.returncode == 0, completed.stderr.decode(errors="replace")[-2000:]
    result = json.loads(completed.stdout)
    assert result["status"] == "ok"
    assert result["page_count"] == 1
    assert all(line in result["pages"][0]["text"] for line in LINES)
    assert list(neutral.iterdir()) == []


def test_child_runs_when_loaded_by_file_path_under_isolation(tmp_path: Path) -> None:
    # tests/test_pdf_sandbox.py's CPU and memory tests (Linux only) load the child this
    # way inside an isolated interpreter and call _apply_limits; this runs the loading
    # and the call on every platform (on Windows _apply_limits sets nothing).
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('child', {str(CHILD)!r})\n"
        "child = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(child)\n"
        "child._apply_limits(0, 0)\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] == 'policyextract'))\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-B", str(probe)],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
        env=child_environment(os.environ),
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    assert completed.stdout.strip() == "[]"
