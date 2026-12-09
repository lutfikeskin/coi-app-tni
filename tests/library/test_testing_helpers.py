"""The shipped testing helpers: ``policyextract.testing`` (Milestone 4).

``ReplayProvider`` and ``build_text_pdf`` moved here from ``tests/library/support/``,
which now holds Milestone 9 shims. The three synthetic replay fixtures ship as
package resources, byte-for-byte the files the replay oracle froze, and
``demo_extraction()`` runs the Commercial Auto fixture through an ``Extractor``
with no API key and no network connection.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import policyextract
from core.application.usage_service import UsageService
from policyextract import testing
from policyextract.hooks import UnlimitedUsageMeter
from policyextract.providers.base import ExtractionProvider, StructuredGenerationRequest
from policyextract.testing import demo, replay_fixtures, replay_provider, synthetic_pdf
from tests.library.support import replay_provider as replay_provider_shim
from tests.library.support import synthetic_pdf as synthetic_pdf_shim
from tests.library.test_pipeline_replay import CASES, COI, FROZEN, ONE_SHOT, _replay_hash

LIBRARY_ROOT = Path(policyextract.__file__).resolve().parent
REPO_ROOT = LIBRARY_ROOT.parent
SHIM_MARKER = "Remove in Milestone 9 of the extraction library ExecPlan."

# The one-line summary the ExecPlan's Purpose shows for the novice demo.
DEMO_SUMMARY = (
    "disposition=PASS product=commercial_auto document_type=declarations_page "
    "coverages=3 provider_calls=1"
)

# SHA-256 of each shipped fixture's text: the blobs tests/library/fixtures/replay/
# held at fd3b5f23, before the move.
FIXTURE_TEXT_SHA256 = {
    "commercial_auto_dec": "d8e054c72073d7897fcd3419ef3b3c9230c3dcebab8c750f83c23f8089f4edbe",
    "commercial_auto_coi": "ac68ccc741e03248fd3eef3f1192b9ff2b0263333a54ae28fde4a0cb382fbfcb",
    "personal_auto_dec": "9b331db6cd1e24a2daf7fc7c64540490076f7f69b532c9bdc0e7710438c2daa4",
}

# The PDF lines exactly as tests/library/test_pipeline_replay.py wrote them at fd3b5f23.
FIXTURE_PDF_LINES = {
    "commercial_auto_dec": (
        "COMMERCIAL AUTO POLICY DECLARATIONS",
        "Example Mutual Insurance Company",
        "Policy Number CA-0000001",
        "Named Insured Example Trucking LLC",
        "100 Example Street, Springfield, IL 62701",
        "Policy Period 2026-01-01 to 2027-01-01",
        "Combined Single Limit 1,000,000",
        "Uninsured Motorist Bodily Injury 100,000 / 300,000",
        "Comprehensive Deductible 1,000",
        "VIN 1HGCM82633A004352",
    ),
    "commercial_auto_coi": (
        "CERTIFICATE OF LIABILITY INSURANCE",
        "Commercial Auto",
        "Example Mutual Insurance Company",
        "Policy Number CA-0000001",
        "Insured Example Trucking LLC",
        "Certificate Holder Example Holder Inc",
    ),
    "personal_auto_dec": (
        "PERSONAL AUTO POLICY DECLARATIONS",
        "Example Mutual Insurance Company",
        "Policy Number PA-0000001",
        "Named Insured Pat Example",
        "Bodily Injury 100,000 / 300,000",
        "Collision Deductible 500",
    ),
}

FIXTURE_ROUTES = {
    "commercial_auto_dec": (ONE_SHOT, "commercial_auto", "declarations_page"),
    "commercial_auto_coi": (COI, "commercial_auto", "certificate_of_insurance"),
    "personal_auto_dec": (ONE_SHOT, "personal_auto", "declarations_page"),
}


def _pricing_meter() -> UnlimitedUsageMeter:
    # The production table, so the payload's cost fields equal the frozen replay.
    return UnlimitedUsageMeter(
        pricing={model: dict(table) for model, table in UsageService.PRICING.items()}
    )


def _private_env() -> dict[str, str]:
    """A child environment with no provider key and no inherited PYTHONPATH."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "GEMINI_API_KEY", "GOOGLE_API_KEY"}
    }
    env["PYTHONPATH"] = str(REPO_ROOT)
    return env


# --- the public names -----------------------------------------------------------------


def test_the_testing_package_exports_its_helpers() -> None:
    assert sorted(testing.__all__) == [
        "DEMO_FIXTURE",
        "REPLAY_DOCUMENT_TOKEN",
        "REPLAY_FIXTURE_NAMES",
        "REPLAY_LATENCY_MS",
        "REPLAY_TOKEN_USAGE",
        "ReplayFixture",
        "ReplayProvider",
        "build_text_pdf",
        "demo_extraction",
        "demo_result",
        "replay_fixture",
        "replay_fixture_text",
        "summarize",
    ]
    assert testing.ReplayProvider is replay_provider.ReplayProvider
    assert testing.build_text_pdf is synthetic_pdf.build_text_pdf
    assert testing.replay_fixture is replay_fixtures.replay_fixture
    assert testing.demo_extraction is demo.demo_extraction


def test_the_old_test_support_modules_are_milestone_9_shims() -> None:
    for shim, library in (
        (replay_provider_shim, replay_provider),
        (synthetic_pdf_shim, synthetic_pdf),
    ):
        source = Path(shim.__file__).read_text(encoding="utf-8")
        assert any(SHIM_MARKER in line for line in source.splitlines()), shim.__name__
        assert shim.__all__ == library.__all__
        for name in shim.__all__:
            assert getattr(shim, name) is getattr(library, name), name
        # A shim holds no code of its own: only its docstring, imports and __all__.
        for node in ast.parse(source).body:
            assert isinstance(node, ast.Expr | ast.ImportFrom | ast.Assign), (shim.__name__, node)


def test_the_test_suite_imports_the_helpers_from_the_library() -> None:
    importers = set()
    for path in sorted((REPO_ROOT / "tests").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            else:
                continue
            if any(name.startswith("tests.library.support") for name in names):
                importers.add(relative)
    # Only this file imports the shims, to check them.
    assert importers == {"tests/library/test_testing_helpers.py"}


def test_importing_the_testing_package_loads_no_pipeline_and_no_provider_sdk(
    tmp_path: Path,
) -> None:
    probe = (
        "import sys, policyextract.testing\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('policyextract.'))\n"
        "print(repr(loaded))\n"
        "print('google.genai' in sys.modules)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-P", "-c", probe],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=_private_env(),
        check=True,
        timeout=120,
    )
    loaded_line, genai_line = completed.stdout.strip().splitlines()[-2:]
    assert ast.literal_eval(loaded_line) == [
        "policyextract.providers",
        "policyextract.providers.base",
        "policyextract.testing",
        "policyextract.testing.demo",
        "policyextract.testing.replay_fixtures",
        "policyextract.testing.replay_provider",
        "policyextract.testing.synthetic_pdf",
    ]
    assert genai_line == "False"


# --- the replay fixtures --------------------------------------------------------------


def test_the_three_fixtures_ship_as_package_resources() -> None:
    assert testing.REPLAY_FIXTURE_NAMES == (
        "commercial_auto_dec",
        "commercial_auto_coi",
        "personal_auto_dec",
    )
    on_disk = sorted(path.name for path in (LIBRARY_ROOT / "testing" / "fixtures").iterdir())
    assert on_disk == sorted(f"{name}.json" for name in testing.REPLAY_FIXTURE_NAMES)
    # They moved: the oracle's own fixture folder no longer holds them.
    old_dir = REPO_ROOT / "tests" / "library" / "fixtures" / "replay"
    assert sorted(path.name for path in old_dir.glob("*.json")) == [
        "classification_commercial_auto_dec.json",
        "commercial_auto_vin_unresolved_verification.json",
    ]


@pytest.mark.parametrize("name", sorted(FIXTURE_TEXT_SHA256))
def test_each_fixture_is_the_frozen_text_and_lines(name: str) -> None:
    fixture = testing.replay_fixture(name)
    text = testing.replay_fixture_text(f"{name}.json")

    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == FIXTURE_TEXT_SHA256[name]
    assert fixture.response_text == text
    assert fixture.name == name
    assert fixture.file_name == f"{name}.json"
    assert fixture.pdf_lines == FIXTURE_PDF_LINES[name]
    request_type, product, document_type = FIXTURE_ROUTES[name]
    assert (fixture.request_type, fixture.product, fixture.document_type) == (
        request_type,
        product,
        document_type,
    )
    assert fixture.responses() == {request_type: [text]}


@pytest.mark.parametrize("name", sorted(FIXTURE_TEXT_SHA256))
def test_the_replay_oracle_runs_the_shipped_fixtures(name: str) -> None:
    fixture = testing.replay_fixture(name)
    case = CASES[name]
    assert case.pdf_lines == fixture.pdf_lines
    assert case.responses == ((fixture.request_type, fixture.response_text),)
    assert (case.user_policy_type, case.user_document_type) == (
        fixture.product,
        fixture.document_type,
    )


def test_fixture_text_is_synthetic() -> None:
    # The recorded values are the plan's synthetic ones: Example carriers, insureds
    # and holders, policy numbers of zeros and the public example VIN.
    for name in testing.REPLAY_FIXTURE_NAMES:
        text = testing.replay_fixture_text(f"{name}.json")
        payload = json.loads(text)
        policy = payload.get("policy") or {}
        if policy:
            assert policy["carrier_name"] == "Example Mutual Insurance Company"
            assert policy["policy_number"] in {"CA-0000001", "PA-0000001"}
        assert "Example" in text
        for vehicle in payload.get("vehicles") or []:
            assert vehicle["vin"] == "1HGCM82633A004352"


def test_an_unknown_fixture_is_a_key_error() -> None:
    with pytest.raises(KeyError):
        testing.replay_fixture("boats")
    with pytest.raises(KeyError):
        testing.replay_fixture_text("classification_commercial_auto_dec.json")
    with pytest.raises(KeyError):
        testing.replay_fixture_text("../replay_provider.py")


# --- ReplayProvider and build_text_pdf ------------------------------------------------


def test_replay_provider_implements_the_provider_protocol() -> None:
    provider = testing.ReplayProvider({})
    # ExtractionProvider is a static Protocol (not runtime-checkable): check its methods.
    methods = {
        name
        for klass in ExtractionProvider.__mro__
        if klass.__module__ == ExtractionProvider.__module__
        for name, value in vars(klass).items()
        if callable(value) and not name.startswith("_")
    }
    assert methods == {
        "generate_structured",
        "upload_document",
        "delete_document",
        "retries_for",
        "last_call_retries",
    }
    for name in methods:
        assert callable(getattr(provider, name)), name
    reference = provider.upload_document(b"%PDF")
    assert reference.token == testing.REPLAY_DOCUMENT_TOKEN
    assert provider.uploaded == [b"%PDF"]
    provider.delete_document(reference)
    assert provider.deleted == [reference]
    assert provider.retries_for("any") == 0
    assert provider.last_call_retries() == 0


def test_replay_provider_records_unexpected_requests_and_unused_responses() -> None:
    provider = testing.ReplayProvider({"coi_summary": ["{}", "{}"], "classification": []})
    request = StructuredGenerationRequest(
        model="synthetic-model",
        prompt="synthetic",
        response_schema={"type": "OBJECT"},
        request_type="coi_summary",
    )
    result = provider.generate_structured(request)
    assert result.text == "{}"
    assert result.usage == testing.REPLAY_TOKEN_USAGE
    assert result.latency_ms == testing.REPLAY_LATENCY_MS
    assert result.model == "synthetic-model"
    assert provider.unused_responses() == {"coi_summary": 1}
    with pytest.raises(AssertionError, match="'classification'"):
        provider.generate_structured(
            StructuredGenerationRequest(
                model="synthetic-model",
                prompt="synthetic",
                response_schema={"type": "OBJECT"},
                request_type="classification",
            )
        )
    assert provider.unexpected == ["classification"]
    assert [r.request_type for r in provider.requests] == ["coi_summary", "classification"]


def test_build_text_pdf_rejects_what_it_cannot_write() -> None:
    with pytest.raises(ValueError, match="at least one line"):
        testing.build_text_pdf([])
    with pytest.raises(ValueError, match="printable ASCII"):
        testing.build_text_pdf(["café"])
    with pytest.raises(ValueError, match="too many lines"):
        testing.build_text_pdf(["x"] * 60)


# --- demo_extraction ------------------------------------------------------------------


def test_demo_extraction_returns_the_plans_summary_line() -> None:
    assert testing.demo_extraction() == DEMO_SUMMARY


def test_the_demo_runs_the_frozen_commercial_replay_case() -> None:
    result = testing.demo_result(usage_meter=_pricing_meter())

    assert testing.DEMO_FIXTURE == "commercial_auto_dec"
    assert _replay_hash(result.payload) == FROZEN["commercial_auto_dec"].result_hash
    assert result.disposition is policyextract.Disposition.PASS
    assert result.routing.product_source == "user"
    assert result.usage.provider_calls == 1
    assert testing.summarize(result) == DEMO_SUMMARY


def _no_network(*args, **kwargs):
    raise AssertionError("demo_extraction opened a network connection")


def test_demo_extraction_needs_no_key_and_no_network(monkeypatch) -> None:
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    monkeypatch.setattr(socket.socket, "sendto", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(socket, "getaddrinfo", _no_network)

    assert testing.demo_extraction() == DEMO_SUMMARY


# An audit hook cannot be removed, so it guards the whole child interpreter: any
# socket connect or name lookup, from any module, aborts the run.
_DEMO_PROBE = """
import sys

def _guard(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                 "socket.sendto", "socket.bind"}:
        raise RuntimeError("network blocked: " + event)

sys.addaudithook(_guard)
from policyextract.testing import demo_extraction
print(demo_extraction())
print("google.genai" in sys.modules)
"""


def test_the_demo_runs_in_a_fresh_interpreter_with_the_network_blocked(tmp_path: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-P", "-c", _DEMO_PROBE],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=_private_env(),
        check=False,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    summary_line, genai_line = completed.stdout.strip().splitlines()[-2:]
    assert summary_line == DEMO_SUMMARY
    assert genai_line == "False"
    # Nothing was written to the working directory.
    assert list(tmp_path.iterdir()) == []
