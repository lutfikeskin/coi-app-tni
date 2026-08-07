from __future__ import annotations

import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from core.application import document_core_shadow as shadow
from core.logger import logger
from core.telemetry import log_event
from core.document_intelligence_contracts import (
    DocumentPage,
    DocumentRepresentation,
    ProcessorIdentity,
    SourceDocument,
    SourceDocumentInput,
)
from core.extraction_service import ExtractionService
from core.platform.config import RuntimeSettings, resolve_document_core_mode
from core.platform.runtime import AppRuntime
from core.platform.streamlit_adapter import runtime_settings_from_streamlit
from modules.extraction.document_core_processor import (
    DocumentCoreProcessorError,
    process_document_core,
)
import modules.extraction.document_core_processor as document_core_processor


def _representation(
    source: SourceDocument,
    page_count: int,
    configuration_fingerprint: str = "test-configuration-v1",
) -> DocumentRepresentation:
    return DocumentRepresentation(
        source=source,
        pages=tuple(DocumentPage(number=index) for index in range(1, page_count + 1)),
        processor=ProcessorIdentity("local-test", "1.0", configuration_fingerprint),
    )


def _input(content: bytes = b"safe-test-pdf") -> SourceDocumentInput:
    return SourceDocumentInput(
        source=SourceDocument(sha256=hashlib.sha256(content).hexdigest()),
        content=content,
    )


class _BaselinePdfFacts:
    page_count = 2

    def __init__(self, content: bytes) -> None:
        self.content = content

    def get_page_count(self) -> int:
        return self.page_count


def test_shadow_runner_compares_only_aggregate_page_counts_and_allowlists_telemetry(monkeypatch):
    monkeypatch.setattr(shadow, "PdfProcessor", _BaselinePdfFacts)
    emitted: list[tuple[str, dict]] = []
    processed: list[SourceDocumentInput] = []

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        processed.append(source_input)
        return _representation(source_input.source, 2)

    outcome = shadow.observe_document_core_shadow(
        b"safe-test-pdf",
        process=process,
        emit=lambda name, **kwargs: emitted.append((name, kwargs)),
    )

    assert outcome.status == "success"
    assert outcome.baseline_native_page_count == 2
    assert outcome.document_core_page_count == 2
    assert outcome.page_count_comparison == "match"
    assert len(processed) == 1
    assert emitted == [
        (
            "document_core_shadow_observed",
            {
                "status": "success",
                "duration_ms": outcome.duration_ms,
                "metadata": {
                    "mode": "shadow",
                    "field_comparison": "unavailable",
                    "baseline_native_page_count": 2,
                    "document_core_page_count": 2,
                    "page_count_comparison": "match",
                    "processor_name": "local-test",
                    "processor_version": "1.0",
                    "configuration_fingerprint": "test-configuration-v1",
                    "provider_call_count": 0,
                    "retry_count": 0,
                    "estimated_cost_usd": 0.0,
                },
            },
        )
    ]


def test_shadow_runner_reports_page_count_mismatch_without_field_comparison(monkeypatch):
    monkeypatch.setattr(shadow, "PdfProcessor", _BaselinePdfFacts)
    emitted: list[dict] = []

    outcome = shadow.observe_document_core_shadow(
        b"safe-test-pdf",
        process=lambda source: _representation(source.source, 3),
        emit=lambda _name, **kwargs: emitted.append(kwargs),
    )

    assert outcome.status == "success"
    assert outcome.page_count_comparison == "mismatch"
    assert emitted[0]["metadata"]["field_comparison"] == "unavailable"
    assert set(emitted[0]["metadata"]) == {
        "mode",
        "field_comparison",
        "baseline_native_page_count",
        "document_core_page_count",
        "page_count_comparison",
        "processor_name",
        "processor_version",
        "configuration_fingerprint",
        "provider_call_count",
        "retry_count",
        "estimated_cost_usd",
    }


def test_shadow_log_event_retains_only_valid_named_configuration_fingerprint(monkeypatch):
    monkeypatch.setattr(shadow, "PdfProcessor", _BaselinePdfFacts)
    fingerprint = document_core_processor.CONFIGURATION_FINGERPRINT
    emitted: list[dict] = []
    sink_id = logger.add(lambda message: emitted.append(json.loads(str(message))), format="{message}")
    try:
        shadow.observe_document_core_shadow(
            b"safe-test-pdf",
            process=lambda source: _representation(source.source, 2, fingerprint),
        )
    finally:
        logger.remove(sink_id)

    event = next(payload for payload in emitted if payload.get("event") == "document_core_shadow_observed")
    assert event["metadata"]["configuration_fingerprint"] == fingerprint

    arbitrary = log_event("telemetry_redaction_probe", metadata={"unapproved_digest": fingerprint})
    assert arbitrary["metadata"]["unapproved_digest"] == "[REDACTED]"

    invalid = log_event(
        "telemetry_redaction_probe",
        metadata={"configuration_fingerprint": "z" * 64},
    )
    assert invalid["metadata"]["configuration_fingerprint"] == "[REDACTED]"


def test_shadow_runner_contains_processing_and_telemetry_failures(monkeypatch):
    monkeypatch.setattr(shadow, "PdfProcessor", _BaselinePdfFacts)
    attempts: list[SourceDocumentInput] = []

    def failed_process(source: SourceDocumentInput) -> DocumentRepresentation:
        attempts.append(source)
        raise RuntimeError("policy POL-123456 must not be logged")

    outcome = shadow.observe_document_core_shadow(
        b"safe-test-pdf",
        process=failed_process,
        emit=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )

    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.DOCUMENT_CORE_PROCESSING_FAILED
    assert outcome.baseline_native_page_count is None
    assert len(attempts) == 1


def test_shadow_failure_telemetry_has_only_safe_failure_fields(monkeypatch):
    monkeypatch.setattr(shadow, "PdfProcessor", _BaselinePdfFacts)
    emitted: list[dict] = []

    outcome = shadow.observe_document_core_shadow(
        b"document text and policy POL-123456",
        process=lambda _source: (_ for _ in ()).throw(ValueError("unsafe error")),
        emit=lambda _name, **kwargs: emitted.append(kwargs),
    )

    assert emitted == [
        {
            "status": "failure",
            "duration_ms": outcome.duration_ms,
            "metadata": {
                "mode": "shadow",
                "failure_code": "document_core_processing_failed",
            },
        }
    ]


def test_extraction_service_disabled_preserves_baseline_call_and_tuple(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": "baseline"}, {"usage": 1}, None)
    baseline_calls: list[tuple[tuple, dict]] = []
    shadow_calls: list[bytes] = []

    def baseline(*args, **kwargs):
        baseline_calls.append((args, kwargs))
        return result

    monkeypatch.setattr(extraction_service, "process_pdf", baseline)
    service = ExtractionService(
        object(),
        shadow_runner=lambda content, **_kwargs: shadow_calls.append(content),
    )

    assert service.process_pdf(b"document", "key", force_refresh=True) is result
    assert len(baseline_calls) == 1
    assert shadow_calls == []


def test_extraction_service_shadows_once_after_success_and_never_changes_result(monkeypatch):
    import core.extraction_service as extraction_service

    result = ({"policy": "baseline"}, {"usage": 1}, None)
    calls = {"baseline": 0, "shadow": 0}
    monkeypatch.setattr(
        extraction_service,
        "process_pdf",
        lambda *_args, **_kwargs: calls.__setitem__("baseline", calls["baseline"] + 1) or result,
    )
    service = ExtractionService(
        object(),
        document_core_mode="shadow",
        shadow_runner=lambda _content, **_kwargs: calls.__setitem__(
            "shadow", calls["shadow"] + 1
        ),
    )

    assert service.process_pdf(b"document", "key") is result
    assert calls == {"baseline": 1, "shadow": 1}


def test_extraction_service_does_not_shadow_baseline_error_or_shadow_failure(monkeypatch):
    import core.extraction_service as extraction_service

    error_result = (None, {"usage": 1}, "baseline failed")
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_args, **_kwargs: error_result)
    no_shadow = ExtractionService(
        object(),
        document_core_mode="shadow",
        shadow_runner=lambda _content, **_kwargs: pytest.fail("shadowed"),
    )
    assert no_shadow.process_pdf(b"document", "key") is error_result

    success_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_args, **_kwargs: success_result)
    failed_shadow = ExtractionService(
        object(),
        document_core_mode="shadow",
        shadow_runner=lambda _content, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("shadow failed")
        ),
    )
    assert failed_shadow.process_pdf(b"document", "key") is success_result


def test_document_core_mode_configuration_and_streamlit_ignore_session_state(monkeypatch):
    assert RuntimeSettings.from_env({}).document_core_mode == "disabled"
    assert RuntimeSettings.from_env({"DOCUMENT_CORE_MODE": " SHADOW "}).document_core_mode == "shadow"
    with pytest.raises(ValueError, match="DOCUMENT_CORE_MODE"):
        resolve_document_core_mode({"DOCUMENT_CORE_MODE": "enabled"})

    monkeypatch.delenv("DOCUMENT_CORE_MODE", raising=False)
    fake_st = SimpleNamespace(
        session_state={"DOCUMENT_CORE_MODE": "shadow"},
        secrets={"DOCUMENT_CORE_MODE": "disabled"},
    )
    assert runtime_settings_from_streamlit(fake_st).document_core_mode == "disabled"
    fake_st.secrets["DOCUMENT_CORE_MODE"] = "shadow"
    assert runtime_settings_from_streamlit(fake_st).document_core_mode == "shadow"


def test_runtime_and_job_executor_propagate_document_core_mode(mock_db_session, monkeypatch):
    runtime = AppRuntime(
        engine=mock_db_session.get_bind(),
        settings=RuntimeSettings(document_core_mode="shadow"),
    )
    assert runtime.extraction(mock_db_session).document_core_mode == "shadow"
    assert runtime.extraction_job_executor().document_core_mode == "shadow"

    import core.application.extraction_jobs as extraction_jobs

    received: dict[str, object] = {}

    class FakeExtractionService:
        def __init__(self, session, *, document_core_mode: str) -> None:
            received["session"] = session
            received["mode"] = document_core_mode

        def process_pdf(self, *_args, **_kwargs):
            return (None, {}, None)

    monkeypatch.setattr(extraction_jobs, "ExtractionService", FakeExtractionService)
    executor = runtime.extraction_job_executor()
    executor._run_extraction(
        mock_db_session,
        b"document",
        force_refresh=False,
        user_policy_type=None,
        correlation_id="not-logged-here",
    )
    assert received == {"session": mock_db_session, "mode": "shadow"}


def test_document_core_processor_is_local_and_normalizes_geometry(monkeypatch):
    class FakePage:
        rect = SimpleNamespace(width=100, height=200)

        def get_text(self, kind):
            if kind == "text":
                return "one two"
            if kind == "words":
                return [(10, 20, 50, 80, "one"), (55, 20, 90, 80, "two")]
            if kind == "blocks":
                return [object()]
            raise AssertionError(kind)

    class FakeDocument:
        page_count = 1

        def load_page(self, index):
            assert index == 0
            return FakePage()

        def close(self):
            self.closed = True

    fake_document = FakeDocument()
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_kwargs: fake_document))
    monkeypatch.setattr(
        "modules.extraction.document_core_processor.importlib.metadata.version",
        lambda _name: "test-pymupdf",
    )

    representation = process_document_core(_input())

    assert representation.processor is not None
    assert representation.processor.implementation_name == "pymupdf"
    assert representation.pages[0].regions[0].bounds == (0.1, 0.1, 0.5, 0.4)
    assert representation.pages[0].text_quality.text_poor is True
    assert fake_document.closed is True


def test_document_core_processor_rejects_oversize_input_before_opening_pdf(monkeypatch):
    monkeypatch.setattr(document_core_processor, "MAX_DOCUMENT_CORE_INPUT_BYTES", 4)
    monkeypatch.setitem(
        sys.modules,
        "fitz",
        SimpleNamespace(open=lambda **_kwargs: pytest.fail("oversize input must not be opened")),
    )

    with pytest.raises(DocumentCoreProcessorError, match="configured byte limit"):
        process_document_core(_input(b"12345"))


def test_document_core_processor_rejects_oversize_page_count_before_loading_pages(monkeypatch):
    class FakeDocument:
        page_count = 2
        closed = False

        def load_page(self, _index):
            pytest.fail("oversize document must not load pages")

        def close(self):
            self.closed = True

    document = FakeDocument()
    monkeypatch.setattr(document_core_processor, "MAX_DOCUMENT_CORE_PAGES", 1)
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_kwargs: document))

    with pytest.raises(DocumentCoreProcessorError, match="configured page limit"):
        process_document_core(_input())
    assert document.closed is True


def test_document_core_processor_rejects_text_before_word_or_region_retention(monkeypatch):
    class FakePage:
        rect = SimpleNamespace(width=100, height=200)

        def get_text(self, kind):
            if kind == "text":
                return "too much"
            pytest.fail(f"text limit must stop before {kind} extraction")

    class FakeDocument:
        page_count = 1
        closed = False

        def load_page(self, index):
            assert index == 0
            return FakePage()

        def close(self):
            self.closed = True

    document = FakeDocument()
    monkeypatch.setattr(document_core_processor, "MAX_DOCUMENT_CORE_NATIVE_TEXT_CHARACTERS_PER_PAGE", 4)
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_kwargs: document))

    with pytest.raises(DocumentCoreProcessorError, match="configured native text limit"):
        process_document_core(_input())
    assert document.closed is True


def test_document_core_processor_rejects_word_regions_before_constructing_regions(monkeypatch):
    class FakePage:
        rect = SimpleNamespace(width=100, height=200)

        def get_text(self, kind):
            if kind == "text":
                return "safe"
            if kind == "words":
                return [(10, 20, 50, 80, "one"), (55, 20, 90, 80, "two")]
            pytest.fail("word limit must stop before block extraction")

    class FakeDocument:
        page_count = 1
        closed = False

        def load_page(self, index):
            assert index == 0
            return FakePage()

        def close(self):
            self.closed = True

    document = FakeDocument()
    monkeypatch.setattr(document_core_processor, "MAX_DOCUMENT_CORE_WORD_REGIONS_PER_PAGE", 1)
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_kwargs: document))

    with pytest.raises(DocumentCoreProcessorError, match="configured word region limit"):
        process_document_core(_input())
    assert document.closed is True


def test_document_core_processor_contains_malformed_pdf_errors(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "fitz",
        SimpleNamespace(open=lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("bad pdf"))),
    )

    with pytest.raises(DocumentCoreProcessorError, match="unsupported or malformed PDF"):
        process_document_core(_input())


def test_bounded_processor_failure_is_contained_by_the_real_shadow_entry_point(monkeypatch):
    monkeypatch.setattr(shadow, "PdfProcessor", _BaselinePdfFacts)
    monkeypatch.setitem(
        sys.modules,
        "fitz",
        SimpleNamespace(open=lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("malformed PDF"))),
    )
    emitted: list[dict] = []

    outcome = shadow.observe_document_core_shadow(
        b"safe-test-pdf",
        process=process_document_core,
        emit=lambda _name, **kwargs: emitted.append(kwargs),
    )

    assert outcome.status == "failure"
    assert outcome.failure_code == shadow.DOCUMENT_CORE_PROCESSING_FAILED
    assert emitted[0]["metadata"] == {
        "mode": "shadow",
        "failure_code": shadow.DOCUMENT_CORE_PROCESSING_FAILED,
    }


def test_extraction_service_default_shadow_uses_bounded_processor(monkeypatch):
    import core.extraction_service as extraction_service

    class FakeDocument:
        page_count = 2
        closed = False

        def load_page(self, _index):
            pytest.fail("bounded processor must reject before loading pages")

        def close(self):
            self.closed = True

    document = FakeDocument()
    baseline_result = ({"baseline": True}, {}, None)
    monkeypatch.setattr(extraction_service, "process_pdf", lambda *_args, **_kwargs: baseline_result)
    monkeypatch.setattr(shadow, "PdfProcessor", _BaselinePdfFacts)
    monkeypatch.setattr(document_core_processor, "MAX_DOCUMENT_CORE_PAGES", 1)
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(open=lambda **_kwargs: document))

    service = ExtractionService(object(), document_core_mode="shadow")

    assert service.process_pdf(b"safe-test-pdf", "key") is baseline_result
    assert document.closed is True
