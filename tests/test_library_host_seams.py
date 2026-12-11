"""The application's side of the Milestone 3a library seams.

The app's ``UnsupportedMediaError`` is also the library's, the app builds an
``ExtractorConfig`` from its environment, the ``policyextract`` logger reaches the
loguru sinks, and the telemetry key reader feeds the library's ``private_hash``.
"""

from __future__ import annotations

import logging

import pytest

from core.application.errors import ApplicationError, FieldError, UnsupportedMediaError
from core.logger import install_library_log_bridge, logger
from core.platform.pdf_sandbox import UnsafePdfError
from policyextract import errors as library_errors
from policyextract._redaction import error_summary
from policyextract.config import ExtractorConfig

# --- errors -------------------------------------------------------------------------


def test_app_unsupported_media_error_is_the_library_error() -> None:
    assert UnsupportedMediaError.__mro__ == (
        UnsupportedMediaError,
        ApplicationError,
        library_errors.UnsupportedMediaError,
        library_errors.ExtractionError,
        Exception,
        BaseException,
        object,
    )
    assert issubclass(UnsafePdfError, library_errors.UnsupportedMediaError)


def test_app_unsupported_media_error_keeps_its_application_fields() -> None:
    plain = UnsupportedMediaError("Encrypted PDFs are not accepted.")
    assert str(plain) == "Encrypted PDFs are not accepted."
    assert plain.args == ("Encrypted PDFs are not accepted.",)
    assert plain.detail == "Encrypted PDFs are not accepted."
    assert plain.error_code == "upload.unsupported_media"
    assert plain.field_errors == ()

    field = FieldError("file", "Upload a PDF.")
    detailed = UnsupportedMediaError("x", error_code="custom.code", field_errors=[field])
    assert detailed.error_code == "custom.code"
    assert detailed.field_errors == (field,)

    unsafe = UnsafePdfError("unsafe")
    assert unsafe.error_code == "upload.unsafe_pdf"
    assert type(unsafe).__name__ == "UnsafePdfError"


@pytest.mark.parametrize("raised", [UnsupportedMediaError("bad"), UnsafePdfError("unsafe")])
def test_library_except_clauses_catch_application_errors(raised: Exception) -> None:
    with pytest.raises(library_errors.UnsupportedMediaError) as caught:
        raise raised
    assert caught.value is raised
    with pytest.raises(library_errors.ExtractionError):
        raise raised


def test_library_errors_are_not_application_errors() -> None:
    # The HTTP handler and the job runner catch the application classes only, so a
    # library error must be translated before it reaches them (Milestone 3a, PDF step).
    assert not issubclass(library_errors.UnsupportedMediaError, ApplicationError)
    assert not issubclass(library_errors.UnsafePdfError, UnsupportedMediaError)


def test_error_summary_and_http_status_are_unchanged() -> None:
    from web.errors import _application_status

    assert error_summary(UnsupportedMediaError("bad")) == "UnsupportedMediaError"
    assert error_summary(UnsafePdfError("unsafe")) == "UnsafePdfError"
    assert _application_status(UnsupportedMediaError("bad")) == 415
    assert _application_status(UnsafePdfError("unsafe")) == 415


# --- configuration -----------------------------------------------------------------


def test_library_config_defaults_match_the_application_constants() -> None:
    from core.application.pdf_upload import DEFAULT_MAX_PDF_BYTES, DEFAULT_MAX_PDF_PAGES
    from core.constants import GEMINI_MAX_OUTPUT_TOKENS
    from core.platform.config import DEFAULT_GEMINI_REQUEST_TIMEOUT_SECONDS
    from core.platform.pdf_sandbox import DEFAULT_MAX_MEMORY_MB, DEFAULT_TIMEOUT_SECONDS

    defaults = ExtractorConfig()
    assert defaults.max_pages == DEFAULT_MAX_PDF_PAGES
    assert defaults.max_file_bytes == DEFAULT_MAX_PDF_BYTES
    assert defaults.pdf_sandbox_timeout_seconds == DEFAULT_TIMEOUT_SECONDS
    assert defaults.pdf_sandbox_max_memory_mb == DEFAULT_MAX_MEMORY_MB
    assert defaults.request_timeout_seconds == DEFAULT_GEMINI_REQUEST_TIMEOUT_SECONDS
    assert defaults.max_output_tokens == GEMINI_MAX_OUTPUT_TOKENS


def test_app_config_without_settings_is_the_default_plus_the_soft_time_limit() -> None:
    from modules.extraction import pipeline
    from modules.extraction.host_config import app_extractor_config

    config = app_extractor_config({})
    assert config == ExtractorConfig(reraise=(pipeline.SoftTimeLimitExceeded,))
    assert config.reraise[0] is pipeline.SoftTimeLimitExceeded


def test_app_config_reads_the_environment_with_the_existing_bounds() -> None:
    from modules.extraction.host_config import app_extractor_config

    config = app_extractor_config(
        {
            "PDF_SANDBOX_TIMEOUT_SECONDS": "90",
            "PDF_SANDBOX_MAX_MEMORY_MB": "2048",
            "GEMINI_REQUEST_TIMEOUT_SECONDS": "45",
        }
    )
    assert config.pdf_sandbox_timeout_seconds == 90
    assert config.pdf_sandbox_max_memory_mb == 2048
    assert config.request_timeout_seconds == 45

    clamped = app_extractor_config(
        {
            "PDF_SANDBOX_TIMEOUT_SECONDS": "1",
            "PDF_SANDBOX_MAX_MEMORY_MB": "999999",
            "GEMINI_REQUEST_TIMEOUT_SECONDS": "100000",
        }
    )
    assert clamped.pdf_sandbox_timeout_seconds == 5
    assert clamped.pdf_sandbox_max_memory_mb == 16_384
    assert clamped.request_timeout_seconds == 600


def test_app_config_reads_the_process_environment_by_default(monkeypatch) -> None:
    from modules.extraction.host_config import app_extractor_config

    monkeypatch.setenv("PDF_SANDBOX_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("GEMINI_REQUEST_TIMEOUT_SECONDS", "15")
    config = app_extractor_config()
    assert config.pdf_sandbox_timeout_seconds == 30
    assert config.request_timeout_seconds == 15


# --- logging bridge ----------------------------------------------------------------


@pytest.fixture
def loguru_lines():
    lines: list[str] = []
    sink_id = logger.add(
        lines.append,
        level="DEBUG",
        format="{level}|{name}|{function}|{message}",
        colorize=False,
    )
    try:
        yield lines
    finally:
        logger.remove(sink_id)


def _bridges() -> list[logging.Handler]:
    return [
        handler
        for handler in logging.getLogger("policyextract").handlers
        if handler.get_name() == "core.logger.policyextract_bridge"
    ]


def test_library_logger_is_bridged_once_without_propagation() -> None:
    library_logger = logging.getLogger("policyextract")
    assert len(_bridges()) == 1
    assert library_logger.level == logging.DEBUG
    assert library_logger.propagate is False

    install_library_log_bridge()
    install_library_log_bridge()
    assert len(_bridges()) == 1


def test_library_debug_line_reaches_loguru_with_the_library_caller(loguru_lines) -> None:
    from policyextract.ontology.normalization import enrich_coverage_from_registry

    enrich_coverage_from_registry({"coverage_code": "NOT_A_REGISTRY_CODE"})

    assert loguru_lines == [
        "DEBUG|policyextract.ontology.normalization|enrich_coverage_from_registry|"
        "coverage_normalization: unknown coverage_code=NOT_A_REGISTRY_CODE\n"
    ]


def test_bridge_keeps_levels_arguments_braces_and_exceptions(loguru_lines) -> None:
    library_logger = logging.getLogger("policyextract.probe")

    library_logger.info("value %s {kept}", 7)
    library_logger.log(25, "custom level")
    try:
        raise ValueError("synthetic")
    except ValueError:
        library_logger.exception("failed")

    function = "test_bridge_keeps_levels_arguments_braces_and_exceptions"
    assert loguru_lines[0] == f"INFO|{__name__}|{function}|value 7 {{kept}}\n"
    assert loguru_lines[1] == f"Level 25|{__name__}|{function}|custom level\n"
    assert loguru_lines[2].startswith(f"ERROR|{__name__}|{function}|failed\n")
    assert "ValueError: synthetic" in loguru_lines[2]
    assert len(loguru_lines) == 3


_LOG_EVENT_CASES = (
    {"event_name": "llm_usage", "correlation_id": "corr-1", "status": "success"},
    {
        "event_name": "llm_budget_blocked",
        "level": "warning",
        "correlation_id": "corr-2",
        "status": "budget_blocked",
        "metadata": {"model": "model-a", "request_type": "classification", "budget": 2.5},
        "message": "STOPS: API Daily Quota Exceeded ($2.5). Processing halted to prevent billing.",
    },
    {
        "event_name": "llm_failed",
        "level": "ERROR",
        "duration_ms": 0,
        "metadata": {
            "error": "ProviderError 400",
            "policy_number": "SYN-12345",
            "vin": "1HGCM82633A004352",
            "nested": {"insured_name": "Example Name", "count": 3},
        },
        "message": "Policy A1234 failed {braces} 100%",
    },
    {"event_name": "llm_retry", "level": "no_such_level", "status": "retrying"},
)


@pytest.mark.parametrize("case", _LOG_EVENT_CASES, ids=lambda case: case["event_name"])
def test_library_log_event_matches_the_application_log_event(case) -> None:
    # Milestone 3c: the Gemini provider logs its llm_* events through the library copy
    # of core.telemetry.log_event; through the bridge both give the same line.
    from core.telemetry import log_event as app_log_event
    from policyextract._logging import log_event as library_log_event

    lines: list[str] = []
    sink_id = logger.add(lines.append, level="DEBUG", format="{level}|{message}", colorize=False)
    try:
        install_library_log_bridge()
        kwargs = {key: value for key, value in case.items() if key != "event_name"}
        app_payload = app_log_event(case["event_name"], **kwargs)
        library_payload = library_log_event(case["event_name"], **kwargs)
    finally:
        logger.remove(sink_id)

    assert library_payload == app_payload
    assert len(lines) == 2
    assert lines[0] == lines[1]


def test_library_log_event_redacts_identifiers_in_the_message_like_the_application() -> None:
    # The cases above carry identifiers only in metadata; this message carries a
    # synthetic policy number and VIN, which both copies must mask the same way.
    from core.telemetry import log_event as app_log_event
    from policyextract._logging import log_event as library_log_event

    message = "policy number SYN-12345 for VIN 1HGCM82633A004352 failed"
    lines: list[str] = []
    sink_id = logger.add(lines.append, level="DEBUG", format="{level}|{message}", colorize=False)
    try:
        install_library_log_bridge()
        app_payload = app_log_event("llm_failed", level="error", message=message)
        library_payload = library_log_event("llm_failed", level="error", message=message)
    finally:
        logger.remove(sink_id)

    assert library_payload == app_payload
    assert library_payload["message"] == "policy number [ID] for VIN [VIN] failed"
    assert len(lines) == 2
    assert lines[0] == lines[1]
    for raw in ("SYN-12345", "1HGCM82633A004352"):
        assert raw not in lines[1]


# --- redaction key ------------------------------------------------------------------


def test_telemetry_installs_the_salt_reader_for_the_library(monkeypatch) -> None:
    import hashlib
    import hmac

    from core import telemetry
    from policyextract import _redaction

    assert _redaction._hash_key_source is telemetry.telemetry_hash_key
    monkeypatch.setenv("TELEMETRY_HASH_SALT", "salt-one")
    expected = hmac.new(b"salt-one", b"POL-12345", hashlib.sha256).hexdigest()[:16]
    assert _redaction.private_hash("POL-12345") == expected
    monkeypatch.delenv("TELEMETRY_HASH_SALT")
    expected = hmac.new(b"", b"POL-12345", hashlib.sha256).hexdigest()[:16]
    assert _redaction.private_hash("POL-12345") == expected


def test_caplog_still_sees_library_records_after_the_bridge(caplog) -> None:
    # The bridge stops propagation to the root logger; pytest's caplog must still see
    # library records, as the unchanged Milestone 2 pin in test_moved_knowledge relies on.
    # caplog.at_level(logger=...) only sets levels. The capture works because pytest's
    # catching_logs attaches its handler to every logger that is non-propagating when a
    # test phase starts, so the bridge must be installed before the phase (this module
    # imports core.logger at collection); a bridge first installed mid-phase is missed.
    from policyextract.ontology.normalization import enrich_coverage_from_registry

    assert len(_bridges()) == 1
    assert caplog.handler in logging.getLogger("policyextract").handlers
    with caplog.at_level(logging.DEBUG, logger="policyextract"):
        enrich_coverage_from_registry({"coverage_code": "NOT_A_REGISTRY_CODE"})
    messages = [r.getMessage() for r in caplog.records if r.name == "policyextract"]
    assert messages == ["coverage_normalization: unknown coverage_code=NOT_A_REGISTRY_CODE"]


def test_installing_the_bridge_again_turns_a_disabled_library_logger_back_on() -> None:
    library_logger = logging.getLogger("policyextract")
    library_logger.disabled = True
    try:
        install_library_log_bridge()
        assert library_logger.disabled is False
        assert len(_bridges()) == 1
    finally:
        library_logger.disabled = False


# Runs Alembic's env.py (its fileConfig of alembic.ini) after core.logger, as the
# Postgres tests do in-process, then logs a library warning. It runs in a child so the
# logging configuration of this pytest process is left alone.
_ALEMBIC_LOGGING_PROBE = """
import logging
from alembic import command
from alembic.config import Config
from core.logger import logger
lines = []
logger.add(lines.append, level="DEBUG", format="{level}|{message}", colorize=False)
command.current(Config("alembic.ini"))
logging.getLogger("policyextract").warning("pdf.sandbox_refused reason=probe")
print(logging.getLogger("policyextract").disabled)
print([line for line in lines if "pdf.sandbox_refused" in line])
"""


def test_library_warning_still_reaches_loguru_after_alembic_configures_logging(
    tmp_path,
) -> None:
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = dict(os.environ)
    env.pop("DATABASE_URL", None)
    env["SQLITE_DB_PATH"] = str(tmp_path / "alembic_logging_probe.db")
    result = subprocess.run(
        [sys.executable, "-c", _ALEMBIC_LOGGING_PROBE],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    disabled, lines = result.stdout.strip().splitlines()[-2:]
    assert disabled == "False"
    assert lines == "['WARNING|pdf.sandbox_refused reason=probe\\n']"


# The library's default key is empty, so a process that hashes without core.telemetry
# would lose the deployment salt. Every app process that boots must install the reader.
_KEY_SOURCE_PROBE = (
    "import importlib, sys; importlib.import_module(sys.argv[1]); "
    "from policyextract import _redaction; source = _redaction._hash_key_source; "
    "print(source.__module__, source.__qualname__)"
)


@pytest.mark.parametrize("entry_point", ["web.app", "worker.celery_app", "worker.tasks"])
def test_app_entry_points_install_the_salt_reader(entry_point: str) -> None:
    import subprocess
    import sys
    from pathlib import Path

    result = subprocess.run(
        [sys.executable, "-c", _KEY_SOURCE_PROBE, entry_point],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert result.stdout.strip().splitlines()[-1] == "core.telemetry telemetry_hash_key"


def test_every_module_that_hashes_through_the_library_redaction_imports_core_telemetry() -> None:
    # The library's hash key is empty until core.telemetry installs the salt reader, so a
    # module that takes a keyed hash or redacts values must import core.telemetry too.
    # error_summary takes no hash, so it is exempt.
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    keyed = {"private_hash", "short_hash", "redact_payload", "redact_value"}
    importers = {}
    for package in ("core", "modules", "web", "worker", "integrations", "utils", "scripts"):
        for path in sorted((root / package).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            uses_redaction = False
            imports_telemetry = False
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "policyextract._redaction":
                    uses_redaction |= bool({alias.name for alias in node.names} & keyed)
                elif isinstance(node, ast.ImportFrom) and node.module in {"core.telemetry", "core"}:
                    imports_telemetry |= node.module == "core.telemetry" or any(
                        alias.name == "telemetry" for alias in node.names
                    )
                elif isinstance(node, ast.ImportFrom) and node.level and node.module == "telemetry":
                    imports_telemetry = True
            if uses_redaction and path != root / "core" / "telemetry.py":
                importers[path.relative_to(root).as_posix()] = imports_telemetry
    assert importers, "no module hashes through the library redaction"
    assert all(importers.values()), sorted(k for k, v in importers.items() if not v)


# --- PDF sandbox ---------------------------------------------------------------------


def _sandbox_test_pdf() -> bytes:
    from policyextract.testing.synthetic_pdf import build_text_pdf

    return build_text_pdf(["DECLARATIONS PAGE", "Auto Liability 1,000,000"])


def test_app_sandbox_passes_the_environment_limits_child_env_and_child_script(
    monkeypatch, tmp_path
) -> None:
    from core.platform import pdf_sandbox
    from policyextract.pdf import sandbox as library_sandbox

    monkeypatch.setenv("PDF_SANDBOX_TIMEOUT_SECONDS", "7")
    monkeypatch.setenv("PDF_SANDBOX_MAX_MEMORY_MB", "300")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-secret")
    monkeypatch.setenv("PATH", "/usr/bin")
    replacement = tmp_path / "child.py"
    monkeypatch.setattr(pdf_sandbox, "_CHILD_SCRIPT", replacement)
    calls = []
    document = library_sandbox.SandboxedPdf(page_count=1, pages=(), metadata={})

    def fake_read(content, **kwargs):
        calls.append((content, kwargs))
        return document

    monkeypatch.setattr(library_sandbox, "read_pdf", fake_read)

    assert pdf_sandbox.read_pdf(b"%PDF-1") is document
    pdf_sandbox.read_pdf(
        b"%PDF-2",
        max_pages=None,
        text_pages=0,
        page_char_budget=9,
        limits=pdf_sandbox.PdfSandboxLimits(timeout_seconds=11, max_memory_mb=512),
    )

    (first_content, first), (_, second) = calls
    assert first_content == b"%PDF-1"
    assert first["max_pages"] == 10
    assert first["text_pages"] is None
    assert first["page_char_budget"] == 200_000
    assert (first["timeout_seconds"], first["max_memory_mb"]) == (7, 300)
    assert first["_child_script"] is replacement
    assert first["child_env"]["PATH"] == "/usr/bin"
    assert first["child_env"]["LANG"] == "C.UTF-8"
    assert set(first["child_env"]) <= {"LANG", *library_sandbox.CHILD_ENV_KEYS}
    assert (second["max_pages"], second["text_pages"], second["page_char_budget"]) == (None, 0, 9)
    assert (second["timeout_seconds"], second["max_memory_mb"]) == (11, 512)


@pytest.mark.parametrize(
    ("raised", "expected_class", "error_code"),
    [
        (library_errors.UnsafePdfError("unsafe message"), UnsafePdfError, "upload.unsafe_pdf"),
        (
            library_errors.PageLimitExceeded("page message"),
            UnsupportedMediaError,
            "upload.unsupported_media",
        ),
        (
            library_errors.UnsupportedMediaError("media message"),
            UnsupportedMediaError,
            "upload.unsupported_media",
        ),
    ],
)
def test_app_sandbox_raises_application_errors_with_the_same_message(
    monkeypatch, raised, expected_class, error_code
) -> None:
    from core.platform import pdf_sandbox
    from policyextract.pdf import sandbox as library_sandbox
    from web.errors import _application_status

    def refuse(content, **kwargs):
        raise raised

    monkeypatch.setattr(library_sandbox, "read_pdf", refuse)

    with pytest.raises(UnsupportedMediaError) as caught:
        pdf_sandbox.read_pdf(b"%PDF-1")

    assert type(caught.value) is expected_class
    assert str(caught.value) == str(raised)
    assert caught.value.detail == str(raised)
    assert caught.value.error_code == error_code
    assert _application_status(caught.value) == 415
    # Nothing chained, as when the sandbox raised these directly.
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_app_sandbox_lets_application_errors_and_os_errors_through(monkeypatch) -> None:
    from core.platform import pdf_sandbox
    from policyextract.pdf import sandbox as library_sandbox

    already = UnsafePdfError("already the application's")
    raised = iter([already, OSError("cannot start the child")])

    def refuse(content, **kwargs):
        raise next(raised)

    monkeypatch.setattr(library_sandbox, "read_pdf", refuse)

    with pytest.raises(UnsafePdfError) as caught:
        pdf_sandbox.read_pdf(b"%PDF-1")
    assert caught.value is already
    with pytest.raises(OSError, match="cannot start the child"):
        pdf_sandbox.read_pdf(b"%PDF-1")


@pytest.mark.parametrize(("page_count", "max_pages"), [(0, 10), (-1, 10), (11, 10), (3, 2)])
def test_library_page_count_messages_match_the_application_check(page_count, max_pages):
    from core.application.pdf_upload import validate_pdf_page_count
    from policyextract.pdf.sandbox import validate_page_count

    with pytest.raises(UnsupportedMediaError) as app_error:
        validate_pdf_page_count(page_count, max_pages=max_pages)
    with pytest.raises(library_errors.UnsupportedMediaError) as library_error:
        validate_page_count(page_count, max_pages=max_pages)
    assert str(library_error.value) == str(app_error.value)
    if page_count > max_pages:
        assert isinstance(library_error.value, library_errors.PageLimitExceeded)


def test_app_sandbox_refusal_line_reaches_loguru_with_the_same_text(
    monkeypatch, tmp_path, loguru_lines
) -> None:
    from core.platform import pdf_sandbox

    script = tmp_path / "child.py"
    script.write_text("import sys\nsys.stdin.buffer.read()\nsys.stdout.write('not json')\n")
    monkeypatch.setattr(pdf_sandbox, "_CHILD_SCRIPT", script)
    pdf = _sandbox_test_pdf()

    with pytest.raises(UnsafePdfError):
        pdf_sandbox.read_pdf(pdf)

    refusals = [line for line in loguru_lines if "pdf.sandbox_refused" in line]
    assert len(refusals) == 1
    level, name, function, message = refusals[0].split("|", 3)
    assert (level, name, function) == ("WARNING", "policyextract.pdf.sandbox", "_refuse")
    assert message.startswith(f"pdf.sandbox_refused reason=bad_output byte_count={len(pdf)} ")
    assert message.split()[-1].startswith("elapsed_ms=")


def test_app_pdf_processor_reads_through_the_app_sandbox(monkeypatch) -> None:
    from modules.extraction import pdf_ops
    from policyextract.pdf import ops as library_ops

    assert issubclass(pdf_ops.PdfProcessor, library_ops.PdfProcessor)
    assert pdf_ops.PdfProcessor.__module__ == "modules.extraction.pdf_ops"
    document = library_ops.SandboxedPdf(page_count=2, pages=(), metadata={})
    calls = []

    def fake_read(content, **kwargs):
        calls.append((content, kwargs))
        return document

    monkeypatch.setattr("modules.extraction.pdf_ops.read_pdf", fake_read)
    processor = pdf_ops.PdfProcessor(b"%PDF-app")
    assert processor.get_page_count() == 2
    assert processor.get_page_count() == 2
    assert calls == [(b"%PDF-app", {"page_char_budget": 200_000})]
