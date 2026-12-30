"""Milestone 3a, step 1: library errors, configuration, logger and redaction key.

These tests import only the library. The application side of the same seams (the app
error subclass, the configuration it builds, the loguru bridge and the telemetry key
reader) is tested in ``tests/test_library_host_seams.py``.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import hmac
import logging
from pathlib import Path

import pytest

from policyextract import errors
from policyextract._redaction import error_summary
from policyextract.config import ExtractorConfig

# The imported package: the source tree in the repository, the installed wheel in
# the isolated library check.
LIBRARY_ROOT = Path(errors.__file__).resolve().parent


def test_error_hierarchy() -> None:
    assert issubclass(errors.ExtractionError, Exception)
    for media_error in (errors.PageLimitExceeded, errors.UnsafePdfError):
        assert issubclass(media_error, errors.UnsupportedMediaError)
    assert issubclass(errors.UnsupportedMediaError, errors.ExtractionError)
    assert issubclass(errors.ProviderBudgetExceeded, errors.ProviderError)
    assert issubclass(errors.ProviderError, errors.ExtractionError)
    assert not issubclass(errors.ProviderError, errors.UnsupportedMediaError)
    assert sorted(errors.__all__) == sorted(
        name
        for name, value in vars(errors).items()
        if isinstance(value, type) and issubclass(value, BaseException)
    )


@pytest.mark.parametrize("name", sorted(errors.__all__))
def test_errors_add_no_constructor_or_code(name: str) -> None:
    # Run records store the class name and error_summary appends a numeric code or
    # status_code; either attribute would change what hosts record.
    error_class = getattr(errors, name)
    assert "__init__" not in vars(error_class)
    exc = error_class("Encrypted PDFs are not accepted.")
    assert str(exc) == "Encrypted PDFs are not accepted."
    assert not hasattr(exc, "code")
    assert not hasattr(exc, "status_code")
    assert error_summary(exc) == name


def test_config_defaults_are_the_application_values() -> None:
    config = ExtractorConfig()
    assert config.max_pages == 50
    assert config.max_model_pages == 10
    assert config.max_file_bytes == 25 * 1024 * 1024
    assert config.pdf_sandbox_timeout_seconds == 60
    assert config.pdf_sandbox_max_memory_mb == 1024
    assert config.request_timeout_seconds == 120
    assert config.max_output_tokens == 32768
    assert config.carrier_hints_path is None
    assert config.allow_unevaluated_routes is False
    assert config.reraise == ()


def test_config_preserves_positional_argument_order() -> None:
    config = ExtractorConfig(
        20,
        4096,
        30,
        512,
        90,
        8192,
        True,
        "/tmp/hints.yaml",
        True,
        (ValueError,),
    )
    assert config.max_pages == 20
    assert config.max_file_bytes == 4096
    assert config.pdf_sandbox_timeout_seconds == 30
    assert config.pdf_sandbox_max_memory_mb == 512
    assert config.request_timeout_seconds == 90
    assert config.max_output_tokens == 8192
    assert config.decision_routing is True
    assert config.carrier_hints_path == "/tmp/hints.yaml"
    assert config.allow_unevaluated_routes is True
    assert config.reraise == (ValueError,)
    assert config.max_model_pages == 10
    assert [f.name for f in dataclasses.fields(ExtractorConfig)][-1] == "max_model_pages"


def test_config_is_frozen() -> None:
    config = ExtractorConfig()
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.max_pages = 20  # type: ignore[misc]
    assert dataclasses.replace(config, max_pages=20).max_pages == 20


def test_empty_reraise_catches_nothing() -> None:
    # The pipeline will use ``except config.reraise: raise``; an empty tuple is valid
    # there and matches no exception.
    with pytest.raises(ValueError, match="kept"):
        try:
            raise ValueError("kept")
        except ExtractorConfig().reraise:
            pytest.fail("an empty reraise tuple must not match")


def test_library_logger_is_the_shared_policyextract_logger() -> None:
    from policyextract._logging import LOGGER_NAME, logger
    from policyextract.ontology import normalization

    assert LOGGER_NAME == "policyextract"
    assert logger is logging.getLogger("policyextract")
    # normalization.py is a hashed cache input, so it keeps its own getLogger call;
    # it is the same object.
    assert normalization.logger is logger


def test_library_logger_module_configures_nothing() -> None:
    source = (LIBRARY_ROOT / "_logging.py").read_text(encoding="utf-8")
    for call in ("addHandler", "setLevel", "propagate", "basicConfig", "dictConfig"):
        assert call not in source, call


def test_private_hash_uses_the_host_key_source() -> None:
    from policyextract import _redaction

    previous = _redaction._hash_key_source
    try:
        _redaction.set_hash_key_source(None)
        empty = hmac.new(b"", b"POL-12345", hashlib.sha256).hexdigest()[:16]
        assert _redaction.private_hash("POL-12345") == empty

        keys = iter((b"one", b"two"))
        _redaction.set_hash_key_source(lambda: next(keys))
        first = _redaction.private_hash("POL-12345")
        second = _redaction.private_hash("POL-12345")
        assert first == hmac.new(b"one", b"POL-12345", hashlib.sha256).hexdigest()[:16]
        assert second == hmac.new(b"two", b"POL-12345", hashlib.sha256).hexdigest()[:16]
    finally:
        _redaction.set_hash_key_source(previous)


_ENVIRONMENT_NAMES = {"environ", "environb", "getenv", "getenvb", "putenv", "unsetenv"}


def _environment_reads(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _ENVIRONMENT_NAMES:
            problems.append(f"{node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in _ENVIRONMENT_NAMES:
            problems.append(f"{node.lineno}: {node.id}")
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            problems.extend(
                f"{node.lineno}: from os import {alias.name}"
                for alias in node.names
                if alias.name in _ENVIRONMENT_NAMES or alias.name == "*"
            )
    return problems


def test_library_reads_no_environment_variables() -> None:
    problems = []
    sources = sorted(LIBRARY_ROOT.rglob("*.py"))
    assert len(sources) > 100, LIBRARY_ROOT
    for path in sources:
        relative = path.relative_to(LIBRARY_ROOT.parent).as_posix()
        problems.extend(f"{relative}:{problem}" for problem in _environment_reads(path))
    assert not problems, problems


def test_environment_scan_detects_reads(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import os\nfrom os import getenv\nos.environ.get('A')\nos.getenv('B')\n",
        encoding="utf-8",
    )
    assert sorted(_environment_reads(probe)) == [
        "2: from os import getenv",
        "3: .environ",
        "4: .getenv",
    ]
