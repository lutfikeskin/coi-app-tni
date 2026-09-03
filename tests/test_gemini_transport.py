from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from core.application.usage_service import UsageService
from core.constants import DEFAULT_DAILY_BUDGET
from core.database import ApiUsage, get_session
from modules.extraction.extraction_contract import (
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
)
from modules.extraction.gemini_transport import GeminiTransport
from modules.extraction.provider import (
    OpaqueCacheReference,
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    TokenUsage,
)


class FakeUsageService:
    def __init__(self, over_budget=False):
        self.session = MagicMock()
        self.over_budget = over_budget
        self.logged = []

    def is_over_budget(self, daily_limit):
        return self.over_budget

    def log_usage(self, **kwargs):
        self.logged.append(kwargs)
        return SimpleNamespace(**kwargs)


class FakeClient:
    def __init__(self, response=None):
        self.uploaded = SimpleNamespace(name="files/uploaded")
        self.cache = SimpleNamespace(
            name="cachedContents/context",
            expire_time="2099-01-01T00:00:00Z",
        )
        self.files = MagicMock()
        self.files.upload.return_value = self.uploaded
        self.caches = MagicMock()
        self.caches.create.return_value = self.cache
        self.caches.get.return_value = self.cache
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

    client_cls.assert_called_once_with(api_key="test-key")
    assert created._client is client_cls.return_value


def test_upload_cache_and_delete_keep_sdk_objects_inside_adapter(tmp_path):
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage)

    document = transport.upload_document(b"pdf")
    assert isinstance(document, OpaqueDocumentReference)
    assert document.token.startswith("document_")
    assert not hasattr(document, "name")
    uploaded_path = client.files.upload.call_args.kwargs["file"]
    assert not __import__("os").path.exists(uploaded_path)

    cache = transport.create_cache(document)
    assert isinstance(cache, OpaqueCacheReference)
    assert not hasattr(cache, "name")
    cache_config = client.caches.create.call_args.kwargs["config"]
    assert client.caches.create.call_args.kwargs["model"] == EXTRACTION_MODEL
    assert len(cache_config.contents) == 1
    assert cache_config.contents[0].name == client.uploaded.name
    assert cache_config.display_name == "insurance_extraction_ctx"
    assert cache_config.system_instruction == (
        "You are an expert insurance underwriter and data extraction specialist."
    )
    assert cache_config.ttl == "300s"

    cache_system = MagicMock()
    transport.save_cache_metadata("file-hash", cache_system, cache)
    cache_system.save_gemini_cache_meta.assert_called_once_with(
        file_hash="file-hash",
        cache_name="cachedContents/context",
        expire_time="2099-01-01T00:00:00Z",
        model=EXTRACTION_MODEL,
    )

    transport.delete_document(document)
    client.files.delete.assert_called_once_with(name="files/uploaded")
    assert document.token not in transport._documents


def test_generate_translates_uploaded_document_and_returns_neutral_usage():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage)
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


def test_generate_uses_cache_reference_with_prompt_only_contents():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage)
    document = transport.upload_document(b"pdf")
    cache = transport.create_cache(document)

    transport.generate_structured(
        _request(document=document, cache=cache, correlation_id="corr-cache")
    )

    call = client.models.generate_content.call_args.kwargs
    assert call["contents"] == ["extract this"]
    assert call["config"].cached_content == "cachedContents/context"


def test_reusable_cache_honors_model_and_expiry_before_remote_lookup():
    usage = FakeUsageService()
    client = FakeClient()
    transport = GeminiTransport(client=client, usage_service=usage)
    cache_system = MagicMock()
    cache_system.get_gemini_cache_meta.return_value = {
        "cache_name": "cachedContents/existing",
        "model": EXTRACTION_MODEL,
        "expire_time": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    }

    reference = transport.get_reusable_cache("file-hash", cache_system)
    assert isinstance(reference, OpaqueCacheReference)
    client.caches.get.assert_called_once_with(name="cachedContents/existing")

    client.caches.get.reset_mock()
    cache_system.get_gemini_cache_meta.return_value["model"] = "different-model"
    assert transport.get_reusable_cache("file-hash", cache_system) is None
    client.caches.get.assert_not_called()

    cache_system.get_gemini_cache_meta.return_value = {
        "cache_name": "cachedContents/expired",
        "model": EXTRACTION_MODEL,
        "expire_time": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
    }
    assert transport.get_reusable_cache("file-hash", cache_system) is None
    client.caches.get.assert_not_called()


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
    assert usage.logged == []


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
    assert usage.logged[0]["error_message"] == "invalid request"
    assert transport.retries_for("corr-fail") == 0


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
    assert usage.logged == []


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
    assert mock_db_session.query(ApiUsage).filter_by(
        correlation_id="corr-boundary", status="success"
    ).count() == 1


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
    assert mock_db_session.query(ApiUsage).filter_by(
        correlation_id="corr-budget-scoped", status="budget_blocked"
    ).count() == 1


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
