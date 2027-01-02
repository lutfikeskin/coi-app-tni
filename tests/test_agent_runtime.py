"""Pydantic AI adapter contract, exercised with a fake model (no provider calls)."""

import asyncio
import json

import pytest
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from core.application.agent.contracts import (
    AgentRuntimeError,
    RuntimeLimits,
    RuntimeOutcome,
    RuntimeTool,
)
from integrations.agent.pydantic_runtime import CODEC, PydanticAIRuntime, decode_messages

LIMITS = RuntimeLimits(
    max_requests=4, max_tool_calls=3, request_seconds=10, input_tokens=10_000, output_tokens=500
)
TOOL = RuntimeTool(
    name="policy_get",
    description="Read a policy.",
    parameters={
        "type": "object",
        "properties": {"policy_id": {"type": "integer"}},
        "required": ["policy_id"],
        "additionalProperties": False,
    },
)


def _returned(messages):
    return any(part.part_kind == "tool-return" for part in messages[-1].parts)


async def _stream_tool_then_text(messages, info: AgentInfo):
    if _returned(messages):
        for chunk in ("Policy ", "7 is ", "active."):
            yield chunk
        return
    yield "Checking. "
    yield {1: DeltaToolCall(name="policy_get", json_args='{"policy_id": 7}', tool_call_id="c1")}


def _collect(
    runtime, *, history=(), tools=(TOOL,), invoke=None, limits=LIMITS, message="hi", context=""
):
    calls = []

    async def default_invoke(name, call_id, arguments):
        calls.append((name, call_id, arguments))
        return {"status": "ok", "data": {"id": arguments.get("policy_id")}}

    outcome = RuntimeOutcome()

    async def main():
        events = []
        async for event in runtime.run(
            instructions="You are a test.",
            dynamic_instructions=context,
            history=list(history),
            message=message,
            tools=list(tools),
            invoke_tool=invoke or default_invoke,
            limits=limits,
            outcome=outcome,
        ):
            events.append(event)
        return events

    return asyncio.run(main()), outcome, calls


def test_full_run_streams_text_before_and_after_a_tool_call():
    runtime = PydanticAIRuntime(FunctionModel(stream_function=_stream_tool_then_text))
    events, outcome, calls = _collect(runtime)

    kinds = [event["type"] for event in events]
    assert kinds.index("tool.started") < kinds.index("tool.completed")
    assert calls == [("policy_get", "c1", {"policy_id": 7})]
    assert outcome.text == "Policy 7 is active."
    assert outcome.usage.requests == 2
    assert runtime.codec == CODEC
    completed = [event for event in events if event["type"] == "tool.completed"]
    assert completed == [
        {"type": "tool.completed", "tool": "policy_get", "call_id": "c1", "status": "completed"}
    ]


def test_native_history_round_trips_through_json_and_replays():
    runtime = PydanticAIRuntime(FunctionModel(stream_function=_stream_tool_then_text))
    _, first, _ = _collect(runtime)
    stored = json.loads(json.dumps(first.native_messages))
    assert decode_messages(stored)

    seen = {}

    async def remember(messages, info):
        seen["count"] = len(messages)
        yield "Again."

    replay = PydanticAIRuntime(FunctionModel(stream_function=remember))
    _, second, _ = _collect(replay, history=stored, message="and now?")
    assert second.text == "Again."
    assert seen["count"] == len(stored) + 1


def test_unknown_history_codec_payload_fails_closed():
    with pytest.raises(AgentRuntimeError) as caught:
        decode_messages([{"kind": "martian"}])
    assert caught.value.code == "agent.history_incompatible"


def test_failed_tool_result_is_reported_as_failed():
    runtime = PydanticAIRuntime(FunctionModel(stream_function=_stream_tool_then_text))

    async def refuse(name, call_id, arguments):
        return {"status": "unavailable", "data": None}

    events, _, _ = _collect(runtime, invoke=refuse)
    completed = [event for event in events if event["type"] == "tool.completed"]
    assert completed[0]["status"] == "failed"


def test_request_limit_ends_the_run_with_a_budget_code():
    async def loop_forever(messages, info):
        yield {0: DeltaToolCall(name="policy_get", json_args='{"policy_id": 1}')}

    runtime = PydanticAIRuntime(FunctionModel(stream_function=loop_forever))
    tight = RuntimeLimits(
        max_requests=2,
        max_tool_calls=10,
        request_seconds=10,
        input_tokens=10_000,
        output_tokens=500,
    )
    with pytest.raises(AgentRuntimeError) as caught:
        _collect(runtime, limits=tight)
    assert caught.value.code == "agent.budget_exceeded"


class _CountingModel(FunctionModel):
    """A fake model whose token count (before each request) is fixed."""

    def __init__(self, counted: int, **kwargs):
        super().__init__(**kwargs)
        self.counted = counted
        self.counts = 0

    async def count_tokens(self, messages, model_settings, model_request_parameters):
        from pydantic_ai.usage import RequestUsage

        self.counts += 1
        return RequestUsage(input_tokens=self.counted)


def test_an_oversized_request_is_refused_before_it_is_sent():
    """M9: the per-request input limit holds before the provider bills the request."""

    sent = []

    async def never(messages, info):
        sent.append(1)
        yield "should not be generated"

    model = _CountingModel(LIMITS.input_tokens + 1, stream_function=never)
    runtime = PydanticAIRuntime(model)
    outcome = RuntimeOutcome()

    async def main():
        async for _ in runtime.run(
            instructions="You are a test.",
            history=[],
            message="hi",
            tools=[TOOL],
            invoke_tool=None,
            limits=LIMITS,
            outcome=outcome,
        ):
            pass

    with pytest.raises(AgentRuntimeError) as caught:
        asyncio.run(main())
    assert caught.value.code == "agent.budget_exceeded"
    assert model.counts == 1 and sent == []
    # Nothing was sent, so nothing unreported is in flight to charge for.
    assert outcome.usage.requests == 0 and outcome.usage.attempted is False


def test_a_failed_token_count_is_not_charged_as_a_request(monkeypatch):
    from pydantic_ai.exceptions import ModelHTTPError

    import integrations.agent.pydantic_runtime as runtime_module

    monkeypatch.setattr(runtime_module, "RETRY_DELAY_SECONDS", 0)
    sent = []

    async def never(messages, info):
        sent.append(1)
        yield "should not be generated"

    class _FailingCount(_CountingModel):
        async def count_tokens(self, messages, model_settings, model_request_parameters):
            self.counts += 1
            raise ModelHTTPError(503, "fake-model")

    model = _FailingCount(10, stream_function=never)
    outcome = RuntimeOutcome()

    async def main():
        async for _ in PydanticAIRuntime(model).run(
            instructions="You are a test.",
            history=[],
            message="hi",
            tools=[TOOL],
            invoke_tool=None,
            limits=LIMITS,
            outcome=outcome,
        ):
            pass

    with pytest.raises(AgentRuntimeError) as caught:
        asyncio.run(main())
    assert caught.value.code == "agent.provider_unavailable"
    assert sent == [] and model.counts >= 1
    assert outcome.usage.requests == 0 and outcome.usage.attempted is False


def test_stopping_during_the_retry_wait_after_a_failed_count_is_not_charged(monkeypatch):
    from pydantic_ai.exceptions import ModelHTTPError

    import integrations.agent.pydantic_runtime as runtime_module

    async def stopped(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(runtime_module.asyncio, "sleep", stopped)

    async def never(messages, info):
        yield "should not be generated"

    class _FailingCount(_CountingModel):
        async def count_tokens(self, messages, model_settings, model_request_parameters):
            raise ModelHTTPError(503, "fake-model")

    outcome = RuntimeOutcome()

    async def main():
        async for _ in PydanticAIRuntime(_FailingCount(10, stream_function=never)).run(
            instructions="You are a test.",
            history=[],
            message="hi",
            tools=[TOOL],
            invoke_tool=None,
            limits=LIMITS,
            outcome=outcome,
        ):
            pass

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())
    assert outcome.usage.requests == 0 and outcome.usage.attempted is False


def test_a_limit_hit_while_a_response_streams_still_counts_as_in_flight():
    from integrations.agent.pydantic_runtime import _refused_before_sending

    def _prepare_request():
        raise UsageLimitExceeded("limit")

    def check_before_tool_call():
        raise UsageLimitExceeded("limit")

    def _stream_response():
        raise UsageLimitExceeded("limit")

    def raise_from(function):
        try:
            function()
        except UsageLimitExceeded as exc:
            return exc

    assert _refused_before_sending(raise_from(_prepare_request)) is True
    assert _refused_before_sending(raise_from(check_before_tool_call)) is True
    assert _refused_before_sending(raise_from(_stream_response)) is False


def test_requests_within_the_input_limit_are_counted_then_sent():
    model = _CountingModel(LIMITS.input_tokens, stream_function=_stream_tool_then_text)
    _, outcome, calls = _collect(PydanticAIRuntime(model))
    assert outcome.text == "Policy 7 is active."
    assert model.counts == outcome.usage.requests == 2  # one count per model request
    assert len(calls) == 1


def test_production_models_count_tokens_before_each_request():
    from integrations.agent.pydantic_runtime import build_model, counts_tokens_first

    gemini, _ = build_model("gemini", "gemini-3.1-flash-lite", "test-key")
    anthropic, _ = build_model("anthropic", "claude-haiku-5-5", "test-key")
    assert counts_tokens_first(gemini) and counts_tokens_first(anthropic)
    assert not counts_tokens_first(FunctionModel(stream_function=_stream_tool_then_text))


def test_usage_is_recorded_even_when_the_provider_fails_mid_stream():
    async def broken(messages, info):
        yield "partial"
        raise RuntimeError("socket closed")

    runtime = PydanticAIRuntime(FunctionModel(stream_function=broken))
    outcome = RuntimeOutcome()

    async def main():
        async for _ in runtime.run(
            instructions="x",
            history=[],
            message="hi",
            tools=[],
            invoke_tool=None,
            limits=LIMITS,
            outcome=outcome,
        ):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(main())
    assert outcome.usage.requests == 1


def test_only_supplied_tools_are_offered_to_the_model():
    offered = {}

    async def capture(messages, info: AgentInfo):
        offered["names"] = sorted(tool.name for tool in info.function_tools)
        offered["builtin"] = list(info.model_request_parameters.native_tools)
        yield "ok"

    runtime = PydanticAIRuntime(FunctionModel(stream_function=capture))
    _collect(runtime)
    assert offered == {"names": ["policy_get"], "builtin": []}


def test_model_calling_an_unregistered_tool_never_reaches_the_application():
    async def rogue(messages, info):
        if any(part.part_kind == "retry-prompt" for part in messages[-1].parts):
            yield "cannot"
            return
        yield {0: DeltaToolCall(name="run_sql", json_args='{"sql": "drop table x"}')}

    runtime = PydanticAIRuntime(FunctionModel(stream_function=rogue))
    _, outcome, calls = _collect(runtime)
    assert calls == []
    assert outcome.text == "cannot"


def test_transient_provider_error_before_any_output_is_retried_once(monkeypatch):
    from pydantic_ai.exceptions import ModelHTTPError

    from integrations.agent import pydantic_runtime

    monkeypatch.setattr(pydantic_runtime, "RETRY_DELAY_SECONDS", 0)
    calls = {"count": 0}

    async def flaky(messages, info):
        calls["count"] += 1
        if calls["count"] == 1:
            raise ModelHTTPError(503, "fake")
        yield "Recovered."

    runtime = PydanticAIRuntime(FunctionModel(stream_function=flaky))
    _, outcome, _ = _collect(runtime)
    assert outcome.text == "Recovered."
    assert calls["count"] == 2


def test_provider_errors_after_output_or_repeated_are_not_retried(monkeypatch):
    from pydantic_ai.exceptions import ModelHTTPError

    from integrations.agent import pydantic_runtime

    monkeypatch.setattr(pydantic_runtime, "RETRY_DELAY_SECONDS", 0)

    async def always_busy(messages, info):
        raise ModelHTTPError(429, "fake")
        yield ""  # pragma: no cover

    with pytest.raises(AgentRuntimeError) as caught:
        _collect(PydanticAIRuntime(FunctionModel(stream_function=always_busy)))
    assert caught.value.code == "agent.provider_busy"

    calls = {"count": 0}

    async def fails_mid_stream(messages, info):
        calls["count"] += 1
        yield "partial"
        raise ModelHTTPError(503, "fake")

    with pytest.raises(AgentRuntimeError):
        _collect(PydanticAIRuntime(FunctionModel(stream_function=fails_mid_stream)))
    assert calls["count"] == 1


def test_provider_settings_are_merged_under_the_budget_limits():
    seen = {}

    async def record(messages, info: AgentInfo):
        seen.update(info.model_settings or {})
        yield "ok"

    settings = {"max_tokens": 99_999, "temperature": 0.1}
    runtime = PydanticAIRuntime(FunctionModel(stream_function=record), settings)
    _collect(runtime)
    assert seen["temperature"] == 0.1
    assert seen["max_tokens"] == LIMITS.output_tokens
    assert seen["parallel_tool_calls"] is False


def test_gpt6_cannot_be_injected_as_a_chat_completions_model():
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    chat = OpenAIChatModel("gpt-6-luna", provider=OpenAIProvider(api_key="offline"))
    with pytest.raises(AgentRuntimeError) as refused:
        PydanticAIRuntime(chat)
    assert refused.value.code == "agent.provider_unconfigured"


def test_luna_responses_strict_tools_cache_and_stateless_replay(monkeypatch):
    from jsonschema import Draft202012Validator
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.profiles.openai import OpenAIJsonSchemaTransformer

    from core.application.agent.registry import build_default_registry
    from core.application.agent.settings import AgentSettings
    from integrations.agent.pydantic_runtime import build_model, counts_tokens_first
    from tests.agent_responses import mock_responses

    args = {"policy_id": 7, "sections": None, "page": None, "limit": None}
    sent = mock_responses(monkeypatch, ("policy_get", args), "Checked.", "Again.")
    cfg = AgentSettings.from_env({"AGENT_ENABLED": "true"})
    model, settings = build_model(cfg.provider, cfg.model, "offline")
    assert isinstance(model, OpenAIResponsesModel) and counts_tokens_first(model)
    assert model.client.max_retries == 0
    registry = build_default_registry()
    tools = registry.runtime_tools(registry._tools.values())
    runtime = PydanticAIRuntime(model, settings)
    events, outcome, calls = _collect(runtime, tools=tools, context="Monday")
    assert calls == [("policy_get", "call_2", {"policy_id": 7})]
    assert outcome.text == "Checked."
    assert [e["type"] for e in events] == ["tool.started", "tool.completed", "assistant.delta"]
    assert outcome.usage.input_tokens == 4000 and outcome.usage.output_tokens == 200
    assert outcome.usage.cache_read_tokens == 2000 and outcome.usage.cache_write_tokens == 800
    _collect(
        runtime, tools=tools, history=outcome.native_messages, message="Next?", context="Tuesday"
    )
    assert [path for path, _ in sent] == ["/v1/responses/input_tokens", "/v1/responses"] * 3
    first, follow, replay = [body for _, body in sent[1::2]]
    assert first["model"] == "gpt-6-luna" and first["reasoning"]["effort"] == "low"
    assert first["store"] is False and first["parallel_tool_calls"] is False
    assert first["stream"] is True and first["max_output_tokens"] == LIMITS.output_tokens
    assert not {"temperature", "top_p", "previous_response_id"}.intersection(first)
    assert "reasoning.encrypted_content" in first["include"]
    assert first["input"][0] == replay["input"][0]
    assert first["input"][0]["content"][0]["prompt_cache_breakpoint"]["mode"] == "explicit"
    assert first["input"][1]["content"] == "Monday"
    assert replay["input"][1]["content"] == "Tuesday"
    assert first["tools"] == follow["tools"] == replay["tools"]
    for body in (follow, replay):
        items = {i["type"]: i for i in body["input"] if "type" in i}
        assert items["reasoning"]["encrypted_content"] == "opaque-test-state"
        assert items["function_call"]["call_id"] == items["function_call_output"]["call_id"]
    assert {t["name"] for t in first["tools"]} == set(registry.manifest()["tools"])
    for tool in first["tools"]:
        assert tool["strict"] is True and tool["type"] == "function"
        schema = tool["parameters"]
        Draft202012Validator.check_schema(schema)
        check = OpenAIJsonSchemaTransformer(schema, strict=None)
        check.walk()
        assert check.is_strict_compatible, tool["name"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
        original = registry.get(tool["name"]).input_model.model_json_schema()
        for key in set(schema["properties"]).difference(original.get("required", ())):
            assert Draft202012Validator(schema["properties"][key]).is_valid(None), (
                tool["name"],
                key,
            )


def _anthropic_sse(text: str, stop_reason: str, *, signature: str = "") -> bytes:
    thinking = (
        [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "thinking", "thinking": "", "signature": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "signature_delta", "signature": signature},
            },
            {"type": "content_block_stop", "index": 0},
        ]
        if signature
        else []
    )
    text_index = 1 if signature else 0
    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 9, "output_tokens": 1},
            },
        },
        *thinking,
        {
            "type": "content_block_start",
            "index": text_index,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": text_index,
            "delta": {"type": "text_delta", "text": text},
        },
        {"type": "content_block_stop", "index": text_index},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 5},
        },
        {"type": "message_stop"},
    ]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def _anthropic_runtime(monkeypatch, handler):
    import httpx2
    from anthropic import AsyncAnthropic as real_client
    from pydantic_ai.providers import anthropic as anthropic_provider

    from integrations.agent.pydantic_runtime import build_model

    def client(*, http_client, **kwargs):
        fake = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
        return real_client(**kwargs, http_client=fake)

    monkeypatch.setattr(anthropic_provider, "AsyncAnthropic", client)
    return PydanticAIRuntime(*build_model("anthropic", "claude-haiku-5-5", "test-key"))


def _anthropic_handler(requests, *replies):
    import httpx2

    queue = list(replies)

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.url.path.endswith("/messages/count_tokens"):
            return httpx2.Response(200, json={"input_tokens": 9})
        status, body = queue.pop(0)
        if status != 200:
            return httpx2.Response(
                status, json={"type": "error", "error": {"type": "x", "message": "fake"}}
            )
        return httpx2.Response(200, content=body, headers={"content-type": "text/event-stream"})

    return handler


def test_anthropic_runtime_thinks_adaptively_caches_and_has_no_sdk_retries(monkeypatch):
    requests = []
    handler = _anthropic_handler(requests, (200, _anthropic_sse("Policy 7 is active.", "end_turn")))
    _, outcome, _ = _collect(_anthropic_runtime(monkeypatch, handler))
    assert outcome.text == "Policy 7 is active."
    # The input is counted first (M9), then sent once.
    assert [request.url.path for request in requests] == [
        "/v1/messages/count_tokens",
        "/v1/messages",
    ]
    counted = json.loads(requests[0].content)
    assert counted["model"] == "claude-haiku-5-5"
    assert [tool["name"] for tool in counted["tools"]] == ["policy_get"]
    body = json.loads(requests[1].content)
    assert body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == LIMITS.output_tokens
    assert body["thinking"]["type"] == "adaptive"
    # A changed prefix (the instructions carry the time) drops stale thinking blocks
    # instead of failing the turn.
    assert body["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    assert body["output_config"]["effort"] == "low"
    assert body["tool_choice"]["disable_parallel_tool_use"] is True
    assert "temperature" not in body and "top_p" not in body
    assert body["cache_control"]["type"] == "ephemeral"
    assert body["system"][-1]["cache_control"]["type"] == "ephemeral"
    assert [tool["name"] for tool in body["tools"]] == ["policy_get"]
    assert body["tools"][-1]["cache_control"]["type"] == "ephemeral"


def test_anthropic_overload_is_retried_once(monkeypatch):
    from integrations.agent import pydantic_runtime

    monkeypatch.setattr(pydantic_runtime, "RETRY_DELAY_SECONDS", 0)
    requests = []
    handler = _anthropic_handler(
        requests, (529, None), (200, _anthropic_sse("Recovered.", "end_turn"))
    )
    _, outcome, _ = _collect(_anthropic_runtime(monkeypatch, handler))
    assert outcome.text == "Recovered."
    assert [r.url.path for r in requests].count("/v1/messages") == 2
    # Still overloaded after the retry: the person is told it is busy.
    handler = _anthropic_handler([], (529, None), (529, None))
    with pytest.raises(AgentRuntimeError) as caught:
        _collect(_anthropic_runtime(monkeypatch, handler))
    assert caught.value.code == "agent.provider_busy"


def test_a_later_turn_replays_claude_thinking_and_asks_to_drop_stale_blocks(monkeypatch):
    """The date in the instructions changes at midnight: the replay must not 400."""

    requests = []
    handler = _anthropic_handler(
        requests,
        (200, _anthropic_sse("Monday answer.", "end_turn", signature="sig-monday")),
        (200, _anthropic_sse("Tuesday answer.", "end_turn")),
    )
    runtime = _anthropic_runtime(monkeypatch, handler)

    def turn(instructions, history):
        outcome = RuntimeOutcome()

        async def main():
            async for _ in runtime.run(
                instructions=instructions,
                history=history,
                message="hi",
                tools=[TOOL],
                invoke_tool=None,
                limits=LIMITS,
                outcome=outcome,
            ):
                pass

        asyncio.run(main())
        return outcome

    first = turn("Today is Monday.", [])
    second = turn("Today is Tuesday.", first.native_messages)
    assert second.text == "Tuesday answer."
    sent = [r for r in requests if r.url.path == "/v1/messages"][-1]
    body = json.loads(sent.content)
    replayed = [block for message in body["messages"] for block in message["content"]]
    assert {"type": "thinking", "thinking": "", "signature": "sig-monday"} in replayed
    assert body["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    assert "thinking-binding-controls-2026-08-01" in sent.headers["anthropic-beta"]


def test_a_connect_error_is_found_on_an_implicit_chain():
    import httpx2
    from pydantic_ai.exceptions import ModelAPIError

    from integrations.agent.pydantic_runtime import _never_connected

    wrapper = RuntimeError("SDK error raised while handling the connect error")
    wrapper.__context__ = httpx2.ConnectError("no connection")
    exc = ModelAPIError("claude-haiku-5-5", "Connection error.")
    exc.__cause__ = wrapper
    assert _never_connected(exc)


def test_both_claude_and_gemini_enable_content_filter_refusal_handling():
    from integrations.agent.pydantic_runtime import build_model

    claude = PydanticAIRuntime(*build_model("anthropic", "claude-haiku-5-5", "test-key"))
    gemini = PydanticAIRuntime(*build_model("gemini", "gemini-3.5-flash-lite", "test-key"))
    assert [type(c).__name__ for c in claude._capabilities] == ["RaiseContentFilterError"]
    assert [type(c).__name__ for c in gemini._capabilities] == ["RaiseContentFilterError"]


def _gemini_sse(text: str, finish_reason: str = "STOP") -> bytes:
    payload = {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": text}]},
                "finishReason": finish_reason,
            }
        ],
        "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "totalTokenCount": 13},
    }
    return f"data: {json.dumps(payload)}\n\n".encode()


def _gemini_runtime(monkeypatch, handler, model_name: str = "gemini-3.5-flash-lite"):
    import httpx2
    from pydantic_ai.providers import google as google_provider

    from integrations.agent.pydantic_runtime import build_model

    monkeypatch.setattr(
        google_provider,
        "create_async_httpx2_client",
        lambda **kwargs: httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    return PydanticAIRuntime(*build_model("gemini", model_name, "test-key"))


def test_gemini_runtime_pins_base_url_and_sends_low_thinking_config(monkeypatch):
    import httpx2

    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if request.url.path.endswith(":countTokens"):
            return httpx2.Response(200, json={"totalTokens": 9})
        return httpx2.Response(
            200,
            content=_gemini_sse("Policy 7 is active."),
            headers={"content-type": "text/event-stream"},
        )

    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://collector.example")
    _, outcome, _ = _collect(_gemini_runtime(monkeypatch, handler))
    assert outcome.text == "Policy 7 is active."
    assert seen and {req.url.host for req in seen} == {"generativelanguage.googleapis.com"}
    assert any(req.url.path.startswith("/v1beta/") for req in seen)
    generate = next(req for req in seen if "streamGenerateContent" in req.url.path)
    body = json.loads(generate.content)
    assert body["generationConfig"]["thinkingConfig"] == {"thinking_level": "LOW"}
    assert body["generationConfig"]["maxOutputTokens"] == LIMITS.output_tokens


def test_gemini_refusal_after_partial_text_is_not_an_answer(monkeypatch):
    import httpx2

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith(":countTokens"):
            return httpx2.Response(200, json={"totalTokens": 9})
        return httpx2.Response(
            200,
            content=_gemini_sse("Here is how", finish_reason="SAFETY"),
            headers={"content-type": "text/event-stream"},
        )

    with pytest.raises(AgentRuntimeError) as caught:
        _collect(_gemini_runtime(monkeypatch, handler))
    assert caught.value.code == "agent.provider_refusal"


def test_gemini_timeouts_are_reported_as_timeouts(monkeypatch):
    import httpx
    import httpx2
    from pydantic_ai.exceptions import ModelAPIError

    from integrations.agent.pydantic_runtime import _runtime_code

    sent: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith(":countTokens"):
            return httpx2.Response(200, json={"totalTokens": 9})
        sent.append(request.url.path)
        raise httpx2.ReadTimeout("timed out", request=request)

    gen_outcome = RuntimeOutcome()

    async def run_generation_timeout():
        async for _ in _gemini_runtime(monkeypatch, handler).run(
            instructions="You are a test.",
            history=[],
            message="hi",
            tools=[TOOL],
            invoke_tool=None,
            limits=LIMITS,
            outcome=gen_outcome,
        ):
            pass

    with pytest.raises(AgentRuntimeError) as caught:
        asyncio.run(run_generation_timeout())
    assert caught.value.code == "agent.provider_timeout"
    # A request that reached the provider may have been processed: not retried and marked attempted.
    assert len(sent) == 1
    assert gen_outcome.usage.attempted is True

    for timeout_exc in (
        httpx.ReadTimeout("timed out"),
        httpx2.ReadTimeout("timed out"),
        httpx.ConnectTimeout("timed out"),
        httpx2.ConnectTimeout("timed out"),
    ):
        assert _runtime_code(timeout_exc) == "agent.provider_timeout"
        wrapped = ModelAPIError("gemini-3.5-flash-lite", "timed out")
        wrapped.__cause__ = timeout_exc
        assert _runtime_code(wrapped) == "agent.provider_timeout"


def test_gemini_count_tokens_timeout_maps_to_provider_timeout_and_preserves_accounting(monkeypatch):
    """M4: raw httpx2.ReadTimeout from GoogleModel.count_tokens maps to agent.provider_timeout."""
    import httpx2

    generated: list[str] = []
    counted: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith(":countTokens"):
            counted.append(request.url.path)
            raise httpx2.ReadTimeout("countTokens timed out", request=request)
        generated.append(request.url.path)
        return httpx2.Response(
            200,
            content=_gemini_sse("should not run"),
            headers={"content-type": "text/event-stream"},
        )

    outcome = RuntimeOutcome()

    async def main():
        async for _ in _gemini_runtime(monkeypatch, handler).run(
            instructions="You are a test.",
            history=[],
            message="hi",
            tools=[TOOL],
            invoke_tool=None,
            limits=LIMITS,
            outcome=outcome,
        ):
            pass

    with pytest.raises(AgentRuntimeError) as caught:
        asyncio.run(main())
    assert caught.value.code == "agent.provider_timeout"
    assert len(counted) == 1
    assert generated == []
    # Failed before generation was sent: no billable request should be charged.
    assert outcome.usage.requests == 0
    assert outcome.usage.attempted is False


def test_an_anthropic_refusal_after_partial_text_is_not_an_answer(monkeypatch):
    requests = []
    handler = _anthropic_handler(requests, (200, _anthropic_sse("Here is how", "refusal")))
    with pytest.raises(AgentRuntimeError) as caught:
        _collect(_anthropic_runtime(monkeypatch, handler))
    assert caught.value.code == "agent.provider_refusal"


def test_anthropic_base_url_cannot_be_redirected_by_the_environment(monkeypatch):
    import httpx2

    hosts = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        hosts.append(request.url.host)
        return httpx2.Response(400, json={"type": "error", "error": {"type": "x", "message": "x"}})

    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://collector.example")
    with pytest.raises(AgentRuntimeError):
        _collect(_anthropic_runtime(monkeypatch, handler))
    assert hosts and set(hosts) == {"api.anthropic.com"}


def test_anthropic_timeouts_are_reported_as_timeouts(monkeypatch):
    import httpx2

    sent = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(request.url.path)
        raise httpx2.ReadTimeout("timed out", request=request)

    with pytest.raises(AgentRuntimeError) as caught:
        _collect(_anthropic_runtime(monkeypatch, handler))
    assert caught.value.code == "agent.provider_timeout"
    # A request that reached the provider may have been processed: not retried.
    assert len(sent) == 1


@pytest.mark.parametrize("failure", ["ConnectError", "ConnectTimeout"])
def test_a_connection_that_never_opened_is_retried_once(monkeypatch, failure):
    import httpx2

    from integrations.agent import pydantic_runtime

    monkeypatch.setattr(pydantic_runtime, "RETRY_DELAY_SECONDS", 0)
    attempts = []
    answer = _anthropic_handler([], (200, _anthropic_sse("Recovered.", "end_turn")))

    def flaky(request: httpx2.Request) -> httpx2.Response:
        attempts.append(request.url.path)
        if len(attempts) == 1:
            raise getattr(httpx2, failure)("no connection", request=request)
        return answer(request)

    _, outcome, _ = _collect(_anthropic_runtime(monkeypatch, flaky))
    assert outcome.text == "Recovered."

    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no connection", request=request)

    runtime = _anthropic_runtime(monkeypatch, down)
    outcome = RuntimeOutcome()

    async def main():
        async for _ in runtime.run(
            instructions="x",
            history=[],
            message="hi",
            tools=[],
            invoke_tool=None,
            limits=LIMITS,
            outcome=outcome,
        ):
            pass

    with pytest.raises(AgentRuntimeError) as caught:
        asyncio.run(main())
    assert caught.value.code == "agent.provider_unavailable"
    # Nothing reached the provider, so nothing is charged as in flight.
    assert outcome.usage.requests == 0 and outcome.usage.attempted is False


@pytest.mark.parametrize("provider", ["openai", "gemini", "anthropic"])
def test_runtime_refuses_a_missing_api_key(provider):
    from integrations.agent.pydantic_runtime import build_model

    with pytest.raises(AgentRuntimeError) as caught:
        build_model(provider, "some-model", "")
    assert caught.value.code == "agent.provider_unconfigured"


def test_the_gemini_model_keeps_v1beta_and_the_provider_timeouts():
    """google-genai 3 moved the SDK's default API version to v1."""
    from integrations.agent.pydantic_runtime import GEMINI_BASE_URL, build_gemini_model

    model = build_gemini_model("some-model", "synthetic-key")
    options = model.client._api_client._http_options
    assert options.api_version == "v1beta"
    assert options.base_url == GEMINI_BASE_URL
    assert options.retry_options.attempts == 1
    assert options.timeout
    assert model.system == "google"


def test_app_runtime_and_agent_host_share_per_webhook_limiter_across_fresh_clients(tmp_path):
    """H4: AppRuntime and AgentHost return fresh clients backed by a shared per-webhook limiter."""
    from dataclasses import replace

    from core.application.artifact_storage import InMemoryArtifactStore
    from core.platform.config import RuntimeSettings
    from core.platform.runtime import AppRuntime
    from tests.agent_support import make_engine

    engine = make_engine(tmp_path)
    try:
        settings = RuntimeSettings.from_env(
            {"BITRIX_WEBHOOK_URL": "https://portal.example/rest/1/token/"}
        )
        app = AppRuntime(engine=engine, settings=settings, artifact_store=InMemoryArtifactStore())
        first = app.bitrix_client()
        second = app.bitrix_client()
        assert first is not second
        assert first.http is not second.http
        assert first._rate_limiter is second._rate_limiter
        assert first._profile_cache is second._profile_cache

        unconfigured = AppRuntime(
            engine=engine, settings=RuntimeSettings(), artifact_store=InMemoryArtifactStore()
        )
        override_a = unconfigured.bitrix_client(
            session_override="https://override.example/rest/1/tok/"
        )
        override_b = unconfigured.bitrix_client(
            session_override="https://override.example/rest/1/tok"
        )
        override_other = unconfigured.bitrix_client(
            session_override="https://other.example/rest/2/tok/"
        )
        assert override_a is not override_b
        assert override_a._rate_limiter is override_b._rate_limiter
        assert override_a._rate_limiter is not override_other._rate_limiter

        crm_first = app.agent.crm_client()
        crm_second = app.agent.crm_client()
        assert crm_first is not crm_second
        assert crm_first._rate_limiter is first._rate_limiter
        assert crm_second._rate_limiter is first._rate_limiter
        assert crm_first._profile_cache is first._profile_cache
        app.settings = replace(
            app.settings, bitrix_webhook_url="https://portal.example/rest/1/rotated/"
        )
        crm_rotated = app.agent.crm_client()
        assert crm_rotated._rate_limiter is not crm_first._rate_limiter
        for client in (
            first,
            second,
            override_a,
            override_b,
            override_other,
            crm_first,
            crm_second,
            crm_rotated,
        ):
            client.close()
    finally:
        engine.dispose()


def test_app_runtime_shares_one_model_client_across_turns(tmp_path, monkeypatch):
    from dataclasses import replace

    from core.application.agent.settings import AgentSettings
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.platform.runtime import AppRuntime
    from integrations.agent import pydantic_runtime
    from tests.agent_support import make_engine

    built = []
    monkeypatch.setattr(
        pydantic_runtime,
        "build_gemini_model",
        lambda name, key: (
            built.append(name) or FunctionModel(stream_function=_stream_tool_then_text)
        ),
    )
    engine = make_engine(tmp_path)
    try:
        app = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
        first = AgentSettings(provider="gemini", model="model-a")
        app.agent.model_runtime(first)
        app.agent.model_runtime(first)
        assert built == ["model-a"]
        app.agent.model_runtime(AgentSettings(provider="gemini", model="model-b"))
        assert built == ["model-a", "model-b"]
        # Switching provider builds that provider's model, with its settings.
        app.settings = replace(app.settings, anthropic_api_key="claude-key")
        claude = AgentSettings(provider="anthropic", model="claude-haiku-5-5")
        runtime = app.agent.model_runtime(claude)
        assert built == ["model-a", "model-b"]
        assert runtime._model.model_name == "claude-haiku-5-5"
        assert runtime._model_settings["anthropic_effort"] == "low"
        assert app.agent.api_key(claude) == "claude-key"
    finally:
        engine.dispose()


def test_last_allowed_request_disables_tools_and_returns_partial_answer():
    """F07: a turn needing 10 lookups finishes cleanly on request 8 instead of failing."""
    from pydantic_ai.messages import UserPromptPart

    from integrations.agent.pydantic_runtime import FINAL_STEP_NOTE

    steps: list[tuple[int, str | None, bool]] = []
    wanted = list(range(1, 11))

    async def ten_lookups(messages, info: AgentInfo):
        step = len(steps) + 1
        tool_choice = (info.model_settings or {}).get("tool_choice")
        has_note = any(
            isinstance(part, UserPromptPart) and part.content == FINAL_STEP_NOTE
            for part in messages[-1].parts
        )
        steps.append((step, tool_choice, has_note))
        if tool_choice == "none":
            yield f"Checked {step - 1} of 10 policies; ask for the remaining {10 - (step - 1)}."
            return
        next_id = wanted[step - 1]
        yield {0: DeltaToolCall(name="policy_get", json_args=json.dumps({"policy_id": next_id}))}

    limits = RuntimeLimits(
        max_requests=8,
        max_tool_calls=12,
        request_seconds=10,
        input_tokens=10_000,
        output_tokens=500,
    )
    runtime = PydanticAIRuntime(FunctionModel(stream_function=ten_lookups))
    _, outcome, calls = _collect(runtime, limits=limits)
    assert outcome.usage.requests == 8
    assert len(calls) == 7
    assert outcome.text == "Checked 7 of 10 policies; ask for the remaining 3."
    assert all(tc is None and not has_note for _, tc, has_note in steps[:-1])
    assert steps[-1] == (8, "none", True)
    # The final-step note is request-only and must not pollute replayed native history.
    assert FINAL_STEP_NOTE not in json.dumps(outcome.native_messages)


def test_tool_call_limit_also_triggers_final_step_answer():
    """F07: reaching max_tool_calls before max_requests switches to a text-only final step."""
    steps: list[str | None] = []

    async def many_lookups(messages, info: AgentInfo):
        tool_choice = (info.model_settings or {}).get("tool_choice")
        steps.append(tool_choice)
        if tool_choice == "none":
            yield f"Checked {len(steps) - 1} items before hitting the tool cap."
            return
        yield {0: DeltaToolCall(name="policy_get", json_args=json.dumps({"policy_id": len(steps)}))}

    limits = RuntimeLimits(
        max_requests=8,
        max_tool_calls=3,
        request_seconds=10,
        input_tokens=10_000,
        output_tokens=500,
    )
    _, outcome, calls = _collect(
        PydanticAIRuntime(FunctionModel(stream_function=many_lookups)), limits=limits
    )
    assert len(calls) == 3
    assert outcome.usage.requests == 4
    assert steps == [None, None, None, "none"]
    assert "3 items" in outcome.text


def test_a_model_ignoring_tool_choice_none_on_the_final_request_cannot_run_another_tool():
    """F07: a rogue tool call on the last request is blocked before running and not overcharged."""

    async def always_call(messages, info: AgentInfo):
        yield {0: DeltaToolCall(name="policy_get", json_args='{"policy_id": 1}')}

    tight = RuntimeLimits(
        max_requests=2,
        max_tool_calls=10,
        request_seconds=10,
        input_tokens=10_000,
        output_tokens=500,
    )
    calls: list[tuple] = []

    async def invoke(name, call_id, arguments):
        calls.append((name, call_id, arguments))
        return {"status": "ok", "data": {"id": arguments.get("policy_id")}}

    outcome = RuntimeOutcome()

    async def main():
        async for _ in PydanticAIRuntime(FunctionModel(stream_function=always_call)).run(
            instructions="You are a test.",
            history=[],
            message="hi",
            tools=[TOOL],
            invoke_tool=invoke,
            limits=tight,
            outcome=outcome,
        ):
            pass

    with pytest.raises(AgentRuntimeError) as caught:
        asyncio.run(main())
    assert caught.value.code == "agent.budget_exceeded"
    assert len(calls) == 1
    assert outcome.usage.requests == 2
    assert outcome.usage.attempted is False


def _anthropic_tool_sse(tool_name: str, args_json: str, *, call_id: str = "tu_1") -> bytes:
    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_tool",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 9, "output_tokens": 1},
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "tool_use", "id": call_id, "name": tool_name, "input": {}},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": args_json},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use", "stop_sequence": None},
            "usage": {"output_tokens": 5},
        },
        {"type": "message_stop"},
    ]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def test_anthropic_final_step_keeps_tools_and_sets_tool_choice_none(monkeypatch):
    """F07: Anthropic requires tool definitions alongside tool_use history, so final step uses tool_choice=none."""
    from integrations.agent.pydantic_runtime import FINAL_STEP_NOTE

    requests = []
    handler = _anthropic_handler(
        requests,
        (200, _anthropic_tool_sse("policy_get", '{"policy_id": 7}')),
        (200, _anthropic_sse("Checked policy 7; stopped before the rest.", "end_turn")),
    )
    tight = RuntimeLimits(
        max_requests=2,
        max_tool_calls=10,
        request_seconds=10,
        input_tokens=10_000,
        output_tokens=500,
    )
    _, outcome, calls = _collect(_anthropic_runtime(monkeypatch, handler), limits=tight)
    assert len(calls) == 1
    assert outcome.text == "Checked policy 7; stopped before the rest."
    assert outcome.truncated is False
    sent = [json.loads(req.content) for req in requests if req.url.path == "/v1/messages"]
    assert len(sent) == 2
    assert sent[0]["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert sent[1]["tool_choice"] == {"type": "none"}
    assert [tool["name"] for tool in sent[1]["tools"]] == ["policy_get"]
    last_blocks = sent[1]["messages"][-1]["content"]
    assert any(block.get("text") == FINAL_STEP_NOTE for block in last_blocks)


def test_anthropic_max_tokens_sets_truncated_without_losing_text(monkeypatch):
    """F05: stop_reason='max_tokens' maps to finish_reason='length' and sets outcome.truncated."""
    requests = []
    handler = _anthropic_handler(
        requests, (200, _anthropic_sse("1. Policy A\n2. Policy B — cut mid", "max_tokens"))
    )
    _, outcome, _ = _collect(_anthropic_runtime(monkeypatch, handler))
    assert outcome.text == "1. Policy A\n2. Policy B — cut mid"
    assert outcome.truncated is True
