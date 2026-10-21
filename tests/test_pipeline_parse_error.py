from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import modules.extraction.pipeline as pipeline_module
from core.database import ExtractionRun
from modules.extraction.pipeline import ExtractionPipeline
from modules.extraction.provider import (
    OpaqueDocumentReference,
    StructuredGenerationResult,
    TokenUsage,
)

# Pipeline tests drive placeholder bytes; real protection is covered by
# tests/test_identifier_protection.py.
pytestmark = pytest.mark.usefixtures("passthrough_identifier_protection")


@pytest.fixture
def pipeline(mock_db_session):
    return ExtractionPipeline(session=mock_db_session, provider=MagicMock())


class TestPipelineParseError:
    def test_oversize_pdf_rejected_before_cache_or_provider(self, pipeline):
        with (
            patch.object(pipeline_module, "PdfProcessor") as processor,
            patch.object(pipeline_module, "ExtractionCache") as cache,
        ):
            processor.return_value.get_page_count.return_value = 11
            data, usage, error = pipeline.run(b"%PDF-oversize")
        assert data is None
        assert usage["cost"] == 0
        assert "contains 11 pages" in error
        assert "maximum is 10 pages" in error
        cache.assert_not_called()
        assert not pipeline._provider.mock_calls

    @patch("modules.extraction.pipeline.ExtractionCache")
    @patch("modules.extraction.pipeline.PdfProcessor")
    @patch("modules.extraction.pipeline.resolve_routing")
    def test_parse_error_returns_tuple_without_exception(
        self,
        mock_resolve_routing,
        mock_pdf_cls,
        mock_cache_cls,
        pipeline,
    ):
        from modules.extraction.document_routing import RoutingDecision

        mock_processor = MagicMock()
        mock_processor.get_hash.return_value = "abc123"
        mock_processor.get_page_count.return_value = 2
        mock_processor.early_page_text_lower.return_value = "carrier text"
        mock_processor.early_page_text.return_value = "carrier text"
        mock_pdf_cls.return_value = mock_processor

        mock_cache = MagicMock()
        mock_cache.get.return_value = None
        mock_cache_cls.return_value = mock_cache

        mock_resolve_routing.return_value = RoutingDecision(
            classification={
                "document_type": "declarations_page",
                "policy_type": "commercial_auto",
                "confidence": "high",
            },
            scoped_policy_type="commercial_auto",
            extraction_goal="full_policy",
            extractable=True,
            skip_reason="text_hints",
        )

        transport = pipeline._provider
        transport.upload_document.return_value = OpaqueDocumentReference("document-mock")
        transport.last_call_retries.return_value = 0
        transport.retries_for.return_value = 0
        transport.generate_structured.return_value = StructuredGenerationResult(
            text="not valid json",
            usage=TokenUsage(
                input_tokens=10,
                cached_input_tokens=0,
                output_tokens=5,
                total_tokens=15,
            ),
        )

        data, usage, error_msg = pipeline.run(
            b"%PDF-mock-bytes",
            force_refresh=True,
        )

        assert data is None
        assert error_msg == "Extraction Parse Error"
        assert usage is not None
        assert usage.get("duration_ms") is not None


class FakeClock:
    """Deterministic stand-in for the pipeline module's monotonic clock."""

    def __init__(self, ticks):
        self._ticks = iter(ticks)
        self._last = 0.0

    def perf_counter(self):
        self._last = next(self._ticks, self._last)
        return self._last


SUCCESS_CLOCK_TICKS = [
    0.000,
    0.010,
    0.020,  # cache_lookup: 10ms
    0.045,
    0.070,  # gemini_context: 25ms
    0.110,
    0.150,  # routing: 40ms
    0.450,
    0.750,  # invocation: 300ms
    0.755,
    0.760,  # response_parse: 5ms
    0.768,
    0.776,  # postprocess: 8ms
    0.780,
    0.792,  # assembly: 12ms (context is retained through assembly)
    0.795,
    0.798,  # local_cache_save: 3ms
    0.803,
    0.807,  # gemini_file_cleanup: 4ms (after cache save)
]


def _run_instrumented_pipeline(
    pipeline,
    *,
    ticks=SUCCESS_CLOCK_TICKS,
    uploaded_file=None,
    delete_error=None,
    invoke_error=None,
    cache_save_error=None,
    retries_error=None,
):
    from modules.extraction.document_routing import RoutingDecision

    transport = MagicMock()
    transport.upload_document.return_value = uploaded_file
    transport.delete_document.side_effect = delete_error
    transport.provider_file_name.return_value = "files/orphaned-mock"
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    transport.retries_for.side_effect = retries_error

    processor = MagicMock()
    processor.get_hash.return_value = "abc123"
    processor.get_page_count.return_value = 2
    processor.early_page_text_lower.return_value = "carrier text"
    processor.early_page_text.return_value = "carrier text"

    decision = RoutingDecision(
        classification={
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        scoped_policy_type="commercial_auto",
        extraction_goal="full_policy",
        extractable=True,
        skip_reason="text_hints",
    )

    cache = MagicMock()
    cache.get.return_value = None
    cache.save.side_effect = cache_save_error

    client = MagicMock()
    with (
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch("modules.extraction.pipeline.resolve_routing", return_value=decision),
        patch(
            "modules.extraction.pipeline.routing_needs_llm_classifier",
            return_value=False,
        ),
        patch("modules.extraction.pipeline.get_product_profile", return_value=None),
        patch(
            "modules.extraction.pipeline.get_cached_registry_json",
            return_value="{}",
        ),
        patch(
            "modules.extraction.pipeline.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
        ),
        patch(
            "modules.extraction.pipeline.invoke_extraction",
            return_value=StructuredGenerationResult(text='{"policy": {}}'),
            side_effect=invoke_error,
        ),
        patch(
            "modules.extraction.pipeline.parse_json_response",
            return_value={"policy": {"policy_number": "P-1"}},
        ),
        patch("modules.extraction.pipeline.apply_parsed_extraction", return_value=None),
        patch(
            "modules.extraction.pipeline.assemble_extraction_result",
            return_value={
                "classification": {"policy_type": "commercial_auto"},
                "coverages": [],
            },
        ),
        patch(
            "modules.extraction.pipeline.collect_coverage_text_signals",
            return_value=[],
        ),
        patch(
            "modules.extraction.pipeline.audit_coverage_signal_gaps",
            return_value=[],
        ),
        patch("modules.extraction.pipeline.build_field_evidence", return_value={}),
        patch.object(pipeline_module, "time", FakeClock(ticks)),
    ):
        pipeline._provider = transport
        data, usage, error = pipeline.run(b"%PDF-mock-bytes", force_refresh=True)
    return data, usage, error, transport, client


def _steps_by_name(steps_json):
    return {step["name"]: step for step in steps_json}


class TestPipelineDiagnosticStages:
    def test_pipeline_records_declared_stage_durations_without_changing_transport_calls(
        self, pipeline, mock_db_session
    ):
        uploaded_file = OpaqueDocumentReference("document-mock-upload")
        data, usage, error, transport, _client = _run_instrumented_pipeline(
            pipeline,
            uploaded_file=uploaded_file,
        )

        assert error is None
        assert data["classification"] == {"policy_type": "commercial_auto"}
        assert usage is not None

        saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
        steps = _steps_by_name(saved.steps_json)
        assert steps["validated"]["status"] == "success"
        assert "duration_ms" not in steps["validated"]
        expected_durations = {
            "cache_lookup": 10,
            "gemini_context": 25,
            "routing": 40,
            "invocation": 300,
            "response_parse": 5,
            "postprocess": 8,
            "assembly": 12,
            "local_cache_save": 3,
        }
        for name, duration in expected_durations.items():
            step = steps[name]
            assert step["duration_ms"] == duration
            assert isinstance(step["duration_ms"], int)
            assert step["duration_ms"] >= 0
        assert steps["completed"]["status"] == "success"
        step_names = [step["name"] for step in saved.steps_json]
        assert step_names.index("gemini_file_cleanup") < step_names.index("completed")

        transport.upload_document.assert_called_once_with(b"%PDF-mock-bytes")
        transport.get_reusable_cache.assert_not_called()
        transport.create_cache.assert_not_called()
        transport.save_cache_metadata.assert_not_called()
        transport.delete_document.assert_called_once_with(uploaded_file)

    def test_pipeline_records_uploaded_context_and_uploaded_file_cleanup(
        self, pipeline, mock_db_session
    ):
        uploaded_file = OpaqueDocumentReference("document-mock-upload")
        data, _usage, error, transport, _client = _run_instrumented_pipeline(
            pipeline, uploaded_file=uploaded_file
        )

        assert error is None
        saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
        steps = _steps_by_name(saved.steps_json)
        assert steps["gemini_context"] == {
            "name": "gemini_context",
            "status": "uploaded",
            "duration_ms": 25,
        }
        transport.upload_document.assert_called_once()
        cleanup = steps["gemini_file_cleanup"]
        assert set(cleanup) == {"name", "status", "duration_ms"}
        assert cleanup["status"] == "success"
        assert isinstance(cleanup["duration_ms"], int)
        assert cleanup["duration_ms"] >= 0
        transport.delete_document.assert_called_once_with(uploaded_file)

    def test_failed_upload_deletion_records_failed_cleanup_step(self, pipeline, mock_db_session):
        data, _usage, error, transport, _client = _run_instrumented_pipeline(
            pipeline,
            uploaded_file=OpaqueDocumentReference("document-mock-upload"),
            delete_error=RuntimeError("delete failed"),
        )

        assert error is None
        saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
        steps = _steps_by_name(saved.steps_json)
        cleanup = steps["gemini_file_cleanup"]
        assert set(cleanup) == {"name", "status", "duration_ms"}
        assert cleanup["status"] == "failed"
        transport.delete_document.assert_called_once()
        # The provider's file id (not document content) is kept for a manual sweep.
        transport.provider_file_name.assert_called_once_with(
            OpaqueDocumentReference("document-mock-upload")
        )
        from core.database import AppEvent

        warned = (
            mock_db_session.query(AppEvent)
            .filter(AppEvent.event_name == "gemini_file_cleanup_failed")
            .all()
        )
        assert len(warned) == 1
        assert warned[0].metadata_json["provider_file_name"] == "files/orphaned-mock"
        assert warned[0].correlation_id == saved.correlation_id

    def test_success_survives_lifecycle_session_failure_after_cleanup(
        self, pipeline, mock_db_session, monkeypatch
    ):
        real_get = mock_db_session.get

        def fail_extraction_run_lookup(entity, identifier, *args, **kwargs):
            if entity is ExtractionRun:
                raise RuntimeError("injected lifecycle session failure")
            return real_get(entity, identifier, *args, **kwargs)

        monkeypatch.setattr(mock_db_session, "get", fail_extraction_run_lookup)
        data, _usage, error, transport, _client = _run_instrumented_pipeline(
            pipeline,
            uploaded_file=OpaqueDocumentReference("document-mock-upload"),
        )

        assert error is None
        assert data["classification"] == {"policy_type": "commercial_auto"}
        transport.delete_document.assert_called_once_with(
            OpaqueDocumentReference("document-mock-upload")
        )


def test_soft_time_limit_escapes_the_pipeline(pipeline):
    """The worker's soft limit must reach the executor, not become an error result."""
    import pytest

    with pytest.raises(pipeline_module.SoftTimeLimitExceeded):
        _run_instrumented_pipeline(
            pipeline,
            uploaded_file=SimpleNamespace(name="files/mock"),
            invoke_error=pipeline_module.SoftTimeLimitExceeded(),
        )


def test_soft_time_limit_escapes_best_effort_handlers(pipeline):
    """A soft limit during the cache save must not turn into a successful result."""
    import pytest

    with pytest.raises(pipeline_module.SoftTimeLimitExceeded):
        _run_instrumented_pipeline(
            pipeline,
            uploaded_file=SimpleNamespace(name="files/mock"),
            cache_save_error=pipeline_module.SoftTimeLimitExceeded(),
        )


def test_soft_time_limit_escapes_retry_bookkeeping(pipeline):
    """The best-effort retry lookups must not swallow the soft limit either."""
    import pytest

    with pytest.raises(pipeline_module.SoftTimeLimitExceeded):
        _run_instrumented_pipeline(
            pipeline,
            uploaded_file=SimpleNamespace(name="files/mock"),
            retries_error=pipeline_module.SoftTimeLimitExceeded(),
        )
