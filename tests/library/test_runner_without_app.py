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

import socket

import pytest

from core.application.usage_service import UsageService
from policyextract.config import ExtractorConfig
from policyextract.hooks import NullObserver, UnlimitedUsageMeter
from policyextract.pipeline.runner import ExtractionPipeline
from policyextract.providers.base import OpaqueDocumentReference
from tests.library.support.replay_provider import REPLAY_DOCUMENT_TOKEN, ReplayProvider
from tests.library.support.synthetic_pdf import build_text_pdf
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


def _bare_pipeline(provider: ReplayProvider) -> ExtractionPipeline:
    return ExtractionPipeline(
        provider,
        usage_meter=UnlimitedUsageMeter(pricing=_production_pricing()),
        observer=NullObserver(),
        cache=None,
        config=ExtractorConfig(),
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
