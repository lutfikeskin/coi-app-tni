from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import modules.extraction.pipeline as pipeline_module
from core.database import ExtractionRun
from modules.extraction.pipeline import ExtractionPipeline
from modules.extraction.provider import (
    OpaqueCacheReference,
    OpaqueDocumentReference,
    StructuredGenerationResult,
    TokenUsage,
)


@pytest.fixture
def pipeline(mock_db_session):
    return ExtractionPipeline(session=mock_db_session, provider=MagicMock())


class TestPipelineParseError:
    def test_oversize_pdf_rejected_before_cache_or_provider(
        self, pipeline, passthrough_identifier_protection
    ):
        with patch.object(pipeline_module, "PdfProcessor") as processor, patch.object(
            pipeline_module, "ExtractionCache"
        ) as cache:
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
        passthrough_identifier_protection,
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
        transport.get_reusable_cache.return_value = None
        transport.upload_document.return_value = OpaqueDocumentReference(
            "document-mock"
        )
        transport.create_cache.return_value = None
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


        with patch.object(pipeline, "_should_attempt_cache", return_value=False):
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
    0.010, 0.020,  # cache_lookup: 10ms
    0.045, 0.070,  # gemini_context: 25ms
    0.110, 0.150,  # routing: 40ms
    0.450, 0.750,  # invocation: 300ms
    0.755, 0.760,  # response_parse: 5ms
    0.768, 0.776,  # postprocess: 8ms
    0.780, 0.792,  # assembly: 12ms (context is retained through assembly)
    0.795, 0.798,  # local_cache_save: 3ms
    0.803, 0.807,  # gemini_file_cleanup: 4ms (after cache save)
]


def _run_instrumented_pipeline(
    pipeline,
    *,
    ticks=SUCCESS_CLOCK_TICKS,
    reusable_cache=None,
    uploaded_file=None,
    created_cache=None,
    delete_error=None,
    attempt_cache=True,
):
    from modules.extraction.document_routing import RoutingDecision

    transport = MagicMock()
    transport.get_reusable_cache.return_value = reusable_cache
    transport.upload_document.return_value = uploaded_file
    transport.create_cache.return_value = created_cache
    transport.delete_document.side_effect = delete_error
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0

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
    cache.is_marked_non_cacheable.return_value = False

    client = MagicMock()
    with patch(
        "modules.extraction.pipeline.ExtractionCache", return_value=cache
    ), patch(
        "modules.extraction.pipeline.PdfProcessor", return_value=processor
    ), patch(
        "modules.extraction.pipeline.resolve_routing", return_value=decision
    ), patch(
        "modules.extraction.pipeline.routing_needs_llm_classifier",
        return_value=False,
    ), patch(
        "modules.extraction.pipeline.get_product_profile", return_value=None
    ), patch(
        "modules.extraction.pipeline.get_cached_registry_json",
        return_value="{}",
    ), patch(
        "modules.extraction.pipeline.build_carrier_context",
        return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
    ), patch(
        "modules.extraction.pipeline.invoke_extraction",
        return_value=StructuredGenerationResult(text='{"policy": {}}'),
    ), patch(
        "modules.extraction.pipeline.parse_json_response",
        return_value={"policy": {"policy_number": "P-1"}},
    ), patch(
        "modules.extraction.pipeline.apply_parsed_extraction", return_value=None
    ), patch(
        "modules.extraction.pipeline.VariantTracker"
    ) as variant_cls, patch(
        "modules.extraction.pipeline.assemble_extraction_result",
        return_value={
            "classification": {"policy_type": "commercial_auto"},
            "coverages": [],
        },
    ), patch(
        "modules.extraction.pipeline.collect_coverage_text_signals",
        return_value=[],
    ), patch(
        "modules.extraction.pipeline.audit_coverage_signal_gaps",
        return_value=[],
    ), patch(
        "modules.extraction.pipeline.build_field_evidence", return_value={}
    ), patch.object(
        pipeline_module, "time", FakeClock(ticks)
    ), patch.object(
        pipeline, "_should_attempt_cache", return_value=attempt_cache
    ):
        variant_cls.return_value.check_and_record.return_value = {
            "status": "known"
        }
        pipeline._provider = transport
        data, usage, error = pipeline.run(b"%PDF-mock-bytes", force_refresh=True)
    return data, usage, error, transport, client


def _steps_by_name(steps_json):
    return {step["name"]: step for step in steps_json}


class TestPipelineDiagnosticStages:
    def test_pipeline_records_declared_stage_durations_without_changing_transport_calls(
        self, pipeline, mock_db_session, passthrough_identifier_protection
    ):
        uploaded_file = OpaqueDocumentReference("document-mock-upload")
        created_cache = OpaqueCacheReference("cache-mock-cache")
        data, usage, error, transport, client = _run_instrumented_pipeline(
            pipeline,
            reusable_cache=None,
            uploaded_file=uploaded_file,
            created_cache=created_cache,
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

        transport.get_reusable_cache.assert_called_once()
        transport.upload_document.assert_called_once_with(b"%PDF-mock-bytes")
        transport.create_cache.assert_called_once_with(uploaded_file)
        transport.save_cache_metadata.assert_called_once()
        save_args = transport.save_cache_metadata.call_args.args
        assert save_args[0] == pipeline_module._provider_cache_identity(
            passthrough_identifier_protection.side_effect(b"%PDF-mock-bytes")
        )
        assert save_args[2] is created_cache
        transport.delete_document.assert_called_once_with(uploaded_file)

    @pytest.mark.parametrize(
        ("scenario", "expected_status"),
        [
            ("reused", "reused"),
            ("created", "created"),
            ("unavailable", "unavailable"),
        ],
    )
    def test_pipeline_records_safe_context_outcomes_and_uploaded_file_cleanup(
        self, pipeline, mock_db_session, scenario, expected_status, passthrough_identifier_protection
    ):
        kwargs = {}
        if scenario == "reused":
            kwargs["reusable_cache"] = OpaqueCacheReference("cache-reused")
        else:
            kwargs["uploaded_file"] = OpaqueDocumentReference("document-mock-upload")
            kwargs["created_cache"] = (
                OpaqueCacheReference("cache-new")
                if scenario == "created"
                else None
            )
        if scenario == "unavailable":
            kwargs["attempt_cache"] = False

        data, _usage, error, transport, client = _run_instrumented_pipeline(
            pipeline, **kwargs
        )

        assert error is None
        saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
        steps = _steps_by_name(saved.steps_json)
        assert steps["gemini_context"] == {
            "name": "gemini_context",
            "status": expected_status,
            "duration_ms": 25,
        }

        if scenario == "reused":
            transport.upload_document.assert_not_called()
            transport.create_cache.assert_not_called()
            transport.delete_document.assert_not_called()
            assert "gemini_file_cleanup" not in steps
        else:
            transport.upload_document.assert_called_once()
            cleanup = steps["gemini_file_cleanup"]
            assert set(cleanup) == {"name", "status", "duration_ms"}
            assert cleanup["name"] == "gemini_file_cleanup"
            assert cleanup["status"] == "success"
            assert isinstance(cleanup["duration_ms"], int)
            assert cleanup["duration_ms"] >= 0
            transport.delete_document.assert_called_once_with(
                kwargs["uploaded_file"]
            )

    def test_failed_upload_deletion_records_failed_cleanup_step(
        self, pipeline, mock_db_session, passthrough_identifier_protection
    ):
        data, _usage, error, transport, client = _run_instrumented_pipeline(
            pipeline,
            uploaded_file=OpaqueDocumentReference("document-mock-upload"),
            created_cache=OpaqueCacheReference("cache-new"),
            delete_error=RuntimeError("delete failed"),
        )

        assert error is None
        saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
        steps = _steps_by_name(saved.steps_json)
        cleanup = steps["gemini_file_cleanup"]
        assert set(cleanup) == {"name", "status", "duration_ms"}
        assert cleanup["status"] == "failed"
        transport.delete_document.assert_called_once()

    def test_success_survives_lifecycle_session_failure_after_cleanup(
        self, pipeline, mock_db_session, monkeypatch, passthrough_identifier_protection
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
            created_cache=OpaqueCacheReference("cache-new"),
        )

        assert error is None
        assert data["classification"] == {"policy_type": "commercial_auto"}
        transport.delete_document.assert_called_once_with(
            OpaqueDocumentReference("document-mock-upload")
        )
