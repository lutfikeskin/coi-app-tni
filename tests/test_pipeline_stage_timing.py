"""Focused tests for pipeline step duration_ms telemetry (cleanup Packet 4)."""

from unittest.mock import MagicMock

from core.application.extraction_runs import ExtractionRunService
from core.database import ExtractionRun
from modules.extraction.extraction_types import ExtractionContext
from modules.extraction.pipeline import GeminiExtractionPipeline


def _ctx(*, run_id: int = 1) -> ExtractionContext:
    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="a" * 64)
    ctx.extraction_run_id = run_id
    return ctx


def test_record_run_step_computes_duration_ms_from_mark(mock_db_session, monkeypatch):
    pipeline = GeminiExtractionPipeline(api_key="dummy", session=mock_db_session)
    pipeline.run_service = MagicMock()
    ctx = _ctx()
    ctx._pipeline_step_mark = 1000.0
    monkeypatch.setattr("modules.extraction.pipeline.time.perf_counter", lambda: 1000.125)

    pipeline._record_run_step(ctx, "cache_lookup", "miss")

    pipeline.run_service.record_pipeline_step.assert_called_once_with(
        1,
        "cache_lookup",
        "miss",
        duration_ms=125,
        metadata=None,
    )
    assert ctx._pipeline_step_mark == 1000.125


def test_record_run_step_forwards_explicit_duration_ms(mock_db_session, monkeypatch):
    pipeline = GeminiExtractionPipeline(api_key="dummy", session=mock_db_session)
    pipeline.run_service = MagicMock()
    ctx = _ctx()
    ctx._pipeline_step_mark = 1000.0
    monkeypatch.setattr("modules.extraction.pipeline.time.perf_counter", lambda: 1000.5)

    pipeline._record_run_step(ctx, "invocation", "success", duration_ms=42)

    pipeline.run_service.record_pipeline_step.assert_called_once_with(
        1,
        "invocation",
        "success",
        duration_ms=42,
        metadata=None,
    )


def test_record_run_step_omits_duration_when_mark_missing(mock_db_session):
    pipeline = GeminiExtractionPipeline(api_key="dummy", session=mock_db_session)
    pipeline.run_service = MagicMock()
    ctx = _ctx()

    pipeline._record_run_step(ctx, "validated", "success")

    pipeline.run_service.record_pipeline_step.assert_called_once_with(
        1,
        "validated",
        "success",
        duration_ms=None,
        metadata=None,
    )
    assert getattr(ctx, "_pipeline_step_mark", None) is not None


def test_record_run_step_persists_nonnegative_duration_in_steps_json(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_stage_timing",
        document_sha256="b" * 64,
        requested_policy_type="commercial_auto",
    )
    pipeline = GeminiExtractionPipeline(api_key="dummy", session=mock_db_session)
    pipeline.run_service = runs
    ctx = _ctx(run_id=run.id)
    ctx._pipeline_step_mark = __import__("time").perf_counter()

    pipeline._record_run_step(ctx, "cache_lookup", "miss", metadata={"source": "default"})

    saved = mock_db_session.get(ExtractionRun, run.id)
    step = saved.steps_json[-1]
    assert step["name"] == "cache_lookup"
    assert step["status"] == "miss"
    assert isinstance(step["duration_ms"], int)
    assert step["duration_ms"] >= 0
    assert step["metadata"] == {"source": "default"}


def test_record_run_step_metadata_allowlist_unchanged(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_stage_timing_meta",
        document_sha256="c" * 64,
        requested_policy_type=None,
    )
    pipeline = GeminiExtractionPipeline(api_key="dummy", session=mock_db_session)
    pipeline.run_service = runs
    ctx = _ctx(run_id=run.id)
    ctx._pipeline_step_mark = __import__("time").perf_counter()

    pipeline._record_run_step(
        ctx,
        "routing",
        "success",
        metadata={
            "routing_source": "text_hints",
            "goal": "full_policy",
            "prompt_text": "SECRET",
            "raw_pdf": "SECRET",
        },
    )

    saved = mock_db_session.get(ExtractionRun, run.id)
    meta = saved.steps_json[-1]["metadata"]
    assert meta == {"routing_source": "text_hints", "goal": "full_policy"}
    assert "prompt_text" not in meta
    assert "raw_pdf" not in meta
