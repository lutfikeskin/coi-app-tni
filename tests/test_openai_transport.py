import base64
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from modules.extraction.extraction_contract import EXTRACTION_MODEL
from modules.extraction.openai_transport import (
    OPENAI_MAX_OUTPUT_TOKENS,
    OpenAITransport,
    OpenAITransportError,
    OpenAITransportIncompleteError,
    OpenAITransportRefusalError,
    normalize_openai_schema,
    restore_original_null_semantics,
)
from modules.extraction.provider import StructuredGenerationRequest, TokenUsage


class FakeUsageService:
    def __init__(self, over_budget=False):
        self.session = MagicMock()
        self.over_budget = over_budget
        self.logged = []
        self.reserved = []
        self.released = []
        self.settled = []

    def reserve_usage(self, **kwargs):
        if self.over_budget:
            return None
        self.reserved.append(kwargs)
        return SimpleNamespace(id=len(self.reserved), **kwargs)

    def settle_usage(self, reservation_id, **kwargs):
        self.settled.append({**kwargs, "reservation_id": reservation_id})
        return SimpleNamespace(**kwargs)

    def release_usage(self, reservation_id):
        self.released.append(reservation_id)

    def log_usage(self, **kwargs):
        self.logged.append(kwargs)
        return SimpleNamespace(**kwargs)


class FakeResponses:
    def __init__(self, response=None):
        self.create = MagicMock(
            return_value=response
            or SimpleNamespace(
                id="resp_123",
                status="completed",
                output_text='{"ok": true}',
                usage=SimpleNamespace(
                    input_tokens=11,
                    output_tokens=8,
                    total_tokens=19,
                    input_tokens_details=SimpleNamespace(cached_tokens=3),
                ),
            )
        )


class FakeClient:
    def __init__(self, response=None):
        self.responses = FakeResponses(response)


def _request(**kwargs):
    return StructuredGenerationRequest(
        model=kwargs.pop("model", EXTRACTION_MODEL),
        prompt=kwargs.pop("prompt", "extract this policy"),
        response_schema=kwargs.pop(
            "response_schema",
            {
                "type": "OBJECT",
                "propertyOrdering": ["policy_number"],
                "properties": {
                    "policy_number": {"type": "STRING", "nullable": True},
                    "carrier": {"type": "STRING"},
                },
                "required": ["policy_number"],
            },
        ),
        **kwargs,
    )


def test_schema_translation_is_strict_and_preserves_optional_nullability():
    schema = normalize_openai_schema(
        {
            "type": "OBJECT",
            "propertyOrdering": ["a"],
            "properties": {
                "a": {"type": "STRING"},
                "b": {
                    "type": "OBJECT",
                    "properties": {"n": {"type": "INTEGER"}},
                },
                "items": {"type": "ARRAY", "items": {"type": "BOOLEAN"}},
            },
            "required": ["a"],
        }
    )

    assert schema["type"] == "object"
    assert "propertyOrdering" not in schema
    assert schema["required"] == ["a", "b", "items"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["a"]["type"] == "string"
    assert schema["properties"]["b"]["anyOf"][1] == {"type": "null"}
    nested = schema["properties"]["b"]["anyOf"][0]
    assert nested["required"] == ["n"]
    assert nested["additionalProperties"] is False
    assert schema["properties"]["items"]["anyOf"][0]["items"]["type"] == "boolean"


def test_schema_translation_lowercases_type_unions():
    schema = normalize_openai_schema({"type": ["STRING", "NULL"]})
    assert schema["type"] == ["string", "null"]


def _array_root_schema():
    return {
        "type": "ARRAY",
        "items": {
            "type": "OBJECT",
            "properties": {
                "required_value": {"type": "STRING"},
                "optional_value": {"type": "STRING"},
                "nullable_value": {"type": "STRING", "nullable": True},
            },
            "required": ["required_value"],
        },
    }


def test_root_array_schema_is_wrapped_and_response_is_unwrapped():
    usage = FakeUsageService()
    response = SimpleNamespace(
        status="completed",
        output_text='{"results":[{"required_value":"x","nullable_value":null}]}',
        usage=SimpleNamespace(input_tokens=4, output_tokens=5, total_tokens=9),
    )
    client = FakeClient(response)
    transport = OpenAITransport(client=client, usage_service=usage)

    result = transport.generate_structured(
        _request(response_schema=_array_root_schema(), correlation_id="corr-array")
    )

    schema = client.responses.create.call_args.kwargs["text"]["format"]["schema"]
    assert schema["type"] == "object"
    assert schema["required"] == ["results"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["results"]["type"] == "array"
    assert result.text == '[{"required_value":"x","nullable_value":null}]'


def test_root_array_unwrap_restores_nested_optional_null_semantics():
    usage = FakeUsageService()
    response = SimpleNamespace(
        status="completed",
        output_text=(
            '{"results":[{"required_value":null,"optional_value":null,"nullable_value":null}]}'
        ),
        usage=SimpleNamespace(input_tokens=4, output_tokens=5, total_tokens=9),
    )
    transport = OpenAITransport(client=FakeClient(response), usage_service=usage)

    result = transport.generate_structured(
        _request(response_schema=_array_root_schema(), correlation_id="corr-array-null")
    )

    assert result.text == '[{"required_value":null,"nullable_value":null}]'


def test_invalid_root_array_wrapper_is_charged_and_sanitized():
    usage = FakeUsageService()
    response = SimpleNamespace(
        status="completed",
        output_text="[]",
        usage=SimpleNamespace(input_tokens=4, output_tokens=5, total_tokens=9),
    )
    transport = OpenAITransport(client=FakeClient(response), usage_service=usage)

    with (
        patch("modules.extraction.openai_transport.log_event") as log_event,
        pytest.raises(OpenAITransportError, match="wrapper was invalid"),
    ):
        transport.generate_structured(
            _request(response_schema=_array_root_schema(), correlation_id="corr-array-bad")
        )

    assert usage.settled[0]["status"] == "success"
    assert usage.settled[0]["output_tokens"] == 5
    assert log_event.call_args_list[0].kwargs["metadata"]["reason_code"] == (
        "response_invalid_wrapper"
    )


def test_result_null_cleanup_preserves_original_required_and_nullable_fields():
    original_schema = {
        "type": "OBJECT",
        "properties": {
            "required_value": {"type": "STRING"},
            "optional_value": {"type": "STRING"},
            "nullable_value": {"type": "STRING", "nullable": True},
            "optional_object": {
                "type": "OBJECT",
                "properties": {
                    "optional_nested": {"type": "STRING"},
                    "nullable_nested": {"type": "STRING", "nullable": True},
                },
                "required": [],
            },
            "optional_items": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "drop": {"type": "STRING"},
                        "keep_null": {"type": "STRING", "nullable": True},
                    },
                    "required": [],
                },
            },
        },
        "required": ["required_value"],
    }
    generated = (
        '{"required_value":null,"optional_value":null,"nullable_value":null,'
        '"optional_object":{"optional_nested":null,"nullable_nested":null},'
        '"optional_items":[{"drop":null,"keep_null":null}]}'
    )

    restored = restore_original_null_semantics(generated, original_schema)
    assert restored == (
        '{"required_value":null,"nullable_value":null,'
        '"optional_object":{"nullable_nested":null},'
        '"optional_items":[{"keep_null":null}]}'
    )


def test_result_null_cleanup_leaves_invalid_json_and_schema_unchanged():
    schema = {"type": "OBJECT", "properties": {"value": {"type": "STRING"}}}
    snapshot = repr(schema)
    assert restore_original_null_semantics("not json", schema) == "not json"
    assert repr(schema) == snapshot


def test_transport_applies_original_null_cleanup_to_structured_result():
    usage = FakeUsageService()
    response = SimpleNamespace(
        status="completed",
        output_text='{"policy_number":null,"carrier":null}',
        usage=SimpleNamespace(input_tokens=2, output_tokens=4, total_tokens=6),
    )
    transport = OpenAITransport(client=FakeClient(response), usage_service=usage)

    result = transport.generate_structured(_request(correlation_id="corr-null-cleanup"))

    assert result.text == '{"policy_number":null}'


def test_schema_name_is_stable_for_equivalent_schema():
    first = normalize_openai_schema({"type": "OBJECT", "properties": {}})
    second = normalize_openai_schema({"type": "object", "properties": {}})
    client = FakeClient()
    transport = OpenAITransport(client=client, usage_service=FakeUsageService())
    transport.generate_structured(_request(response_schema=first, correlation_id="one"))
    transport.generate_structured(_request(response_schema=second, correlation_id="two"))
    names = [
        call.kwargs["text"]["format"]["name"] for call in client.responses.create.call_args_list
    ]
    assert names[0] == names[1]


def test_pdf_is_inline_and_cleanup_is_local_only():
    usage = FakeUsageService()
    client = FakeClient()
    transport = OpenAITransport(client=client, usage_service=usage, pdf_detail="low")

    reference = transport.upload_document(b"pdf-bytes")
    assert reference.token in transport._documents
    assert transport.provider_file_name(reference) is None

    result = transport.generate_structured(
        _request(correlation_id="corr-pdf", document=reference, thinking_level="minimal")
    )
    call = client.responses.create.call_args.kwargs
    file_part = call["input"][1]["content"][0]
    assert file_part["type"] == "input_file"
    assert file_part["detail"] == "low"
    assert file_part["filename"] == "document.pdf"
    assert file_part["file_data"] == (
        "data:application/pdf;base64," + base64.b64encode(b"pdf-bytes").decode()
    )
    assert call["store"] is False
    assert call["service_tier"] == "default"
    assert call["reasoning"] == {"effort": "low"}
    assert call["text"]["verbosity"] == "low"
    assert call["max_output_tokens"] == OPENAI_MAX_OUTPUT_TOKENS
    assert result.provider_request_id == "resp_123"
    assert result.model == EXTRACTION_MODEL
    assert result.usage == TokenUsage(11, 8, 3, 19)
    transport.delete_document(reference)
    assert reference.token not in transport._documents


def test_explicit_none_reasoning_is_preserved():
    usage = FakeUsageService()
    client = FakeClient()
    transport = OpenAITransport(client=client, usage_service=usage)
    transport.generate_structured(_request(thinking_level="none"))
    assert client.responses.create.call_args.kwargs["reasoning"] == {"effort": "none"}


def test_close_clears_documents_and_only_closes_owned_client():
    usage = FakeUsageService()
    injected = FakeClient()
    transport = OpenAITransport(client=injected, usage_service=usage)
    reference = transport.upload_document(b"pdf")
    transport.close()
    assert transport._documents == {}
    assert not hasattr(injected, "close_called")

    owned = MagicMock()
    with patch("modules.extraction.openai_transport.OpenAI", return_value=owned):
        owned_transport = OpenAITransport(api_key="test-key", usage_service=usage)
    owned_transport.upload_document(b"pdf")
    owned_transport.close()
    owned.close.assert_called_once_with()
    assert reference.token not in transport._documents


def test_client_uses_finite_timeout_and_disables_sdk_retries():
    usage = FakeUsageService()
    with patch("modules.extraction.openai_transport.OpenAI") as client_class:
        OpenAITransport(api_key="test-key", usage_service=usage, request_timeout_seconds=17)
    client_class.assert_called_once_with(
        api_key="test-key",
        base_url="https://api.openai.com/v1",
        timeout=17.0,
        max_retries=0,
    )


def test_explicit_nonretryable_http_status_wins_over_error_text():
    error = RuntimeError("400 policy 429 should not retry")
    error.status_code = 400
    assert not OpenAITransport._is_retryable_error(error)


def test_invalid_json_is_typed_and_usage_is_still_charged():
    usage = FakeUsageService()
    response = SimpleNamespace(
        status="completed",
        output_text="not json",
        usage=SimpleNamespace(input_tokens=4, output_tokens=2, total_tokens=6),
    )
    transport = OpenAITransport(client=FakeClient(response), usage_service=usage)

    with (
        patch("modules.extraction.openai_transport.log_event") as log_event,
        pytest.raises(OpenAITransportError, match="invalid JSON"),
    ):
        transport.generate_structured(_request(correlation_id="corr-invalid"))

    assert usage.settled[0]["status"] == "success"
    assert usage.settled[0]["output_tokens"] == 2
    assert [call.args[0] for call in log_event.call_args_list] == [
        "llm_failed",
        "llm_usage",
    ]
    assert log_event.call_args_list[0].kwargs["metadata"]["reason_code"] == (
        "response_invalid_json"
    )


def test_retryable_provider_errors_are_retried_and_sanitized():
    usage = FakeUsageService()
    client = FakeClient()
    client.responses.create.side_effect = [
        RuntimeError("429 policy 123 insured Jane Doe"),
        RuntimeError("503 policy 456"),
        SimpleNamespace(id="resp_ok", output_text="{}", usage=None, status="completed"),
    ]
    transport = OpenAITransport(client=client, usage_service=usage)

    with patch("modules.extraction.openai_transport.time.sleep"):
        result = transport.generate_structured(_request(correlation_id="corr-retry"))

    assert result.text == "{}"
    assert client.responses.create.call_count == 3
    assert transport.retries_for("corr-retry") == 2
    assert transport.last_call_retries() == 2
    assert usage.released == [1]


def test_nonretryable_error_does_not_leak_provider_text():
    usage = FakeUsageService()
    client = FakeClient()
    client.responses.create.side_effect = RuntimeError(
        "request body contained policy 123 and Jane Doe"
    )
    transport = OpenAITransport(client=client, usage_service=usage)

    with pytest.raises(OpenAITransportError) as raised:
        transport.generate_structured(_request(correlation_id="corr-error"))

    assert str(raised.value) == "RuntimeError"
    assert usage.settled[0]["error_message"] == "RuntimeError"
    assert "Jane" not in str(usage.settled)


def test_budget_guard_does_not_call_openai():
    usage = FakeUsageService(over_budget=True)
    client = FakeClient()
    transport = OpenAITransport(client=client, usage_service=usage)

    with (
        patch("modules.extraction.openai_transport.log_event") as log_event,
        pytest.raises(OpenAITransportError, match="STOPS: API Daily Quota Exceeded"),
    ):
        transport.generate_structured(_request(correlation_id="corr-budget"))

    client.responses.create.assert_not_called()
    assert usage.logged[0]["status"] == "budget_blocked"
    assert log_event.call_args.args[0] == "llm_budget_blocked"
    assert log_event.call_args.kwargs["status"] == "budget_blocked"


@pytest.mark.parametrize(
    ("response", "error_type", "status"),
    [
        (
            SimpleNamespace(
                status="incomplete",
                output_text='{"partial": true}',
                usage=SimpleNamespace(input_tokens=4, output_tokens=6, total_tokens=10),
            ),
            OpenAITransportIncompleteError,
            "incomplete",
        ),
        (
            SimpleNamespace(
                status="completed",
                output_text="",
                output=[SimpleNamespace(content=[SimpleNamespace(type="refusal")])],
                usage=SimpleNamespace(input_tokens=4, output_tokens=2, total_tokens=6),
            ),
            OpenAITransportRefusalError,
            "refused",
        ),
    ],
)
def test_structured_response_failures_are_typed_and_billable(response, error_type, status):
    usage = FakeUsageService()
    transport = OpenAITransport(client=FakeClient(response), usage_service=usage)

    with (
        patch("modules.extraction.openai_transport.log_event") as log_event,
        pytest.raises(error_type),
    ):
        transport.generate_structured(_request(correlation_id=f"corr-{status}"))

    assert usage.settled[0]["status"] == status
    assert usage.settled[0]["error_message"] == error_type.__name__
    assert usage.settled[0]["output_tokens"] > 0
    events = [call.args[0] for call in log_event.call_args_list]
    assert events == ["llm_failed", "llm_usage"]
    assert all(call.kwargs["status"] == status for call in log_event.call_args_list)
    assert all(
        call.kwargs["metadata"]["error"] == error_type.__name__ for call in log_event.call_args_list
    )
    expected_reason = "response_incomplete" if status == "incomplete" else "model_refusal"
    assert all(
        call.kwargs["metadata"]["reason_code"] == expected_reason
        for call in log_event.call_args_list
    )
