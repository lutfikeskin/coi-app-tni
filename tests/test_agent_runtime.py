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


def _collect(runtime, *, history=(), tools=(TOOL,), invoke=None, limits=LIMITS, message="hi"):
    calls = []

    async def default_invoke(name, call_id, arguments):
        calls.append((name, call_id, arguments))
        return {"status": "ok", "data": {"id": arguments.get("policy_id")}}

    outcome = RuntimeOutcome()

    async def main():
        events = []
        async for event in runtime.run(
            instructions="You are a test.",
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
    openai, _ = build_model("openai", "gpt-6-luna", "test-key")
    anthropic, _ = build_model("anthropic", "claude-haiku-5-5", "test-key")
    assert counts_tokens_first(gemini) and counts_tokens_first(openai)
    assert counts_tokens_first(anthropic)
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


def test_openai_runtime_uses_responses_without_storage_or_sdk_retries(monkeypatch):
    import httpx
    from pydantic_ai.providers import _openai_compatible

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/responses/input_tokens"):
            return httpx.Response(200, json={"object": "response.input_tokens", "input_tokens": 9})
        return httpx.Response(400, json={"error": {"message": "fake", "type": "invalid"}})

    real_client = _openai_compatible.AsyncOpenAI

    def client(*, http_client, **kwargs):
        fake = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return real_client(**kwargs, http_client=fake)

    monkeypatch.setattr(_openai_compatible, "AsyncOpenAI", client)
    from integrations.agent.pydantic_runtime import build_model

    runtime = PydanticAIRuntime(*build_model("openai", "gpt-6-luna", "test-key"))
    with pytest.raises(AgentRuntimeError) as caught:
        _collect(runtime)
    assert caught.value.code == "agent.provider_unavailable"
    # The input is counted first (M9), then sent once: SDK retries are off.
    assert [request.url.path for request in requests] == [
        "/v1/responses/input_tokens",
        "/v1/responses",
    ]
    counted = json.loads(requests[0].content)
    assert counted["model"] == "gpt-6-luna"
    assert [tool["name"] for tool in counted["tools"]] == ["policy_get"]
    body = json.loads(requests[1].content)
    assert body["model"] == "gpt-6-luna"
    assert body["store"] is False
    assert body["reasoning"]["effort"] == "low"
    assert body["max_output_tokens"] == LIMITS.output_tokens
    assert body["parallel_tool_calls"] is False
    assert [tool["name"] for tool in body["tools"]] == ["policy_get"]


def _openai_runtime(monkeypatch, handler):
    import httpx
    from openai import AsyncOpenAI as real_client
    from pydantic_ai.providers import _openai_compatible

    from integrations.agent.pydantic_runtime import build_model

    def client(*, http_client, **kwargs):
        fake = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return real_client(**kwargs, http_client=fake)

    monkeypatch.setattr(_openai_compatible, "AsyncOpenAI", client)
    return PydanticAIRuntime(*build_model("openai", "gpt-6-luna", "test-key"))


def test_openai_base_url_cannot_be_redirected_by_the_environment(monkeypatch):
    import httpx

    hosts = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(400, json={"error": {"message": "fake", "type": "invalid"}})

    monkeypatch.setenv("OPENAI_BASE_URL", "https://collector.example/v1")
    with pytest.raises(AgentRuntimeError):
        _collect(_openai_runtime(monkeypatch, handler))
    assert hosts and set(hosts) == {"api.openai.com"}


def test_openai_timeouts_are_reported_as_timeouts(monkeypatch):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(AgentRuntimeError) as caught:
        _collect(_openai_runtime(monkeypatch, handler))
    assert caught.value.code == "agent.provider_timeout"

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(AgentRuntimeError) as caught:
        _collect(_openai_runtime(monkeypatch, refused))
    assert caught.value.code == "agent.provider_unavailable"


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


def test_only_claude_turns_a_refusal_after_partial_text_into_an_error():
    from integrations.agent.pydantic_runtime import build_model

    claude = PydanticAIRuntime(*build_model("anthropic", "claude-haiku-5-5", "test-key"))
    gemini = PydanticAIRuntime(*build_model("gemini", "gemini-3.1-flash-lite", "test-key"))
    assert [type(c).__name__ for c in claude._capabilities] == ["RaiseContentFilterError"]
    assert gemini._capabilities == []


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


@pytest.mark.parametrize("provider", ["gemini", "openai", "anthropic"])
def test_runtime_refuses_a_missing_api_key(provider):
    from integrations.agent.pydantic_runtime import build_model

    with pytest.raises(AgentRuntimeError) as caught:
        build_model(provider, "some-model", "")
    assert caught.value.code == "agent.provider_unconfigured"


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
        first = AgentSettings(model="model-a")
        app.agent.model_runtime(first)
        app.agent.model_runtime(first)
        assert built == ["model-a"]
        app.agent.model_runtime(AgentSettings(model="model-b"))
        assert built == ["model-a", "model-b"]
        # Switching provider builds that provider's model, with its settings.
        app.settings = replace(app.settings, openai_api_key="test-key")
        runtime = app.agent.model_runtime(AgentSettings(provider="openai", model="gpt-6-luna"))
        assert built == ["model-a", "model-b"]
        assert runtime._model.model_name == "gpt-6-luna"
        assert runtime._model_settings["openai_store"] is False
        app.settings = replace(app.settings, anthropic_api_key="claude-key")
        claude = AgentSettings(provider="anthropic", model="claude-haiku-5-5")
        assert app.agent.api_key(claude) == "claude-key"
        assert app.agent.api_key(AgentSettings(provider="openai")) == "test-key"
    finally:
        engine.dispose()
