"""Pydantic AI runtime adapter.

Only product events and JSON-serialized native messages leave this module. The
adapter registers exactly the tools it is given; it never enables code
execution, web access, MCP servers or other framework built-ins.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from typing import Any

import pydantic_ai
from pydantic_ai import Agent, RunContext, Tool
from pydantic_ai import exceptions as pai_exc
from pydantic_ai import messages as pai_msg
from pydantic_ai.capabilities import AbstractCapability, RaiseContentFilterError
from pydantic_ai.models import Model, ModelRequestContext
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage, UsageLimits
from pydantic_core import ValidationError as CoreValidationError

from core.application.agent import contracts
from core.application.agent.settings import ReasoningEffort

CODEC = "pydantic_ai.messages.v1"
pydantic_ai.BANNER_ENABLED = False
PROVIDER_ATTEMPTS, RETRY_DELAY_SECONDS = 2, 1.5
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504, 529})
FINAL_STEP_NOTE = (
    "[Application note, not written by the person: this is the final step of this reply "
    "and no more tool calls are available. Answer with what you have found so far, and "
    "state clearly what you could not check or finish.]"
)
# Functions that run before any request is sent (safe side: renames default to charged).
_BEFORE_SENDING = frozenset(
    {
        "_prepare_request",
        "_prepare_resume_request",
        "_apply_before_model_request",
        "check_before_tool_call",
        "before_tool_execute",
    }
)
_RUNTIME_ERROR_MAP = {
    pai_exc.UsageLimitExceeded: "agent.budget_exceeded",
    pai_exc.ContentFilterError: "agent.provider_refusal",
    TimeoutError: "agent.provider_timeout",
    pai_exc.UnexpectedModelBehavior: "agent.model_no_answer",
}
ANTHROPIC_SETTINGS = {
    "anthropic_thinking": {
        "type": "adaptive",
        "block_binding": {"prefix_mismatch_behavior": "drop_block"},
    },
    "anthropic_effort": "low",
    "anthropic_cache_tool_definitions": True,
    "anthropic_cache_instructions": True,
    "anthropic_cache": True,
}
# Matches Anthropic's effort="low" and prevents Gemini 3.5 / 4 default thinking from
# consuming the output token budget before visible text is emitted.
GEMINI_SETTINGS = {
    "google_thinking_config": {"thinking_level": "LOW"},
}
# Explicit so provider base URL environment variables cannot redirect traffic.
ANTHROPIC_BASE_URL = "https://api.anthropic.com"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
OPENAI_BASE_URL = "https://api.openai.com/v1"


def codec_for(provider: str) -> str:
    # Responses replays complete turns with encrypted reasoning and paired calls.
    # Never mix these with old provider histories, even for a reused model name.
    return f"{CODEC}.openai-responses" if provider == "openai" else CODEC


def encode_messages(messages: Sequence[Any]) -> list[dict[str, Any]]:
    return pai_msg.ModelMessagesTypeAdapter.dump_python(list(messages), mode="json")


def decode_messages(payload: Sequence[dict[str, Any]]) -> list[Any]:
    try:
        return pai_msg.ModelMessagesTypeAdapter.validate_python(list(payload))
    except (CoreValidationError, TypeError, ValueError) as exc:
        raise contracts.AgentRuntimeError("agent.history_incompatible") from exc


def counts_tokens_first(model: Model) -> bool:
    return type(model).count_tokens is not Model.count_tokens


def _refused_before_sending(exc: BaseException) -> bool:
    tb = exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_name in _BEFORE_SENDING:
            return True
        tb = tb.tb_next
    return False


def _errors(module: str, *names: str) -> tuple[type[BaseException], ...]:
    try:
        loaded = importlib.import_module(module)
    except ImportError:  # pragma: no cover
        return ()
    return tuple(getattr(loaded, n) for n in names)


def _caused_by(exc: BaseException, types: tuple[type[BaseException], ...]) -> bool:
    cause = exc.__cause__ or exc.__context__
    for _ in range(5):
        if cause is None:
            return False
        if isinstance(cause, types):
            return True
        cause = cause.__cause__ or cause.__context__
    return False


def _never_connected(exc: BaseException) -> bool:
    t = (
        *_errors("httpx", "ConnectError", "ConnectTimeout"),
        *_errors("httpx2", "ConnectError", "ConnectTimeout"),
    )
    return _caused_by(exc, t)


def _timeout_errors() -> tuple[type[BaseException], ...]:
    return (
        TimeoutError,
        *_errors("openai", "APITimeoutError"),
        *_errors("anthropic", "APITimeoutError"),
        *_errors("httpx", "TimeoutException"),
        *_errors("httpx2", "TimeoutException"),
    )


def _runtime_code(exc: BaseException) -> str | None:
    if hit := next((c for cls, c in _RUNTIME_ERROR_MAP.items() if isinstance(exc, cls)), None):
        return hit
    timeout_errors = _timeout_errors()
    if isinstance(exc, timeout_errors):
        return "agent.provider_timeout"
    if isinstance(exc, pai_exc.ModelHTTPError):
        if exc.status_code in (401, 403):
            return "agent.provider_unconfigured"
        if exc.status_code == 408:
            return "agent.provider_timeout"
        return (
            "agent.provider_busy" if exc.status_code in (429, 529) else "agent.provider_unavailable"
        )
    if isinstance(exc, pai_exc.ModelAPIError):
        return (
            "agent.provider_timeout"
            if _caused_by(exc, timeout_errors)
            else "agent.provider_unavailable"
        )
    return None


class _FinalStepCapability(AbstractCapability[Any]):
    """Make the last allowed request text-only (``tool_choice='none'``) to return a partial answer."""

    def __init__(self, max_requests: int, max_tool_calls: int) -> None:
        self._max_requests, self._max_tool_calls = max_requests, max_tool_calls

    async def before_model_request(
        self, ctx: RunContext[Any], req: ModelRequestContext
    ) -> ModelRequestContext:
        if not req.model_request_parameters.function_tools or (
            ctx.usage.requests < self._max_requests - 1
            and ctx.usage.tool_calls < self._max_tool_calls
        ):
            return req
        req.model_settings = ModelSettings(**{**(req.model_settings or {}), "tool_choice": "none"})
        msgs = list(req.messages)
        if msgs and isinstance(msgs[-1], pai_msg.ModelRequest):
            msgs[-1] = replace(
                msgs[-1], parts=[*msgs[-1].parts, pai_msg.UserPromptPart(FINAL_STEP_NOTE)]
            )
            req.messages = msgs
        return req

    async def before_tool_execute(
        self, ctx: RunContext[Any], *, call: Any, tool_def: Any, args: Any
    ) -> Any:
        if ctx.usage.requests >= self._max_requests:
            raise pai_exc.UsageLimitExceeded(
                f"The next tool call would exceed the request_limit of {self._max_requests}"
            )
        return args


def _strict_parameters(schema: dict[str, Any], optional: set[str]) -> dict[str, Any]:
    """Represent omitted tool arguments as null on the strict Responses wire."""
    schema = copy.deepcopy(schema)
    for name in optional:
        field = schema["properties"][name]
        if not any(option.get("type") == "null" for option in field.get("anyOf", ())):
            schema["properties"][name] = {"anyOf": [field, {"type": "null"}]}
    # PydanticAI's strict transformer requires every field and removes defaults.
    return schema


class PydanticAIRuntime:
    def __init__(self, model: Model, model_settings: ModelSettings | None = None) -> None:
        if model.system == "openai":
            from pydantic_ai.models.openai import OpenAIResponsesModel

            if not isinstance(model, OpenAIResponsesModel):
                # Reasoning and function calls must use Responses together on GPT-6.
                raise contracts.AgentRuntimeError("agent.provider_unconfigured")
        self._model, self._model_settings = model, model_settings or ModelSettings()
        self.codec = codec_for(model.system)
        self._count_tokens_first = counts_tokens_first(model)
        self._capabilities = [RaiseContentFilterError()]

    def _tools(
        self, tools: Sequence[contracts.RuntimeTool], invoke_tool: contracts.InvokeTool
    ) -> list[Tool]:
        strict = self._model.system == "openai"
        optional: dict[str, set[str]] = {}

        async def call(ctx: RunContext[None], **args: Any):
            name = ctx.tool_name or ""
            if strict:
                # Let the original ToolInput apply defaults and cross-field rules.
                args = {k: v for k, v in args.items() if v is not None or k not in optional[name]}
            return await invoke_tool(name, ctx.tool_call_id or "", args)

        built = []
        for s in tools:
            schema = s.parameters
            if strict:
                optional[s.name] = set(schema["properties"]).difference(schema.get("required", ()))
                schema = _strict_parameters(schema, optional[s.name])
            kw = {
                "name": s.name,
                "description": s.description,
                "json_schema": schema,
                "takes_ctx": True,
                "sequential": True,
            }
            tool = Tool.from_schema(call, **kw)
            if strict:
                tool.strict = True
            built.append(tool)
        return built

    async def run(
        self,
        *,
        instructions: str,
        dynamic_instructions: str = "",
        history: Sequence[dict[str, Any]],
        message: str,
        tools: Sequence[contracts.RuntimeTool],
        invoke_tool: contracts.InvokeTool,
        limits: contracts.RuntimeLimits,
        outcome: contracts.RuntimeOutcome,
    ) -> AsyncIterator[dict[str, Any]]:
        caps = [
            *self._capabilities,
            _FinalStepCapability(limits.max_requests, limits.max_tool_calls),
        ]
        agent = Agent(
            self._model,
            instructions=[
                instructions,
                pai_msg.InstructionPart(content=dynamic_instructions, dynamic=True),
            ],
            tools=self._tools(tools, invoke_tool),
            output_type=str,
            retries=1,
            capabilities=caps,
        )
        usage = RunUsage()
        extra = {
            "max_tokens": limits.output_tokens,
            "timeout": float(limits.request_seconds),
            "parallel_tool_calls": False,
        }
        settings = ModelSettings(**{**copy.deepcopy(self._model_settings), **extra})
        ulim = UsageLimits(
            request_limit=limits.max_requests,
            tool_calls_limit=limits.max_tool_calls,
            per_request_input_tokens_limit=limits.input_tokens,
            count_tokens_before_request=self._count_tokens_first,
        )
        in_flight = True
        try:
            try:
                for attempt in range(PROVIDER_ATTEMPTS):
                    started, in_flight = False, True
                    try:
                        hist = decode_messages(history)
                        async with agent.run_stream_events(
                            message,
                            message_history=hist,
                            usage=usage,
                            usage_limits=ulim,
                            model_settings=settings,
                        ) as events:
                            async for ev in events:
                                started = True
                                if (mapped := self._map(ev, outcome)) is not None:
                                    yield mapped
                        break
                    except (pai_exc.ModelHTTPError, pai_exc.ModelAPIError) as exc:
                        is_http = isinstance(exc, pai_exc.ModelHTTPError)
                        if not is_http and not _never_connected(exc):
                            raise
                        if not is_http:
                            in_flight = False
                        retryable = (
                            not started
                            and attempt + 1 < PROVIDER_ATTEMPTS
                            and (not is_http or exc.status_code in RETRYABLE_STATUS)
                        )
                        if not retryable:
                            raise
                        if is_http:
                            in_flight = not _refused_before_sending(exc)
                        await asyncio.sleep(RETRY_DELAY_SECONDS)
            except BaseException as exc:
                if _refused_before_sending(exc):
                    in_flight = False
                raise
        except contracts.AgentRuntimeError:
            raise
        except Exception as exc:
            if (code := _runtime_code(exc)) is not None:
                raise contracts.AgentRuntimeError(code) from exc
            raise
        finally:
            outcome.usage = contracts.AgentUsage(
                usage.input_tokens,
                usage.output_tokens,
                usage.requests,
                attempted=in_flight,
                cache_read_tokens=usage.cache_read_tokens,
                cache_write_tokens=usage.cache_write_tokens,
            )

    @staticmethod
    def _map(ev: Any, outcome: contracts.RuntimeOutcome) -> dict[str, Any] | None:
        if isinstance(ev, pai_msg.PartStartEvent) and isinstance(ev.part, pai_msg.TextPart):
            return {"type": "assistant.delta", "text": ev.part.content} if ev.part.content else None
        if isinstance(ev, pai_msg.PartDeltaEvent) and isinstance(ev.delta, pai_msg.TextPartDelta):
            return (
                {"type": "assistant.delta", "text": ev.delta.content_delta}
                if ev.delta.content_delta
                else None
            )
        if isinstance(ev, pai_msg.FunctionToolCallEvent):
            return {
                "type": "tool.started",
                "tool": ev.part.tool_name,
                "call_id": ev.part.tool_call_id,
            }
        if isinstance(ev, pai_msg.FunctionToolResultEvent):
            p = ev.part
            bad = isinstance(p.content, dict) and p.content.get("status") not in (None, "ok")
            ok = isinstance(p, pai_msg.ToolReturnPart) and not bad
            return {
                "type": "tool.completed",
                "tool": p.tool_name,
                "call_id": p.tool_call_id,
                "status": "completed" if ok else "failed",
            }
        if getattr(ev, "event_kind", None) == "agent_run_result":
            res = ev.result
            outcome.text = str(res.output or "")
            outcome.truncated = (
                getattr(getattr(res, "response", None), "finish_reason", None) == "length"
            )
            outcome.native_messages = encode_messages(res.new_messages())
        return None


def build_gemini_model(model_name: str, api_key: str) -> Model:
    from google.genai.types import HttpRetryOptions
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    if not api_key:
        raise contracts.AgentRuntimeError("agent.provider_unconfigured")

    class BetaProvider(GoogleProvider):
        """google-genai 3 moved its default to v1; the assistant was verified on v1beta.

        ``GoogleProvider`` takes no API version, and passing it a ready client would
        drop the HTTP client and timeouts it sets up.
        """

        def _build_http_options(self, **kwargs):
            options = super()._build_http_options(**kwargs)
            options.api_version = "v1beta"
            return options

    prov = BetaProvider(
        api_key=api_key,
        base_url=GEMINI_BASE_URL,
        retry_options=HttpRetryOptions(attempts=1),
    )
    return GoogleModel(model_name, provider=prov)


def build_anthropic_model(model_name: str, api_key: str) -> Model:
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider

    if not api_key:
        raise contracts.AgentRuntimeError("agent.provider_unconfigured")
    prov = AnthropicProvider(api_key=api_key, base_url=ANTHROPIC_BASE_URL)
    prov.client.max_retries = 0
    return AnthropicModel(model_name, provider=prov)


def build_model(
    provider: str, model_name: str, api_key: str, reasoning_effort: ReasoningEffort = "low"
) -> tuple[Model, ModelSettings]:
    if provider == "openai":
        from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
        from pydantic_ai.providers.openai import OpenAIProvider

        if not api_key.strip():
            raise contracts.AgentRuntimeError("agent.provider_unconfigured")
        prov = OpenAIProvider(api_key=api_key, base_url=OPENAI_BASE_URL)
        prov.client.max_retries = 0  # Only the bounded, pre-output runtime retry is safe.
        return OpenAIResponsesModel(model_name, provider=prov), OpenAIResponsesModelSettings(
            openai_reasoning_effort=reasoning_effort,
            openai_store=False,
            openai_cache_instructions=True,
        )
    if provider == "gemini":
        return build_gemini_model(model_name, api_key), ModelSettings(**GEMINI_SETTINGS)
    if provider == "anthropic":
        return build_anthropic_model(model_name, api_key), ModelSettings(**ANTHROPIC_SETTINGS)
    raise contracts.AgentRuntimeError("agent.provider_unconfigured")
