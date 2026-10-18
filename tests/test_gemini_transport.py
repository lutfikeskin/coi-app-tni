from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from core.application.usage_service import UsageService
from core.constants import (
    DEFAULT_DAILY_BUDGET,
    GEMINI_MAX_OUTPUT_TOKENS,
    GEMINI_RESERVED_COST_PER_CALL,
)
from core.database import ApiUsage, get_session
from modules.extraction.extraction_contract import (
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
)
from modules.extraction.gemini_transport import GeminiTransport
from modules.extraction.provider import (
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    TokenUsage,
)


class FakeUsageService:
    def __init__(self, over_budget=False):
        self.session = MagicMock()
        self.over_budget = over_budget
        self.logged = []
        self.reserved = []
        self.released = []

    def is_over_budget(self, daily_limit):
        return self.over_budget

    def log_usage(self, **kwargs):
        self.logged.append(kwargs)
        return SimpleNamespace(**kwargs)

    def reserve_usage(self, **kwargs):
        if self.over_budget:
            return None
        self.reserved.append(kwargs)
        return SimpleNamespace(id=len(self.reserved), **kwargs)

    def settle_usage(self, reservation_id, **kwargs):
        self.logged.append({**kwargs, "reservation_id": reservation_id})
        return SimpleNamespace(**kwargs)

    def release_usage(self, reservation_id):
        self.released.append(reservation_id)


class FakeClient:
    def __init__(self, response=None):
        self.uploaded = SimpleNamespace(name="files/uploaded")
        self.files = MagicMock()
        self.files.upload.return_value = self.uploaded
        self.caches = MagicMock()
        self.models = MagicMock()
        self.models.generate_content.return_value = response or SimpleNamespace(
            text='{"ok": true}',
            usage_metadata=SimpleNamespace(
                prompt_token_count=11,
                cached_content_token_count=7,
                candidates_token_count=5,
                total_token_count=23,
            ),
        )


def _request(**kwargs):
    return StructuredGenerationRequest(
        model=kwargs.pop("model", EXTRACTION_MODEL),
        prompt=kwargs.pop("prompt", "extract this"),
        response_schema=kwargs.pop("response_schema", {"type": "OBJECT"}),
        **kwargs,
    )


def test_transport_constructs_client_only_when_not_injected():
    usage = FakeUsageService()
    injected = FakeClient()
    transport = GeminiTransport(client=injected, usage_service=usage)

    assert transport._client is injected

    with patch("modules.extraction.gemini_transport.genai.Client") as client_cls:
        created = GeminiTransport(api_key="test-key", usage_service=usage)

    client_cls.assert_called_once()
    assert client_cls.call_args.kwargs["api_key"] == "test-key"
    # Default deadline (120 s) applies to every SDK call, in milliseconds.
    assert client_cls.call_args.kwargs["http_options"].timeout == 120_000
    assert created._client is client_cls.return_value


def test_transport_request_timeout_is_configurable(monkeypatch):
    usage = FakeUsageService()

    with patch("modules.extraction.gemini_transport.genai.Client") as client_cls:
        GeminiTransport(api_key="test-key", usage_service=usage, request_timeout_seconds=7)
    assert client_cls.call_args.kwargs["http_options"].timeout == 7_000

    monkeypatch.setenv("GEMINI_REQUEST_TIMEOUT_SECONDS", "45")
    with patch("modules.extraction.gemini_transport.genai.Client") as client_cls:
        GeminiTransport(api_key="test-key", usage_service=usage)
    assert client_cls.call_args.kwargs["http_options"].timeout == 45_000


def test_upload_and_delete_keep_sdk_objects_inside_adapter(tmp_path):
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode="off")

    document = transport.upload_document(b"pdf")
    assert isinstance(document, OpaqueDocumentReference)
    assert document.token.startswith("document_")
    assert not hasattr(document, "name")
    uploaded_path = client.files.upload.call_args.kwargs["file"]
    assert not __import__("os").path.exists(uploaded_path)

    transport.delete_document(document)
    client.files.delete.assert_called_once_with(name="files/uploaded")
    assert document.token not in transport._documents


@pytest.mark.parametrize("cache_mode", ["prefix", "explicit"])
def test_implicit_cache_modes_use_inline_pdf_and_prompt_prefix(cache_mode):
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode=cache_mode)

    document = transport.upload_document(b"pdf-bytes")
    contents, _config = transport._sdk_request_parts(
        _request(document=document, prompt="stable extraction prompt")
    )

    assert contents[0] == "stable extraction prompt"
    assert contents[1].inline_data.data == b"pdf-bytes"
    assert contents[1].inline_data.mime_type == "application/pdf"
    client.files.upload.assert_not_called()
    assert transport.provider_file_name(document) is None

    transport.delete_document(document)
    client.files.delete.assert_not_called()
    assert document.token not in transport._documents


def test_default_cache_mode_preserves_legacy_file_transport():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage)

    document = transport.upload_document(b"pdf")

    assert transport.cache_mode == "off"
    assert transport._documents[document.token].kind == "remote"
    client.files.upload.assert_called_once()


def test_implicit_cache_mode_falls_back_to_file_api_for_large_pdf():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode="implicit")

    with patch("modules.extraction.gemini_transport._INLINE_PDF_MAX_BYTES", 3):
        document = transport.upload_document(b"pdf-too-large")

    uploaded_path = client.files.upload.call_args.kwargs["file"]
    assert not __import__("os").path.exists(uploaded_path)
    contents, _config = transport._sdk_request_parts(
        _request(document=document, prompt="stable extraction prompt")
    )
    assert contents == [client.uploaded, "stable extraction prompt"]
    assert transport.provider_file_name(document) == "files/uploaded"


def test_cache_mode_rejects_unknown_values():
    with pytest.raises(ValueError, match="cache_mode"):
        GeminiTransport(client=FakeClient(), usage_service=FakeUsageService(), cache_mode="bad")


def test_close_clears_documents_and_only_closes_owned_client():
    usage = FakeUsageService()
    injected = MagicMock()
    transport = GeminiTransport(client=injected, usage_service=usage, cache_mode="implicit")
    document = transport.upload_document(b"pdf")
    transport.close()
    assert transport._documents == {}
    injected.close.assert_not_called()
    assert transport.provider_file_name(document) is None

    owned = MagicMock()
    with patch("modules.extraction.gemini_transport.genai.Client", return_value=owned):
        owned_transport = GeminiTransport(api_key="test-key", usage_service=usage)
    owned_transport.close()
    owned.close.assert_called_once_with()


def test_generate_translates_uploaded_document_and_returns_neutral_usage():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode="off")
    document = transport.upload_document(b"pdf")

    result = transport.generate_structured(
        _request(
            model=ROUTING_MODEL,
            prompt="classify",
            response_schema={"type": "OBJECT", "required": ["policy_type"]},
            document=document,
            thinking_level=THINKING_LEVEL,
            request_type="classification",
            correlation_id="corr-1",
        )
    )

    call = client.models.generate_content.call_args.kwargs
    config = call["config"]
    assert call["model"] == ROUTING_MODEL
    assert call["contents"] == [client.uploaded, "classify"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema == {
        "type": "OBJECT",
        "required": ["policy_type"],
    }
    assert config.temperature == 0.0
    assert config.max_output_tokens == GEMINI_MAX_OUTPUT_TOKENS
    assert config.system_instruction == (
        "You are an expert insurance underwriter and data extraction specialist."
    )
    assert config.cached_content is None
    client.caches.create.assert_not_called()
    assert config.thinking_config.thinking_level.value.lower() == THINKING_LEVEL
    assert result.text == '{"ok": true}'
    assert result.model == ROUTING_MODEL
    assert result.usage == TokenUsage(
        input_tokens=11,
        cached_input_tokens=7,
        output_tokens=5,
        total_tokens=23,
    )
    assert result.latency_ms is not None
    assert usage.logged[0]["request_type"] == "classification"
    assert usage.logged[0]["correlation_id"] == "corr-1"


def test_generate_retries_retryable_failures_with_baseline_backoff():
    usage = FakeUsageService()
    response = SimpleNamespace(text="{}", usage_metadata=None)
    client = FakeClient()
    client.models.generate_content.side_effect = [
        RuntimeError("429 rate limit"),
        RuntimeError("503 temporarily unavailable"),
        response,
    ]
    transport = GeminiTransport(client=client, usage_service=usage)

    with patch("modules.extraction.gemini_transport.time.sleep") as sleep:
        result = transport.generate_structured(_request(correlation_id="corr-retry"))

    assert result.text == "{}"
    assert client.models.generate_content.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [1.0, 1.5]
    assert transport.retries_for("corr-retry") == 2
    assert transport.last_call_retries() == 2
    assert usage.logged[0]["status"] == "usage_unavailable"


def test_generate_records_non_retryable_failure_and_rethrows_same_error():
    usage = FakeUsageService()
    error = RuntimeError("invalid request")
    client = FakeClient()
    client.models.generate_content.side_effect = error
    transport = GeminiTransport(client=client, usage_service=usage)

    with pytest.raises(RuntimeError) as raised:
        transport.generate_structured(_request(correlation_id="corr-fail"))

    assert raised.value is error
    assert usage.logged[0]["status"] == "failure"
    # Only the exception class is persisted; raw SDK text never reaches ApiUsage.
    assert usage.logged[0]["error_message"] == "RuntimeError"
    assert "invalid request" not in str(usage.logged[0])
    assert transport.retries_for("corr-fail") == 0


def test_failure_summary_keeps_class_and_code_but_not_text():
    class ProviderError(Exception):
        def __init__(self, message, code):
            super().__init__(message)
            self.code = code

    usage = FakeUsageService()
    client = FakeClient()
    client.models.generate_content.side_effect = ProviderError(
        "request body: policy 123 insured Jane", 400
    )
    transport = GeminiTransport(client=client, usage_service=usage)

    with (
        patch("modules.extraction.gemini_transport.log_event") as log_event,
        pytest.raises(ProviderError),
    ):
        transport.generate_structured(_request(correlation_id="corr-summary"))

    assert usage.logged[0]["error_message"] == "ProviderError 400"
    failed = [call for call in log_event.call_args_list if call.args[0] == "llm_failed"]
    assert failed[0].kwargs["metadata"]["error"] == "ProviderError 400"
    assert "Jane" not in str(log_event.call_args_list)
    assert len(GeminiTransport._error_summary(RuntimeError("x" * 500))) <= 120


def test_retry_metadata_records_error_class_not_text():
    usage = FakeUsageService()
    client = FakeClient()
    client.models.generate_content.side_effect = [
        RuntimeError("429 rate limit for insured Jane Doe"),
        SimpleNamespace(text="{}", usage_metadata=None),
    ]
    transport = GeminiTransport(client=client, usage_service=usage)
    transport._record_telemetry = MagicMock()

    with (
        patch("modules.extraction.gemini_transport.time.sleep"),
        patch("modules.extraction.gemini_transport.log_event") as log_event,
    ):
        transport.generate_structured(_request(correlation_id="corr-retry-meta"))

    metadata = transport._record_telemetry.call_args.kwargs["metadata"]
    assert metadata["error_class"] == "RuntimeError"
    assert "error" not in metadata
    assert "Jane" not in str(metadata)
    assert "Jane" not in str(log_event.call_args_list)


def test_delete_document_keeps_reference_until_provider_confirms():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode="off")
    document = transport.upload_document(b"pdf")

    client.files.delete.side_effect = RuntimeError("permission denied")
    with pytest.raises(RuntimeError):
        transport.delete_document(document)
    assert client.files.delete.call_count == 1  # not retryable: one attempt
    assert document.token in transport._documents
    assert transport.provider_file_name(document) == "files/uploaded"

    client.files.delete.side_effect = [RuntimeError("503 unavailable"), RuntimeError("500"), None]
    with patch("modules.extraction.gemini_transport.time.sleep") as sleep:
        transport.delete_document(document)
    assert client.files.delete.call_count == 4  # 1 + two retryable failures + success
    assert [call.args[0] for call in sleep.call_args_list] == [0.5, 1.0]
    assert document.token not in transport._documents
    assert transport.provider_file_name(document) is None


def test_delete_document_gives_up_after_two_retries():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode="off")
    document = transport.upload_document(b"pdf")
    client.files.delete.side_effect = RuntimeError("503 unavailable")

    with patch("modules.extraction.gemini_transport.time.sleep"), pytest.raises(RuntimeError):
        transport.delete_document(document)

    assert client.files.delete.call_count == 3
    assert document.token in transport._documents


def test_generate_budget_block_is_accounted_without_calling_provider():
    usage = FakeUsageService(over_budget=True)
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage)

    with pytest.raises(Exception, match=r"STOPS: API Daily Quota Exceeded"):
        transport.generate_structured(
            _request(request_type="classification", correlation_id="corr-budget")
        )

    client.models.generate_content.assert_not_called()
    assert usage.logged[0]["status"] == "budget_blocked"
    assert usage.logged[0]["correlation_id"] == "corr-budget"


def test_generate_preserves_success_without_provider_usage_metadata():
    usage = FakeUsageService()
    client = FakeClient(response=SimpleNamespace(text="{}", usage_metadata=None))
    transport = GeminiTransport(client=client, usage_service=usage)

    result = transport.generate_structured(_request())

    assert result.usage is None
    assert result.text == "{}"
    assert usage.logged[0]["status"] == "usage_unavailable"
    # A billable response with missing metrics keeps its conservative estimate.
    assert usage.released == []


def test_neutral_usage_counts_gemini_thought_tokens_as_output():
    usage = GeminiTransport._neutral_usage(
        SimpleNamespace(
            prompt_token_count=11,
            cached_content_token_count=7,
            candidates_token_count=5,
            thoughts_token_count=3,
            total_token_count=26,
        )
    )

    assert usage == TokenUsage(
        input_tokens=11,
        cached_input_tokens=7,
        output_tokens=8,
        total_tokens=26,
    )


def test_provider_invocation_has_no_open_accounting_transaction(mock_db_session):
    client = FakeClient()
    scoped_sessions = []

    def session_factory():
        session = get_session(mock_db_session.get_bind())
        scoped_sessions.append(session)
        return session

    def provider_call(**_kwargs):
        assert scoped_sessions
        assert all(not session.in_transaction() for session in scoped_sessions)
        assert not mock_db_session.in_transaction()
        return SimpleNamespace(
            text="{}",
            usage_metadata=SimpleNamespace(
                prompt_token_count=11,
                cached_content_token_count=7,
                candidates_token_count=5,
                total_token_count=23,
            ),
        )

    client.models.generate_content.side_effect = provider_call
    transport = GeminiTransport(
        client=client,
        usage_service=UsageService(mock_db_session),
        session_factory=session_factory,
    )

    result = transport.generate_structured(_request(correlation_id="corr-boundary"))

    assert result.text == "{}"
    assert len(scoped_sessions) == 2  # budget read, then post-call usage write
    assert all(not session.in_transaction() for session in scoped_sessions)
    assert (
        mock_db_session.query(ApiUsage)
        .filter_by(correlation_id="corr-boundary", status="success")
        .count()
        == 1
    )


def test_budget_block_uses_closed_read_and_fresh_accounting_scopes(
    mock_db_session,
):
    mock_db_session.add(
        ApiUsage(
            model_name=EXTRACTION_MODEL,
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            cached_input_tokens=0,
            cost=DEFAULT_DAILY_BUDGET,
            status="success",
            request_type="test",
            timestamp=datetime.utcnow(),
        )
    )
    mock_db_session.commit()
    client = FakeClient()
    scoped_sessions = []

    def session_factory():
        session = get_session(mock_db_session.get_bind())
        scoped_sessions.append(session)
        return session

    transport = GeminiTransport(
        client=client,
        usage_service=UsageService(mock_db_session),
        session_factory=session_factory,
    )

    with pytest.raises(Exception, match=r"STOPS: API Daily Quota Exceeded"):
        transport.generate_structured(_request(correlation_id="corr-budget-scoped"))

    client.models.generate_content.assert_not_called()
    assert len(scoped_sessions) == 2
    assert all(not session.in_transaction() for session in scoped_sessions)
    assert (
        mock_db_session.query(ApiUsage)
        .filter_by(correlation_id="corr-budget-scoped", status="budget_blocked")
        .count()
        == 1
    )


def test_post_call_usage_is_committed_by_an_independent_session(mock_db_session):
    client = FakeClient()
    scoped_sessions = []

    def session_factory():
        session = get_session(mock_db_session.get_bind())
        scoped_sessions.append(session)
        return session

    transport = GeminiTransport(
        client=client,
        usage_service=UsageService(mock_db_session),
        session_factory=session_factory,
    )

    transport.generate_structured(_request(correlation_id="corr-usage"))

    rows = mock_db_session.query(ApiUsage).filter_by(correlation_id="corr-usage").all()
    assert len(rows) == 1
    assert rows[0].status == "success"
    assert rows[0].input_tokens == 11
    assert rows[0].cached_input_tokens == 7
    assert rows[0].output_tokens == 5
    assert rows[0].total_tokens == 23
    assert len(scoped_sessions) == 2
    assert all(not session.in_transaction() for session in scoped_sessions)


def _seeded_transport(mock_db_session, *, provider_call):
    client = FakeClient()
    client.models.generate_content.side_effect = provider_call
    return client, GeminiTransport(
        client=client,
        usage_service=UsageService(mock_db_session),
        session_factory=lambda: get_session(mock_db_session.get_bind()),
    )


def test_budget_is_reserved_during_the_provider_call_and_settled_after(mock_db_session):
    observed: list[tuple[str, float]] = []

    def provider_call(**_kwargs):
        peek = get_session(mock_db_session.get_bind())
        try:
            rows = peek.query(ApiUsage).filter_by(correlation_id="corr-reserve").all()
            observed.extend((row.status, row.cost) for row in rows)
        finally:
            peek.close()
        return SimpleNamespace(
            text="{}",
            usage_metadata=SimpleNamespace(
                prompt_token_count=1000,
                cached_content_token_count=0,
                candidates_token_count=100,
                total_token_count=1100,
            ),
        )

    _client, transport = _seeded_transport(mock_db_session, provider_call=provider_call)
    transport.generate_structured(_request(correlation_id="corr-reserve"))

    # While the provider ran, the day's ledger already carried the reservation.
    assert observed == [("reserved", GEMINI_RESERVED_COST_PER_CALL)]
    rows = mock_db_session.query(ApiUsage).filter_by(correlation_id="corr-reserve").all()
    assert len(rows) == 1  # the same row, settled: no second insert
    assert rows[0].status == "success"
    assert rows[0].input_tokens == 1000
    assert 0 < rows[0].cost < GEMINI_RESERVED_COST_PER_CALL


def test_failed_call_settles_the_reservation_as_a_zero_cost_failure(mock_db_session):
    _client, transport = _seeded_transport(
        mock_db_session, provider_call=RuntimeError("invalid request")
    )

    with pytest.raises(RuntimeError):
        transport.generate_structured(_request(correlation_id="corr-reserve-fail"))

    rows = mock_db_session.query(ApiUsage).filter_by(correlation_id="corr-reserve-fail").all()
    assert len(rows) == 1
    assert rows[0].status == "failure"
    assert rows[0].cost == 0
    assert rows[0].error_message == "RuntimeError"
    assert mock_db_session.query(ApiUsage).filter_by(status="reserved").count() == 0


def test_success_without_usage_metadata_retains_a_visible_cost_estimate(mock_db_session):
    _client, transport = _seeded_transport(
        mock_db_session,
        provider_call=lambda **_kwargs: SimpleNamespace(text="{}", usage_metadata=None),
    )

    transport.generate_structured(_request(correlation_id="corr-release"))

    row = mock_db_session.query(ApiUsage).one()
    assert row.status == "usage_unavailable"
    assert row.cost == GEMINI_RESERVED_COST_PER_CALL


def test_failure_before_the_provider_call_releases_the_reservation(mock_db_session):
    client, transport = _seeded_transport(mock_db_session, provider_call=None)

    with pytest.raises(KeyError):
        transport.generate_structured(
            _request(
                correlation_id="corr-no-doc",
                document=OpaqueDocumentReference("document_never_uploaded"),
            )
        )

    client.models.generate_content.assert_not_called()
    assert mock_db_session.query(ApiUsage).count() == 0


def test_overlapping_calls_cannot_both_pass_the_budget_check(mock_db_session):
    # Leave room for exactly one reservation: the second overlapping call must
    # see the first call's reservation and stop before reaching the provider.
    mock_db_session.add(
        ApiUsage(
            model_name=EXTRACTION_MODEL,
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            cached_input_tokens=0,
            cost=DEFAULT_DAILY_BUDGET - GEMINI_RESERVED_COST_PER_CALL / 2,
            status="success",
            request_type="test",
            timestamp=datetime.utcnow(),
        )
    )
    mock_db_session.commit()

    second_client, second = _seeded_transport(mock_db_session, provider_call=None)

    def first_provider_call(**_kwargs):
        # Simulates a second worker calling while the first is mid-flight.
        with pytest.raises(Exception, match=r"STOPS: API Daily Quota Exceeded"):
            second.generate_structured(_request(correlation_id="corr-second"))
        return SimpleNamespace(text="{}", usage_metadata=None)

    first_client, first = _seeded_transport(mock_db_session, provider_call=first_provider_call)
    first.generate_structured(_request(correlation_id="corr-first"))

    assert first_client.models.generate_content.call_count == 1
    second_client.models.generate_content.assert_not_called()
    assert (
        mock_db_session.query(ApiUsage)
        .filter_by(correlation_id="corr-second", status="budget_blocked")
        .count()
        == 1
    )


def test_explicit_cache_references_static_instructions_without_resending_them():
    from modules.extraction.gemini_transport import SYSTEM_INSTRUCTION

    client = FakeClient()
    transport = GeminiTransport(
        client=client, usage_service=FakeUsageService(), cache_mode="explicit"
    )
    document = transport.upload_document(b"%PDF-test")
    request = _request(
        document=document, prompt="static extraction rules", metadata={"static_prompt_cache": True}
    )
    with patch.object(transport, "_prompt_cache_name", return_value="cachedContents/static"):
        contents, config = transport._sdk_request_parts(request)
    assert len(contents) == 1
    assert contents[0].inline_data.mime_type == "application/pdf"
    assert config.cached_content == "cachedContents/static"
    assert config.system_instruction is None
    fallback_contents, fallback_config = transport._sdk_request_parts(request, allow_explicit=False)
    assert fallback_contents[0] == request.prompt
    assert fallback_config.system_instruction == SYSTEM_INSTRUCTION
    assert fallback_config.cached_content is None


def test_explicit_cache_accounting_failure_logs_sanitized_signal_without_release():
    client = FakeClient()
    client.models.count_tokens.return_value = SimpleNamespace(total_tokens=1500)
    client.caches.create.return_value = SimpleNamespace(name="cachedContents/static")
    usage = FakeUsageService()
    accounting_error = RuntimeError("database details with private value")
    usage.settle_gemini_cache_usage = MagicMock(side_effect=accounting_error)
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode="explicit")

    with (
        patch("modules.extraction.gemini_transport.log_event") as log_event,
        pytest.raises(RuntimeError) as raised,
    ):
        transport._prompt_cache_name(
            _request(
                model="gemini-3.1-flash-lite",
                request_type="universal_one_shot",
                metadata={"static_prompt_cache": True},
                correlation_id="corr-cache",
            )
        )

    assert raised.value is accounting_error
    assert usage.released == []
    log_event.assert_called_once_with(
        "gemini_cache_accounting_failed",
        level="error",
        correlation_id="corr-cache",
        status="accounting_failed",
        metadata={"model": "gemini-3.1-flash-lite", "error_class": "RuntimeError"},
    )
    assert "private value" not in str(log_event.call_args)


def test_expired_explicit_cache_falls_back_once_with_original_prompt():
    from modules.extraction.gemini_transport import SYSTEM_INSTRUCTION

    class MissingCache(Exception):
        code = 404

    client = FakeClient()
    response = client.models.generate_content.return_value
    client.models.generate_content.side_effect = [MissingCache(), response]
    usage = FakeUsageService()
    transport = GeminiTransport(client=client, usage_service=usage, cache_mode="explicit")
    document = transport.upload_document(b"%PDF-test")
    with (
        patch.object(transport, "_prompt_cache_name", return_value="cachedContents/static"),
        patch("modules.extraction.gemini_transport.invalidate") as invalidate,
    ):
        result = transport.generate_structured(_request(document=document, prompt="rules"))
    assert result.text == response.text
    assert client.models.generate_content.call_count == 2
    first, second = client.models.generate_content.call_args_list
    assert first.kwargs["config"].cached_content
    assert second.kwargs["config"].cached_content is None
    assert second.kwargs["config"].system_instruction == SYSTEM_INSTRUCTION
    assert second.kwargs["contents"][0] == "rules"
    invalidate.assert_called_once()
    assert transport.last_call_retries() == 1
    assert usage.logged[-1]["status"] == "success"


def test_opt_in_implicit_optimization_preserves_original_document_first_order():
    client = FakeClient()
    transport = GeminiTransport(
        client=client, usage_service=FakeUsageService(), cache_mode="implicit"
    )
    document = transport.upload_document(b"pdf-bytes")
    contents, config = transport._sdk_request_parts(_request(document=document, prompt="rules"))
    assert contents[0].inline_data.data == b"pdf-bytes"
    assert contents[1] == "rules"
    assert config.cached_content is None
    client.files.upload.assert_not_called()
