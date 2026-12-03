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
from pathlib import Path

import policyextract
from policyextract import contract
from policyextract.api import classify_pipeline_error
from policyextract.result import ExtractionResult
from policyextract.testing import REPLAY_FIXTURE_NAMES, demo_extraction, demo_result

ROOT = Path(__file__).resolve().parents[1]
EXTRACTION_DOC = ROOT / "docs" / "EXTRACTION.md"
DEVELOPMENT_DOC = ROOT / "docs" / "DEVELOPMENT.md"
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
    documented = {
        name for name in policyextract.__all__ if name not in {"DEFAULT_CACHE_TTL_HOURS", "RunInfo"}
    }
    missing = sorted(name for name in documented if f"`{name}`" not in text)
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
    assert "| `product_data` | Reserved for product-specific result sections." in text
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
