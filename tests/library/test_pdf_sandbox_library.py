"""Milestone 3a, PDF step: the library's PDF sandbox without the application.

These tests import only the library and the test support package. The application's
wrapper (environment limits, its error classes) is tested through
``tests/test_pdf_sandbox.py`` and ``tests/test_library_host_seams.py``.
"""

from __future__ import annotations

import ast
import copy
import ctypes
import importlib.util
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
from pypdf import _cmap
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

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
from policyextract.testing.synthetic_pdf import build_text_pdf

CHILD = Path(sandbox.__file__).with_name("_sandbox_child.py")
LINES = ["DECLARATIONS PAGE", "Named Insured: Example Freight LLC", "Auto Liability 1,000,000"]


def _blank_pdf(pages: int) -> bytes:
    writer = pypdf.PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _full_range_cmap(*, shift: int = 0) -> bytes:
    """A ``/ToUnicode`` map of all 65,536 two-byte codes, in 256 ``bfrange`` rows.

    ``shift`` changes the high byte of what each code reads as, so "A" (0x0041)
    reads U+0141 with ``shift=1``.
    """
    rows = [b"<%02X00> <%02XFF> <%02X00>\n" % (high, high, high ^ shift) for high in range(256)]
    blocks = [rows[start : start + 100] for start in range(0, 256, 100)]
    return b"".join(
        b"%d beginbfrange\n%sendbfrange\n" % (len(block), b"".join(block)) for block in blocks
    )


def _mapped_fonts_pdf(cmaps: list[bytes], *, pages: int) -> bytes:
    """``pages`` pages that share one composite font per entry of ``cmaps``.

    Each page shows one line per font, encoded as two-byte codes.
    """
    writer = pypdf.PdfWriter()
    fonts = DictionaryObject()
    for index, cmap in enumerate(cmaps):
        stream = DecodedStreamObject()
        stream.set_data(cmap)
        descendant = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/CIDFontType2"),
                NameObject("/BaseFont"): NameObject("/Synthetic"),
                NameObject("/DW"): NumberObject(500),
            }
        )
        fonts[NameObject(f"/F{index}")] = writer._add_object(
            DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type0"),
                    NameObject("/BaseFont"): NameObject("/Synthetic"),
                    NameObject("/Encoding"): NameObject("/Identity-H"),
                    NameObject("/ToUnicode"): writer._add_object(stream.flate_encode()),
                    NameObject("/DescendantFonts"): ArrayObject([writer._add_object(descendant)]),
                }
            )
        )
    for number in range(pages):
        page = writer.add_blank_page(width=612, height=792)
        content = DecodedStreamObject()
        content.set_data(
            b"\n".join(
                b"BT /F%d 10 Tf 40 %d Td <%s> Tj ET"
                % (
                    index,
                    750 - 14 * index,
                    f"PAGE {number} FONT {index}".encode("utf-16-be").hex().encode(),
                )
                for index in range(len(cmaps))
            )
        )
        page[NameObject("/Contents")] = writer._add_object(content)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _simple_font_pdf(*, pages: int) -> bytes:
    """Pages sharing a one-byte font whose map covers only code 0x41 ("A" reads "Z")."""
    writer = pypdf.PdfWriter()
    stream = DecodedStreamObject()
    stream.set_data(b"1 beginbfchar\n<41> <005A>\nendbfchar\n")
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
                NameObject("/ToUnicode"): writer._add_object(stream),
            }
        )
    )
    for _ in range(pages):
        page = writer.add_blank_page(width=612, height=792)
        content = DecodedStreamObject()
        content.set_data(b"BT /F0 10 Tf 40 750 Td (A LIMIT) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(content)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F0"): font})}
        )
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _in_process_text(pdf: bytes) -> list[str]:
    """What pypdf itself reads, without the child's character map cache."""
    return [page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages]


def _counting_child(tmp_path: Path, setup: str = "") -> tuple[Path, Path]:
    """The real child program, writing how often pypdf parsed a map to a file."""
    count_file = tmp_path / "parses"
    script = _fake_child(
        tmp_path,
        f"""
        import importlib.util
        from pypdf import _cmap
        parse, calls = _cmap._parse_to_unicode, []
        def counted(font):
            calls.append(1)
            return parse(font)
        _cmap._parse_to_unicode = counted
        spec = importlib.util.spec_from_file_location("child", {str(CHILD)!r})
        child = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(child)
        {setup}
        status = child.main()
        open({str(count_file)!r}, "w").write(str(len(calls)))
        sys.exit(status)
        """,
    )
    return script, count_file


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


def test_isolated_slice_recounts_written_pages_and_refuses_mismatches(tmp_path: Path) -> None:
    pdf = _blank_pdf(11)
    sliced, count = sandbox.slice_pdf(pdf, [1, 10])
    assert count == read_pdf(sliced).page_count == 2
    script = _fake_child(
        tmp_path,
        f"""
        import importlib.util, pypdf
        spec = importlib.util.spec_from_file_location("child", {str(CHILD)!r})
        child = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(child)
        pypdf.PdfWriter.add_page = lambda self, page: None
        sys.exit(child.main())
        """,
    )
    with pytest.raises(errors.UnsafePdfError):
        sandbox.slice_pdf(pdf, [1, 10], _child_script=script)


def test_a_large_character_map_is_parsed_once_for_the_whole_document(tmp_path: Path) -> None:
    # pypdf parses every font's /ToUnicode map again on every page. Four fonts on three
    # pages were 12 parses; two of the fonts have equal maps, so three are needed.
    plain = _full_range_cmap()
    cmaps = [plain, _full_range_cmap(shift=1), plain, _full_range_cmap(shift=2)]
    pdf = _mapped_fonts_pdf(cmaps, pages=3)
    expected = _in_process_text(pdf)
    script, count_file = _counting_child(tmp_path)

    document = read_pdf(pdf, _child_script=script)

    assert [page.text for page in document.pages] == expected
    assert count_file.read_text() == "3"
    # Fonts that map the same codes differently keep their own text.
    shifted = "".join(chr(ord(char) + 0x100) for char in "PAGE 2 FONT 1")
    assert expected[2].splitlines()[:3] == ["PAGE 2 FONT 0", shifted, "PAGE 2 FONT 2"]


def test_character_maps_past_the_cache_budget_are_parsed_again(tmp_path: Path) -> None:
    # The kept maps are bounded, so a PDF full of large maps reads as before instead of
    # running into the memory limit. One full map fits in this budget, two do not.
    pdf = _mapped_fonts_pdf([_full_range_cmap(), _full_range_cmap(shift=1)], pages=3)
    script, count_file = _counting_child(tmp_path, "child._CMAP_CACHE_BYTES = 20_000_000")

    document = read_pdf(pdf, _child_script=script)

    assert [page.text for page in document.pages] == _in_process_text(pdf)
    assert count_file.read_text() == "4"


@pytest.mark.parametrize(
    "pdf",
    [
        pytest.param(_simple_font_pdf(pages=3), id="simple-font"),
        pytest.param(_mapped_fonts_pdf([b""], pages=2), id="empty-map"),
        pytest.param(
            _mapped_fonts_pdf([b"1 beginbfrange\n<00> <zz> <0041>\nendbfrange"], pages=2),
            id="broken-map",
        ),
        pytest.param(
            # More mappings than pypdf accepts: the page has no text, on every page.
            _mapped_fonts_pdf([_full_range_cmap() * 2], pages=2),
            id="refused-map",
        ),
    ],
)
def test_cached_character_maps_do_not_change_the_text(pdf: bytes) -> None:
    expected = []
    for page in pypdf.PdfReader(io.BytesIO(pdf)).pages:
        try:
            expected.append(page.extract_text())
        except pypdf.errors.PyPdfError:
            expected.append("")

    assert [page.text for page in read_pdf(pdf).pages] == expected


def test_reading_a_page_does_not_change_the_character_map_pages_share(monkeypatch) -> None:
    # The child gives every page the same parsed map. If a pypdf version starts to edit
    # a font's map while it reads text, the maps must be copied again.
    parse = _cmap._parse_to_unicode
    parsed = []

    def recording(font):
        result = parse(font)
        parsed.append((result, copy.deepcopy(result)))
        return result

    monkeypatch.setattr(_cmap, "_parse_to_unicode", recording)
    _in_process_text(_mapped_fonts_pdf([_full_range_cmap()], pages=1))
    _in_process_text(_simple_font_pdf(pages=1))

    assert len(parsed) == 2
    assert all(result == before for result, before in parsed)


def test_a_changed_pypdf_is_read_without_the_character_map_cache(monkeypatch) -> None:
    # The cache wraps a private pypdf function. A version that changes or drops it must
    # still be read: what the function returns passes through, and nothing is installed
    # when it is gone. monkeypatch puts pypdf's own function back.
    spec = importlib.util.spec_from_file_location("sandbox_child_under_test", CHILD)
    child = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(child)
    stream = DecodedStreamObject()
    stream.set_data(b"1 beginbfchar\n<41> <005A>\nendbfchar\n")
    font = DictionaryObject({NameObject("/ToUnicode"): stream})

    calls = []

    def changed(*args, **kwargs):
        calls.append((args, kwargs))
        return "another result"

    monkeypatch.setattr(_cmap, "_parse_to_unicode", changed)
    child._parse_character_maps_once()
    assert _cmap._parse_to_unicode is not changed
    assert _cmap._parse_to_unicode(font) == "another result"
    assert _cmap._parse_to_unicode(font, 1, option=2) == "another result"
    assert _cmap._parse_to_unicode(ft=font) == "another result"
    assert calls == [((font,), {}), ((font, 1), {"option": 2}), ((), {"ft": font})]

    monkeypatch.delattr(_cmap, "_parse_to_unicode")
    child._parse_character_maps_once()
    assert not hasattr(_cmap, "_parse_to_unicode")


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
                "max_pages": 50,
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


def test_processor_accepts_an_over_cap_pdf_only_under_a_larger_page_cap() -> None:
    over_default = _blank_pdf(51)
    with pytest.raises(errors.PageLimitExceeded):
        PdfProcessor(over_default).get_page_count()
    assert PdfProcessor(over_default, config=ExtractorConfig(max_pages=60)).get_page_count() == 51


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
        read_pdf(_blank_pdf(51))
    assert str(too_long.value) == (
        "This PDF contains 51 pages. The maximum is 50 pages. Please upload the "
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
        "max_pages": 50,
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
