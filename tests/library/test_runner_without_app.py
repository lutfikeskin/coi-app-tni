"""The library runner reproduces the replay oracle with only hooks and a provider.

Milestone 3b acceptance in the extraction library ExecPlan: ``policyextract`` runs
the whole provider-neutral pipeline with only hooks and a provider object. The replay
oracle (``test_pipeline_replay.py``) goes through the application's adapter,
``modules.extraction.pipeline.ExtractionPipeline``, with the database observer, the
usage service, the application's sandboxed reader and the local result cache. Here
every replay case runs through ``policyextract.pipeline.runner.ExtractionPipeline``
itself, with the library's in-process hooks: ``NullObserver``, an
``UnlimitedUsageMeter`` holding the production pricing table, no result cache and the
default ``ExtractorConfig``. The result hash (after the oracle's volatile-key strip),
the request digests and the usage must equal the frozen values.

The run starts from an empty working directory: the runner reads the packaged
carrier hints, not a path relative to the working directory, and writes nothing.
"""

from __future__ import annotations

import io
import json
import socket

import pypdf
import pytest

from core.application.usage_service import UsageService
from policyextract.config import ExtractorConfig
from policyextract.hooks import NullObserver, UnlimitedUsageMeter
from policyextract.pdf import ops, sandbox
from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET
from policyextract.pipeline.runner import ExtractionPipeline
from policyextract.providers.base import OpaqueDocumentReference
from policyextract.testing.replay_provider import REPLAY_DOCUMENT_TOKEN, ReplayProvider
from policyextract.testing.synthetic_pdf import build_text_pdf
from tests.library.test_pipeline_replay import (
    CASES,
    FROZEN,
    Frozen,
    _replay_hash,
    _request_digests,
    _strip_volatile,
)


@pytest.fixture
def bare_env(monkeypatch, tmp_path):
    """Run from an empty directory and refuse network connects and datagram sends."""
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    monkeypatch.chdir(workdir)

    def _no_network(*_args, **_kwargs):
        raise AssertionError("the bare runner must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    monkeypatch.setattr(socket.socket, "sendto", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    return workdir


def _production_pricing() -> dict[str, dict[str, float]]:
    # The application's table, copied into the library meter; the runner reads only
    # pricing(model), so the costs in the usage are the production ones.
    return {model: dict(table) for model, table in UsageService.PRICING.items()}


def _bare_pipeline(
    provider: ReplayProvider, config: ExtractorConfig | None = None
) -> ExtractionPipeline:
    return ExtractionPipeline(
        provider,
        usage_meter=UnlimitedUsageMeter(pricing=_production_pricing()),
        observer=NullObserver(),
        cache=None,
        config=config if config is not None else ExtractorConfig(),
    )


def test_bare_runner_uses_only_library_hooks() -> None:
    pipeline = _bare_pipeline(ReplayProvider({}))
    assert type(pipeline) is ExtractionPipeline
    assert type(pipeline)._open_pdf is ExtractionPipeline._open_pdf
    assert isinstance(pipeline._observer, NullObserver)
    assert isinstance(pipeline._usage_meter, UnlimitedUsageMeter)
    assert pipeline._open_result_cache() is None
    assert pipeline._config == ExtractorConfig()
    assert pipeline._reraise == ()
    # The packaged hints, not a path relative to the working directory.
    assert pipeline.kb.kb_path is None


@pytest.mark.parametrize("case_id", sorted(CASES))
def test_bare_runner_matches_the_frozen_replay(bare_env, case_id) -> None:
    case = CASES[case_id]
    pdf = build_text_pdf(list(case.pdf_lines))
    responses: dict[str, list[str]] = {}
    for request_type, text in case.responses:
        responses.setdefault(request_type, []).append(text)
    provider = ReplayProvider(responses)
    statuses: list[str] = []

    data, usage, error = _bare_pipeline(provider).run(
        pdf,
        statuses.append,
        force_refresh=True,
        user_policy_type=case.user_policy_type,
        user_document_type=case.user_document_type,
    )

    assert provider.unexpected == [], f"unexpected provider requests: {provider.unexpected}"
    assert error is None
    assert data is not None
    assert provider.uploaded == [pdf]
    assert provider.deleted == [OpaqueDocumentReference(REPLAY_DOCUMENT_TOKEN)]
    assert provider.unused_responses() == {}
    for request in provider.requests:
        assert request.correlation_id == usage["correlation_id"]
    assert " Reading the Document..." in statuses
    # The observer records nothing, so the payload carries no run row id.
    assert data.get("_extraction_run_id") is None
    # Nothing is written to the working directory (no data/, no cache files).
    assert list(bare_env.iterdir()) == []

    observed = Frozen(
        _replay_hash(data),
        _request_digests(provider),
        dict(sorted(_strip_volatile(usage).items())),
    )
    assert observed == FROZEN[case_id]


# --- the default reader reads with the extractor's limits ---------------------------
# Milestone 3b deferred this to Milestone 4: the library runner built its PdfProcessor
# without the config, so the sandbox refused an 11-page PDF with the library's
# 10-page default even under ExtractorConfig(max_pages=20), and ignored the
# configured timeout and memory cap.

PAGE_LIMIT_CASE = "hinted_commercial_auto_dec"
OVER_DEFAULT_PAGES = 51
OVER_DEFAULT_REFUSAL = (
    "This PDF contains 51 pages. The maximum is 50 pages. Please upload the "
    "declarations and relevant coverage schedules, including any endorsements that "
    "change the limits."
)


def _padded_case_pdf(case_id: str, pages: int) -> bytes:
    """The case's one-page PDF followed by blank pages, ``pages`` pages in all."""
    writer = pypdf.PdfWriter()
    writer.append(pypdf.PdfReader(io.BytesIO(build_text_pdf(list(CASES[case_id].pdf_lines)))))
    for _ in range(pages - 1):
        writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _case_provider(case_id: str) -> ReplayProvider:
    responses: dict[str, list[str]] = {}
    for request_type, text in CASES[case_id].responses:
        responses.setdefault(request_type, []).append(text)
    return ReplayProvider(responses)


def _run_case(pdf: bytes, provider: ReplayProvider, config: ExtractorConfig | None):
    case = CASES[PAGE_LIMIT_CASE]
    return _bare_pipeline(provider, config).run(
        pdf,
        force_refresh=True,
        user_policy_type=case.user_policy_type,
        user_document_type=case.user_document_type,
    )


def test_bare_runner_reads_an_over_default_pdf_when_the_config_allows_more(bare_env) -> None:
    pdf = _padded_case_pdf(PAGE_LIMIT_CASE, OVER_DEFAULT_PAGES)
    assert len(pypdf.PdfReader(io.BytesIO(pdf)).pages) == OVER_DEFAULT_PAGES
    provider = _case_provider(PAGE_LIMIT_CASE)

    data, _usage, error = _run_case(
        pdf, provider, ExtractorConfig(max_pages=60, max_model_pages=60)
    )

    assert error is None
    assert data is not None
    assert provider.unexpected == []
    assert provider.uploaded == [pdf]
    assert provider.unused_responses() == {}


def test_bare_runner_refuses_an_over_default_pdf_with_the_default_config(bare_env) -> None:
    pdf = _padded_case_pdf(PAGE_LIMIT_CASE, OVER_DEFAULT_PAGES)
    provider = _case_provider(PAGE_LIMIT_CASE)

    data, usage, error = _run_case(pdf, provider, None)

    assert data is None
    assert usage == {"source": "error", "cost": 0}
    assert error == OVER_DEFAULT_REFUSAL
    assert provider.uploaded == []
    assert provider.requests == []


def test_bare_runner_gives_the_sandbox_the_configured_limits(bare_env, monkeypatch) -> None:
    reads: list[dict] = []
    children: list[tuple[dict, object]] = []
    real_read_pdf = ops.read_pdf
    real_run = sandbox.subprocess.run

    def spy_read_pdf(content, **kwargs):
        reads.append(kwargs)
        return real_read_pdf(content, **kwargs)

    def spy_run(argv, **kwargs):
        children.append((json.loads(argv[-1]), kwargs["timeout"]))
        return real_run(argv, **kwargs)

    monkeypatch.setattr(ops, "read_pdf", spy_read_pdf)
    monkeypatch.setattr(sandbox.subprocess, "run", spy_run)
    config = ExtractorConfig(
        max_pages=20,
        max_file_bytes=1_000_000,
        pdf_sandbox_timeout_seconds=45,
        pdf_sandbox_max_memory_mb=512,
    )
    pdf = _padded_case_pdf(PAGE_LIMIT_CASE, 11)

    data, _usage, error = _run_case(pdf, _case_provider(PAGE_LIMIT_CASE), config)

    assert error is None
    assert reads == [
        {
            "max_pages": 20,
            "page_char_budget": EXTRACTED_TEXT_CHAR_BUDGET,
            "timeout_seconds": 45,
            "max_memory_mb": 512,
        }
    ]
    selected = data["extraction_audit"]["packet_triage"]["selected_pages"]
    assert len(selected) == config.max_model_pages
    assert children == [
        (
            {
                "max_pages": 20,
                "text_pages": None,
                "page_chars": EXTRACTED_TEXT_CHAR_BUDGET,
                "cpu_seconds": 45,
                "memory_bytes": 512 * 1024 * 1024,
            },
            45,
        ),
        (
            {
                "page_indices": [page - 1 for page in selected],
                "max_file_bytes": 1_000_000,
                "cpu_seconds": 45,
                "memory_bytes": 512 * 1024 * 1024,
            },
            45,
        ),
    ]
