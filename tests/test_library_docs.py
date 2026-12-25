"""The library's documentation matches the library.

docs/EXTRACTION.md "Using the library" and docs/DEVELOPMENT.md "Extraction library
wheel" describe the public API, the result shape, the error mapping, the contract
identity, the testing helpers and the wheel scripts. These tests read the
documents and compare what they state with the code, so a renamed name, a moved
value or a broken example fails here instead of misleading a caller.
"""

from __future__ import annotations

import dataclasses
import re
import socket
from pathlib import Path

import pytest

import policyextract
from policyextract import contract
from policyextract.api import classify_pipeline_error
from policyextract.result import ExtractionResult
from policyextract.testing import REPLAY_FIXTURE_NAMES, demo_extraction, demo_result

ROOT = Path(__file__).resolve().parents[1]
EXTRACTION_DOC = ROOT / "docs" / "EXTRACTION.md"
DEVELOPMENT_DOC = ROOT / "docs" / "DEVELOPMENT.md"
WHEEL_README = ROOT / "packaging" / "policyextract" / "README.md"
LIBRARY = ROOT / "policyextract"
USING_SUBSECTIONS = (
    "Public API",
    "Result shape",
    "Errors and expected outcomes",
    "Contract identity",
    "Testing helpers",
    "How the application uses it",
    "Building and checking the wheel",
)
CODE_BLOCK = re.compile(r"```python\n(.*?)```", re.DOTALL)


def _section(text: str, heading: str, level: int) -> str:
    marker = f"{'#' * level} {heading}\n"
    assert text.count(marker) == 1, f"expected one heading {marker.strip()!r}"
    body = text.split(marker, 1)[1]
    # The section ends at the next heading of the same or a higher level.
    end = re.search(rf"^#{{1,{level}}} ", body, re.MULTILINE)
    return body[: end.start()] if end else body


def _using() -> str:
    return _section(EXTRACTION_DOC.read_text(encoding="utf-8"), "Using the library", 2)


def _subsection(heading: str) -> str:
    return _section(_using(), heading, 3)


def test_using_the_library_has_its_subsections_in_order() -> None:
    headings = re.findall(r"^### (.+)$", _using(), re.MULTILINE)
    assert tuple(headings) == USING_SUBSECTIONS


def test_the_public_api_names_every_public_class_and_error() -> None:
    text = _subsection("Public API") + _subsection("Errors and expected outcomes")
    missing = sorted(name for name in policyextract.__all__ if f"`{name}`" not in text)
    assert missing == []


def test_the_result_table_lists_every_result_field() -> None:
    text = _subsection("Result shape")
    fields = [field.name for field in dataclasses.fields(ExtractionResult)]
    rows = re.findall(r"^\| `([a-z_]+)` \|", text, re.MULTILINE)
    assert rows == fields


def test_the_documented_dictionary_keys_are_what_to_dict_returns() -> None:
    text = _subsection("Result shape")
    keys_sentence = text.split("`to_dict()` returns", 1)[1].split(";", 1)[0]
    documented = re.findall(r"`([a-z_]+)`", keys_sentence)
    assert documented == list(demo_result().to_dict())
    assert "`policyextract-result/v1`" in keys_sentence
    assert "product_data" in documented


def test_the_reserved_product_section_is_described_as_empty() -> None:
    text = _subsection("Result shape")
    assert "| `product_data` | Optional product-specific result sections" in text
    assert "`None` for Commercial Auto and Personal Auto." in text
    assert demo_result().product_data is None
    assert demo_result().to_dict()["product_data"] is None


def test_the_error_table_matches_the_runner_mapping() -> None:
    text = _subsection("Errors and expected outcomes")
    expected = {
        "Invalid policy type": "InvalidRequestError",
        "Invalid document type": "InvalidRequestError",
        "Extraction Parse Error": "EXTRACTION_PARSE_ERROR",
        "Unknown Policy Type": "UNKNOWN_POLICY_TYPE",
    }
    for error, outcome in expected.items():
        mapped = classify_pipeline_error(error)
        actual = mapped.reason_code or mapped.error_class.__name__
        assert actual == outcome
        assert f"`{error}`" in text
        row = next(line for line in text.splitlines() if f"`{error}`" in line)
        assert f"`{outcome}`" in row
    assert "reason `NON_EXTRACTABLE`" in text


def test_the_contract_identity_values_are_the_libraries() -> None:
    text = EXTRACTION_DOC.read_text(encoding="utf-8")
    table = _section(text, "Provider boundary and contract identity", 2)
    assert f"| Library version | `{contract.LIBRARY_VERSION}`" in table
    assert f"| Contract version | `{contract.EXTRACTION_CONTRACT_VERSION}` |" in table
    assert f"| Routing model | `{contract.ROUTING_MODEL}` |" in table
    assert f"| Extraction model | `{contract.EXTRACTION_MODEL}` |" in table
    assert f"| Thinking level | `{contract.THINKING_LEVEL}` |" in table
    assert f"| Fingerprint | `{contract.extraction_contract_fingerprint()}`." in table
    identity = _subsection("Contract identity")
    for field in dataclasses.fields(type(demo_result().contract)):
        assert f"`{field.name}`" in identity


def test_the_documented_demo_line_is_what_the_demo_prints() -> None:
    line = demo_extraction()
    assert f"`{line}`" in _subsection("Testing helpers")
    development = _section(
        DEVELOPMENT_DOC.read_text(encoding="utf-8"), "Extraction library wheel", 2
    )
    assert f"{line}\nlibrary isolated check: OK\n" in development


def test_the_testing_helpers_name_the_shipped_fixtures() -> None:
    text = _subsection("Testing helpers")
    named = re.search(r"`REPLAY_FIXTURE_NAMES`: ([^)]*)\)", text).group(1)
    assert re.findall(r"`([a-z_]+)`", named) == list(REPLAY_FIXTURE_NAMES)


def test_the_testing_example_runs_without_a_provider() -> None:
    (example,) = CODE_BLOCK.findall(_subsection("Testing helpers"))
    namespace: dict[str, object] = {}
    exec(compile(example, "EXTRACTION.md example", "exec"), namespace)  # noqa: S102
    result = namespace["result"]
    assert isinstance(result, ExtractionResult)
    assert result.routing.product == namespace["fixture"].product
    assert result.routing.product_source == "user"
    assert result.usage.provider_calls == 1


def test_the_wheel_commands_are_documented_in_both_guides() -> None:
    commands = (
        r".\.venv\Scripts\python.exe scripts\build_library.py",
        r".\.venv\Scripts\python.exe scripts\check_library_isolated.py",
    )
    wheel = _subsection("Building and checking the wheel")
    development = _section(
        DEVELOPMENT_DOC.read_text(encoding="utf-8"), "Extraction library wheel", 2
    )
    for command in commands:
        assert command in wheel
        assert command in development
    for script in ("build_library.py", "check_library_isolated.py"):
        assert (ROOT / "scripts" / script).is_file()
    assert "(DEVELOPMENT.md#extraction-library-wheel)" in wheel
    assert "(EXTRACTION.md#using-the-library)" in development


# --- claims about what the library does, checked against the code -------------------


def _library_sources() -> dict[str, str]:
    return {
        path.relative_to(LIBRARY).as_posix(): path.read_text(encoding="utf-8")
        for path in LIBRARY.rglob("*.py")
        if "__pycache__" not in path.parts
    }


def _flat(text: str) -> str:
    """The text with each run of whitespace as one space, so wrapped lines match."""
    return " ".join(text.split())


def test_the_provider_limits_are_documented_as_provider_arguments() -> None:
    """Nothing in the library reads ExtractorConfig's request timeout or output
    ceiling; only GeminiProvider's own arguments take effect."""
    readers = sorted(
        name
        for name, text in _library_sources().items()
        if "request_timeout_seconds" in text or "max_output_tokens" in text
    )
    assert readers == ["config.py", "providers/gemini.py"]
    for text in (_subsection("Public API"), WHEEL_README.read_text(encoding="utf-8")):
        flat = _flat(text)
        assert (
            "`request_timeout_seconds` and `max_output_tokens` are only the defaults of the "
            "`GeminiProvider` arguments of the same name" in flat
        )
        assert "the provider request timeout and output ceiling" not in flat


def test_the_budget_example_gives_the_provider_and_the_extractor_one_meter(monkeypatch) -> None:
    """The extractor's meter only prices tokens; the provider's meter enforces the
    budget. Both documented examples build them with the same meter."""
    pytest.importorskip("google.genai")

    def _refuse(*args, **kwargs):
        raise AssertionError("the example opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    (public_example,) = CODE_BLOCK.findall(_subsection("Public API"))
    readme = WHEEL_README.read_text(encoding="utf-8")
    budget = readme.split("## Budgets and provider limits\n", 1)[1].split("\n## ", 1)[0]
    readme_example = "\n".join(line[4:] for line in budget.splitlines() if line.startswith("    "))
    for example in (public_example.split("result = ", 1)[0], readme_example):
        namespace: dict[str, object] = {"key": "synthetic-not-a-key", "KEY": "synthetic-not-a-key"}
        exec(compile(example, "documented example", "exec"), namespace)  # noqa: S102
        meter = namespace["meter"]
        assert namespace["provider"]._usage_meter is meter
        assert namespace["extractor"]._usage_meter is meter
        assert isinstance(meter, policyextract.InMemoryBudgetMeter)


def test_the_disk_claims_name_the_providers_temporary_file() -> None:
    sources = _library_sources()
    writers = sorted(name for name, text in sources.items() if "tempfile." in text)
    assert writers == ["hooks.py"]
    assert "FileResultCache" in sources["hooks.py"]
    assert "io.BytesIO" in sources["providers/gemini.py"]
    for text in (_using(), WHEEL_README.read_text(encoding="utf-8")):
        flat = _flat(text)
        assert (
            "`GeminiProvider` sends PDFs inline or uploads them from memory via `io.BytesIO`"
            " without creating temporary files." in flat
        )
        assert "writes the PDF to the system temp folder" not in flat


def test_the_reader_limits_say_which_platforms_enforce_the_memory_cap() -> None:
    child = (LIBRARY / "pdf" / "_sandbox_child.py").read_text(encoding="utf-8")
    assert "except ImportError:  # Windows: the parent's deadline is the only bound." in child
    assert 'memory_bytes > 0 and sys.platform.startswith("linux")' in child
    public_api = _flat(_subsection("Public API"))
    assert "on Windows the deadline is the only bound" in public_api
    assert "its memory cap is a resource limit applied on Linux" in public_api
    readme = _flat(WHEEL_README.read_text(encoding="utf-8"))
    assert "on Windows the deadline is the only bound" in readme
    errors = _subsection("Errors and expected outcomes")
    assert "the reader's deadline, or its memory cap on Linux" in errors


def test_the_environment_claim_names_the_sdks_own_variables() -> None:
    for text in (_subsection("Public API"), WHEEL_README.read_text(encoding="utf-8")):
        flat = _flat(text)
        assert "`GOOGLE_GENAI_USE_VERTEXAI" in flat
        assert "It never reads environment variables" not in flat
    assert "The library's own code reads no environment variables" in _flat(
        WHEEL_README.read_text(encoding="utf-8")
    )


def test_the_documented_pin_line_does_not_switch_pip_to_hash_checking() -> None:
    """One --hash on one requirement makes pip require hashes for every dependency,
    which the wheel's lower bounds cannot satisfy."""
    readme = WHEEL_README.read_text(encoding="utf-8")
    pin_lines = [
        line.strip() for line in readme.splitlines() if line.startswith("    policyextract[")
    ]
    assert pin_lines == [
        "policyextract[gemini] @ https://<your-artifact-host>/"
        f"policyextract-{policyextract.__version__}-py3-none-any.whl"
    ]
    assert "--generate-hashes" in readme


def test_only_a_version_tag_publishes_the_library() -> None:
    """Only the release workflow publishes, only on a policyextract-v tag, and only
    after the tag check and the isolated check; the docs say so."""
    workflows = {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    }
    publishers = ("gh release", "action-gh-release")
    assert [name for name, text in workflows.items() if any(p in text for p in publishers)] == [
        "library-release.yml"
    ]
    # Other workflows may keep short-lived run artifacts (the Claude review keeps its
    # transcript), but none may upload the library build.
    uploaders = [name for name, text in workflows.items() if "upload-artifact" in text]
    for name in uploaders:
        assert "library-build" not in workflows[name], name
        assert "policyextract" not in workflows[name], name
    release = workflows["library-release.yml"]
    trigger = release[release.index("\non:") : release.index("\n# Two pushes")]
    assert _flat(trigger) == 'on: push: tags: - "policyextract-v*"'
    tag_check = release.index("python scripts/check_release_tag.py")
    isolated = release.index("python scripts/check_library_isolated.py")
    publish = release.index("gh release create")
    assert tag_check < isolated < publish
    assert "--verify-tag" in release
    readme = _flat(WHEEL_README.read_text(encoding="utf-8"))
    assert "Releases are published by CI when the maintainer pushes a tag" in readme
    assert "Nothing is published without such a tag." in readme
    wheel = _flat(_subsection("Building and checking the wheel"))
    assert (
        "Releases are published only by `.github/workflows/library-release.yml`, and only"
        " when a tag named `policyextract-v<version>` is pushed." in wheel
    )


def test_the_fingerprint_claim_names_the_custom_carrier_hints_exception() -> None:
    assert "carrier_hints_path" in {
        f.name for f in dataclasses.fields(policyextract.ExtractorConfig)
    }
    identity = _flat(_subsection("Contract identity"))
    assert "provided both used the packaged carrier hints" in identity
    assert "`ExtractorConfig.carrier_hints_path`" in identity


def test_the_routing_fields_are_defined() -> None:
    text = _flat(_subsection("Result shape"))
    sentence = text.split("`routing.product_source` says who named the product:", 1)[1]
    sentence = sentence.split(". ", 1)[0]
    assert re.findall(r"`(user|text_hint|classifier|fallback)` \(", sentence) == [
        "user",
        "text_hint",
        "classifier",
        "fallback",
    ]
    assert "`routing.classifier_disagreement` is True when" in text


def test_the_isolated_run_says_which_oracles_it_skips() -> None:
    from tests.library._isolation import APP_MODULES

    development = _flat(
        _section(DEVELOPMENT_DOC.read_text(encoding="utf-8"), "Extraction library wheel", 2)
    )
    for module in ("test_pipeline_replay.py", "test_public_api.py"):
        assert module in APP_MODULES
        assert f"`{module}`" in development
    assert "the three shipped fixtures run through the installed `Extractor`" in development
