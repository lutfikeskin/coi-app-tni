"""The OpenAI extraction transport, offline with a fake client."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openai
import pytest

from core.application.usage_service import UsageService
from core.constants import GEMINI_MAX_OUTPUT_TOKENS
from core.extraction_contract import PROVIDER_MODELS, extraction_provider
from modules.extraction import extraction_invoke
from modules.extraction.openai_transport import (
    OpenAITransport,
    OpenAITransportError,
    strict_json_schema,
)
from modules.extraction.product_profiles import get_product_profile
from modules.extraction.products.commercial_auto.verification import (
    TARGETED_VERIFICATION_RESPONSE_SCHEMA,
    VerificationTarget,
    build_targeted_verification_request,
)
from modules.extraction.provider import StructuredGenerationRequest, TokenUsage
from modules.extraction.schemas import CLASSIFICATION_SCHEMA
from tests.test_gemini_transport import FakeUsageService

POLICY_TYPES = [
    "personal_auto",
    "commercial_auto",
    "general_liability",
    "bop",
    "commercial_package",
    "umbrella",
    "motor_truck_cargo",
    "unknown",
    None,
]


def _response(text='{"ok": true}', *, usage=True, response_id="resp_1"):
    return SimpleNamespace(
        id=response_id,
        output_text=text,
        usage=(
            SimpleNamespace(
                input_tokens=11,
                input_tokens_details=SimpleNamespace(cached_tokens=7),
                output_tokens=5,
                total_tokens=16,
            )
            if usage
            else None
        ),
    )


def _client(*responses):
    client = MagicMock()
    client.responses.create.side_effect = list(responses) or [_response()]
    return client


def _request(**kwargs):
    return StructuredGenerationRequest(
        model=kwargs.pop("model", "gpt-6-luna"),
        prompt=kwargs.pop("prompt", "extract this"),
        response_schema=kwargs.pop(
            "response_schema",
            {"type": "OBJECT", "properties": {"ok": {"type": "BOOLEAN"}}},
        ),
        **kwargs,
    )


def _status_error(cls, status):
    response = MagicMock(status_code=status, headers={})
    return cls("provider said no", response=response, body=None)


# --- schema conversion ---------------------------------------------------


def _assert_strict(node):
    kinds = node["type"] if isinstance(node["type"], list) else [node["type"]]
    assert all(kind == kind.lower() for kind in kinds)
    if "object" in kinds:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])
        for child in node["properties"].values():
            _assert_strict(child)
    if "array" in kinds:
        _assert_strict(node["items"])
    if "null" in kinds and "enum" in node:
        assert None in node["enum"]
    assert "nullable" not in node


def _extraction_schemas():
    schemas = {"classification": CLASSIFICATION_SCHEMA}
    for goal, (_prompt, schema_fn, _type) in extraction_invoke._EXTRACTION_DISPATCH.items():
        for policy_type in POLICY_TYPES:
            schemas[f"{goal}:{policy_type}"] = schema_fn(policy_type)
    for policy_type in POLICY_TYPES:
        profile = get_product_profile(policy_type)
        if profile is not None:
            schemas[f"profile:{policy_type}"] = profile.response_schema("full_policy")
    schemas["verification"] = TARGETED_VERIFICATION_RESPONSE_SCHEMA
    coverage = build_targeted_verification_request(
        [VerificationTarget("t1", "COVERAGE_SOURCE_CHECK", "coverages", {"allowed_codes": []})],
        document=SimpleNamespace(token="document_x"),
    )
    schemas["verification:coverage"] = coverage.response_schema
    return schemas


@pytest.mark.parametrize("name", sorted(_extraction_schemas()))
def test_every_extraction_schema_converts_to_a_strict_schema(name):
    schema = OpenAITransport._thaw(_extraction_schemas()[name])
    converted, _wrapped = strict_json_schema(schema)
    assert converted["type"] == "object"
    _assert_strict(converted)


def test_optional_and_nullable_fields_may_be_null():
    converted, wrapped = strict_json_schema(
        {
            "type": "OBJECT",
            "properties": {
                "policy_number": {"type": "STRING", "nullable": True},
                "confidence": {"type": "STRING", "enum": ["high", "low"]},
                "carrier": {"type": "STRING"},
            },
            "required": ["carrier"],
        }
    )
    assert wrapped is False
    properties = converted["properties"]
    assert properties["policy_number"] == {"type": ["string", "null"]}
    # Left optional by the schema: strict mode needs it present, so it may be null.
    assert properties["confidence"] == {"type": ["string", "null"], "enum": ["high", "low", None]}
    assert properties["carrier"] == {"type": "string"}
    assert converted["required"] == ["policy_number", "confidence", "carrier"]


def test_an_array_root_is_wrapped_in_an_object():
    converted, wrapped = strict_json_schema(
        {"type": "ARRAY", "minItems": 1, "maxItems": 3, "items": {"type": "STRING"}}
    )
    assert wrapped is True
    assert converted["required"] == ["result"]
    assert converted["properties"]["result"] == {
        "type": "array",
        "items": {"type": "string"},
        "minItems": 1,
        "maxItems": 3,
    }


def test_an_unknown_schema_keyword_is_refused():
    with pytest.raises(ValueError, match="propertyOrdering"):
        strict_json_schema({"type": "OBJECT", "properties": {}, "propertyOrdering": []})


# --- requests and responses ----------------------------------------------


def test_transport_constructs_client_only_when_not_injected():
    usage = FakeUsageService()
    injected = _client()
    assert OpenAITransport(client=injected, usage_service=usage)._client is injected

    with patch("modules.extraction.openai_transport.openai.OpenAI") as client_cls:
        OpenAITransport(api_key="test-key", usage_service=usage, request_timeout_seconds=7)
    assert client_cls.call_args.kwargs == {"api_key": "test-key", "timeout": 7, "max_retries": 0}


def test_request_sends_the_document_inline_with_a_strict_schema():
    usage = FakeUsageService()
    client = _client()
    transport = OpenAITransport(client=client, usage_service=usage)
    document = transport.upload_document(b"%PDF-1.7 bytes")

    result = transport.generate_structured(
        _request(
            prompt="classify",
            document=document,
            thinking_level="minimal",
            request_type="classification",
            correlation_id="corr-1",
        )
    )

    call = client.responses.create.call_args.kwargs
    file_part, text_part = call["input"][0]["content"]
    assert file_part["type"] == "input_file"
    assert file_part["file_data"] == (
        "data:application/pdf;base64," + base64.b64encode(b"%PDF-1.7 bytes").decode()
    )
    assert text_part == {"type": "input_text", "text": "classify"}
    assert call["model"] == "gpt-6-luna"
    assert call["text"]["format"]["strict"] is True
    assert call["text"]["format"]["schema"]["additionalProperties"] is False
    assert call["reasoning"] == {"effort": "none"}
    assert call["temperature"] == 0.0
    assert call["max_output_tokens"] == GEMINI_MAX_OUTPUT_TOKENS
    assert call["store"] is False
    assert call["instructions"].startswith("You are an expert insurance underwriter")

    assert result.text == '{"ok": true}'
    assert result.provider_request_id == "resp_1"
    assert result.usage == TokenUsage(
        input_tokens=11, cached_input_tokens=7, output_tokens=5, total_tokens=16
    )
    assert usage.logged[0]["status"] == "success"
    assert usage.logged[0]["cached_input_tokens"] == 7


def test_documents_stay_local_and_are_dropped_on_delete():
    transport = OpenAITransport(client=_client(), usage_service=FakeUsageService())
    document = transport.upload_document(b"pdf")
    assert transport.provider_file_name(document) is None
    transport.delete_document(document)
    assert document.token not in transport._documents
    transport.delete_document(document)  # a second delete is harmless


def test_a_wrapped_root_is_unwrapped_before_it_is_returned():
    client = _client(_response('{"result": [{"target_id": "t1"}]}'))
    transport = OpenAITransport(client=client, usage_service=FakeUsageService())

    result = transport.generate_structured(
        _request(response_schema={"type": "ARRAY", "items": {"type": "OBJECT", "properties": {}}})
    )

    assert json.loads(result.text) == [{"target_id": "t1"}]


def test_malformed_wrapped_output_is_left_to_the_caller():
    client = _client(_response("not json"))
    transport = OpenAITransport(client=client, usage_service=FakeUsageService())
    result = transport.generate_structured(
        _request(response_schema={"type": "ARRAY", "items": {"type": "STRING"}})
    )
    assert result.text == "not json"


def test_rate_limits_and_server_errors_are_retried():
    usage = FakeUsageService()
    client = _client(
        _status_error(openai.RateLimitError, 429),
        _status_error(openai.InternalServerError, 503),
        _response(),
    )
    transport = OpenAITransport(client=client, usage_service=usage)
    transport._record_telemetry = MagicMock()

    with patch("modules.extraction.metered_transport.time.sleep") as sleep:
        result = transport.generate_structured(_request(correlation_id="corr-retry"))

    assert result.text == '{"ok": true}'
    assert client.responses.create.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [1.0, 1.5]
    assert transport.retries_for("corr-retry") == 2


def test_a_bad_request_is_not_retried_and_its_text_is_not_recorded():
    usage = FakeUsageService()
    error = _status_error(openai.BadRequestError, 400)
    client = _client(error)
    transport = OpenAITransport(client=client, usage_service=usage)

    with pytest.raises(openai.BadRequestError):
        transport.generate_structured(_request(correlation_id="corr-400"))

    assert client.responses.create.call_count == 1
    assert usage.logged[0]["status"] == "failure"
    assert usage.logged[0]["error_message"] == "BadRequestError 400"
    assert "provider said no" not in str(usage.logged)


def test_the_daily_budget_blocks_the_call():
    client = _client()
    transport = OpenAITransport(client=client, usage_service=FakeUsageService(over_budget=True))

    with pytest.raises(OpenAITransportError, match="Daily Quota"):
        transport.generate_structured(_request())
    client.responses.create.assert_not_called()


def test_a_response_without_usage_releases_the_reservation():
    usage = FakeUsageService()
    transport = OpenAITransport(client=_client(_response(usage=False)), usage_service=usage)
    transport.generate_structured(_request())
    assert usage.released == [1]
    assert usage.logged == []


# --- configuration -------------------------------------------------------


def test_the_provider_setting_defaults_to_gemini_and_refuses_unknown_values():
    assert extraction_provider({}) == "gemini"
    assert extraction_provider({"EXTRACTION_PROVIDER": " OpenAI "}) == "openai"
    with pytest.raises(ValueError, match="EXTRACTION_PROVIDER"):
        extraction_provider({"EXTRACTION_PROVIDER": "claude"})


def test_the_openai_model_is_priced():
    assert "gpt-6-luna" in UsageService.PRICING
    assert PROVIDER_MODELS["openai"] == "gpt-6-luna"


def test_entry_builds_the_configured_transport(monkeypatch):
    from modules.extraction import entry

    monkeypatch.setattr(entry, "EXTRACTION_PROVIDER", "openai")
    session = MagicMock()
    with (
        patch.object(entry, "OpenAITransport") as openai_cls,
        patch.object(entry, "GeminiTransport") as gemini_cls,
        patch.object(entry, "ExtractionPipeline") as pipeline_cls,
    ):
        entry.process_pdf(b"pdf", "sk-test", session=session)

    gemini_cls.assert_not_called()
    assert openai_cls.call_args.kwargs["api_key"] == "sk-test"
    assert pipeline_cls.call_args.kwargs["provider"] is openai_cls.return_value


def test_the_runtime_passes_the_configured_provider_key(monkeypatch):
    from core.platform import config

    settings = config.RuntimeSettings(gemini_api_key="g-key", openai_api_key="o-key")
    monkeypatch.setattr("core.extraction_contract.EXTRACTION_PROVIDER", "openai")
    assert settings.extraction_api_key == "o-key"
    monkeypatch.setattr("core.extraction_contract.EXTRACTION_PROVIDER", "gemini")
    assert settings.extraction_api_key == "g-key"
