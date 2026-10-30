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
from typing import Any

import pydantic_ai
from pydantic_ai import Agent, RunContext, Tool
from pydantic_ai.capabilities import RaiseContentFilterError
from pydantic_ai.exceptions import (
    ContentFilterError,
    ModelAPIError,
    ModelHTTPError,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessagesTypeAdapter,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolReturnPart,
)
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage, UsageLimits
from pydantic_core import ValidationError as CoreValidationError

from core.application.agent.contracts import (
    AgentRuntimeError,
    AgentUsage,
    InvokeTool,
    RuntimeLimits,
    RuntimeOutcome,
    RuntimeTool,
)

CODEC = "pydantic_ai.messages.v1"
# The service owns its output; no first-run promotional banner on stdout.
pydantic_ai.BANNER_ENABLED = False
# The service owns retries (SDK retries are off): one retry for transient errors.
# 529 is Anthropic's "overloaded".
PROVIDER_ATTEMPTS = 2
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504, 529})
RETRY_DELAY_SECONDS = 1.5


def encode_messages(messages: Sequence[Any]) -> list[dict[str, Any]]:
    return ModelMessagesTypeAdapter.dump_python(list(messages), mode="json")


def decode_messages(payload: Sequence[dict[str, Any]]) -> list[Any]:
    try:
        return ModelMessagesTypeAdapter.validate_python(list(payload))
    except (CoreValidationError, TypeError, ValueError) as exc:
        raise AgentRuntimeError("agent.history_incompatible") from exc


def counts_tokens_first(model: Model) -> bool:
    """Whether ``model`` can count a request's input tokens before sending it.

    Gemini and the OpenAI Responses API implement ``count_tokens``; the
    per-request input limit is then enforced before a request is sent (and
    billed), not only after the provider reports its usage.
    """

    return type(model).count_tokens is not Model.count_tokens


# pydantic-ai functions that run before a request is sent (the token count is
# made inside _apply_before_model_request since 2.55). If the library renames
# them, a failure there is treated as in flight and charged: the safe side.
_BEFORE_SENDING = frozenset(
    {
        "_prepare_request",
        "_prepare_resume_request",
        "_apply_before_model_request",
        "check_before_tool_call",
    }
)


def _refused_before_sending(exc: BaseException) -> bool:
    traceback = exc.__traceback__
    while traceback is not None:
        if traceback.tb_frame.f_code.co_name in _BEFORE_SENDING:
            return True
        traceback = traceback.tb_next
    return False


def _errors(module: str, *names: str) -> tuple[type[BaseException], ...]:
    """Exception classes from an SDK, or none when its extra is not installed."""

    try:
        loaded = importlib.import_module(module)
    except ImportError:  # pragma: no cover - every extra is installed here
        return ()
    return tuple(getattr(loaded, name) for name in names)


def _caused_by(exc: BaseException, types: tuple[type[BaseException], ...]) -> bool:
    """Whether one of ``types`` is on ``exc``'s cause chain (explicit or implicit)."""

    cause = exc.__cause__ or exc.__context__
    for _ in range(5):
        if cause is None:
            return False
        if isinstance(cause, types):
            return True
        cause = cause.__cause__ or cause.__context__
    return False


def _never_connected(exc: BaseException) -> bool:
    """Whether a ``ModelAPIError`` failed before a connection was made (nothing was sent)."""

    refused = (
        *_errors("httpx", "ConnectError", "ConnectTimeout"),
        *_errors("httpx2", "ConnectError", "ConnectTimeout"),
    )
    return _caused_by(exc, refused)


def _timed_out(exc: BaseException) -> bool:
    """Whether a ``ModelAPIError`` was a request timeout.

    Pydantic AI maps the OpenAI and Anthropic SDKs' ``APITimeoutError`` to a
    plain ``ModelAPIError``; the original error stays on the cause chain.
    """

    timeouts = (
        TimeoutError,
        *_errors("openai", "APITimeoutError"),
        *_errors("anthropic", "APITimeoutError"),
    )
    return _caused_by(exc, timeouts)


def _tool_status(part: Any) -> str:
    if isinstance(part, ToolReturnPart):
        content = part.content
        if isinstance(content, dict) and content.get("status") not in (None, "ok"):
            return "failed"
        return "completed"
    return "failed"


class PydanticAIRuntime:
    """Runs one user turn with a fresh ``Agent`` over the supplied tools."""

    codec = CODEC

    def __init__(self, model: Model, model_settings: ModelSettings | None = None) -> None:
        self._model = model
        # Provider-specific settings; the budget limits below always take precedence.
        self._model_settings = model_settings or ModelSettings()
        # One extra count call per model request, so an oversized request is
        # refused before it is sent. Models without counting (test fakes) skip it.
        self._count_tokens_first = counts_tokens_first(model)
        # Claude's stop_reason "refusal" can follow streamed text: the turn ends
        # rather than showing the partial text as an answer. Other providers keep
        # pydantic-ai's default (an empty filtered response is an error).
        self._capabilities = [RaiseContentFilterError()] if model.system == "anthropic" else []

    def _tools(self, tools: Sequence[RuntimeTool], invoke_tool: InvokeTool) -> list[Tool]:
        built = []
        for spec in tools:

            async def call(ctx: RunContext[None], _name: str = spec.name, **arguments: Any):
                return await invoke_tool(_name, ctx.tool_call_id or "", arguments)

            built.append(
                Tool.from_schema(
                    call,
                    name=spec.name,
                    description=spec.description,
                    json_schema=spec.parameters,
                    takes_ctx=True,
                    sequential=True,
                )
            )
        return built

    async def run(
        self,
        *,
        instructions: str,
        history: Sequence[dict[str, Any]],
        message: str,
        tools: Sequence[RuntimeTool],
        invoke_tool: InvokeTool,
        limits: RuntimeLimits,
        outcome: RuntimeOutcome,
    ) -> AsyncIterator[dict[str, Any]]:
        agent = Agent(
            self._model,
            instructions=instructions,
            tools=self._tools(tools, invoke_tool),
            output_type=str,
            retries=1,
            capabilities=self._capabilities,
        )
        usage = RunUsage()
        settings = ModelSettings(
            **{
                # A copy per turn: nested provider settings are never shared.
                **copy.deepcopy(self._model_settings),
                "max_tokens": limits.output_tokens,
                "timeout": float(limits.request_seconds),
                "parallel_tool_calls": False,
            }
        )
        usage_limits = UsageLimits(
            request_limit=limits.max_requests,
            tool_calls_limit=limits.max_tool_calls,
            per_request_input_tokens_limit=limits.input_tokens,
            count_tokens_before_request=self._count_tokens_first,
        )
        # Whether a request may be in flight with usage the provider never
        # reported; the store then charges one more request for it.
        in_flight = True
        try:
            try:
                for attempt in range(PROVIDER_ATTEMPTS):
                    started = False
                    in_flight = True
                    try:
                        async with agent.run_stream_events(
                            message,
                            message_history=decode_messages(history),
                            usage=usage,
                            usage_limits=usage_limits,
                            model_settings=settings,
                        ) as events:
                            async for event in events:
                                started = True
                                mapped = self._map(event, outcome)
                                if mapped is not None:
                                    yield mapped
                        break
                    except ModelHTTPError as exc:
                        # Retry once, and only before anything happened: no text and no tool.
                        if (
                            started
                            or attempt + 1 >= PROVIDER_ATTEMPTS
                            or exc.status_code not in RETRYABLE_STATUS
                        ):
                            raise
                        # A failed count sent nothing; keep that known while
                        # waiting, in case the run is stopped before the retry.
                        in_flight = not _refused_before_sending(exc)
                        await asyncio.sleep(RETRY_DELAY_SECONDS)
                    except ModelAPIError as exc:
                        # A connection that was never made sent nothing: not in
                        # flight, and retried once like a transient HTTP error.
                        if not _never_connected(exc):
                            raise
                        in_flight = False
                        if started or attempt + 1 >= PROVIDER_ATTEMPTS:
                            raise
                        await asyncio.sleep(RETRY_DELAY_SECONDS)
            except BaseException as exc:
                # Anything raised before a request is sent (the token count
                # failing or over its limit, the request or tool-call limit)
                # leaves nothing unreported in flight.
                if _refused_before_sending(exc):
                    in_flight = False
                raise
        except AgentRuntimeError:
            raise
        except UsageLimitExceeded as exc:
            raise AgentRuntimeError("agent.budget_exceeded") from exc
        except ContentFilterError as exc:
            raise AgentRuntimeError("agent.provider_refusal") from exc
        except TimeoutError as exc:
            raise AgentRuntimeError("agent.provider_timeout") from exc
        except UnexpectedModelBehavior as exc:
            # For example an empty or thinking-only final response after retries.
            raise AgentRuntimeError("agent.model_no_answer") from exc
        except ModelHTTPError as exc:
            busy = exc.status_code in (429, 529)
            code = "agent.provider_busy" if busy else "agent.provider_unavailable"
            raise AgentRuntimeError(code) from exc
        except ModelAPIError as exc:
            code = "agent.provider_timeout" if _timed_out(exc) else "agent.provider_unavailable"
            raise AgentRuntimeError(code) from exc
        finally:
            outcome.usage = AgentUsage(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                requests=usage.requests,
                attempted=in_flight,
            )

    @staticmethod
    def _map(event: Any, outcome: RuntimeOutcome) -> dict[str, Any] | None:
        if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
            if event.part.content:
                return {"type": "assistant.delta", "text": event.part.content}
            return None
        if isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
            if event.delta.content_delta:
                return {"type": "assistant.delta", "text": event.delta.content_delta}
            return None
        if isinstance(event, FunctionToolCallEvent):
            return {
                "type": "tool.started",
                "tool": event.part.tool_name,
                "call_id": event.part.tool_call_id,
            }
        if isinstance(event, FunctionToolResultEvent):
            return {
                "type": "tool.completed",
                "tool": event.part.tool_name,
                "call_id": event.part.tool_call_id,
                "status": _tool_status(event.part),
            }
        if getattr(event, "event_kind", None) == "agent_run_result":
            result = event.result
            outcome.text = str(result.output or "")
            outcome.native_messages = encode_messages(result.new_messages())
            return None
        return None


def build_gemini_model(model_name: str, api_key: str) -> Model:
    """One Gemini client, with SDK retries off: the service owns retries.

    Build it once per process and share it across turns, so turns reuse the
    client's connection pool instead of opening (and leaking) a new one each.
    """

    from google.genai.types import HttpRetryOptions
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    if not api_key:
        raise AgentRuntimeError("agent.provider_unconfigured")
    provider = GoogleProvider(api_key=api_key, retry_options=HttpRetryOptions(attempts=1))
    return GoogleModel(model_name, provider=provider)


# Chat Completions only allows function calling with reasoning off on the newest
# models, so OpenAI goes through the Responses API. ``openai_store=False`` keeps
# responses off OpenAI's servers (the service replays history itself); low
# reasoning effort keeps reasoning tokens well inside the per-request output budget.
OPENAI_SETTINGS = {"openai_store": False, "openai_reasoning_effort": "low"}
# Explicit, so an OPENAI_BASE_URL in the environment cannot send customer data
# (and the API key) to another host.
OPENAI_BASE_URL = "https://api.openai.com/v1"


def build_openai_model(model_name: str, api_key: str) -> Model:
    """One OpenAI Responses client, with SDK retries off: the service owns retries.

    Like the Gemini model, build it once per process and share it across turns.
    """

    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    if not api_key:
        raise AgentRuntimeError("agent.provider_unconfigured")
    provider = OpenAIProvider(api_key=api_key, base_url=OPENAI_BASE_URL)
    provider.client.max_retries = 0
    return OpenAIResponsesModel(model_name, provider=provider)


# Claude (Haiku 5.5 and later) thinks adaptively; effort sets how much. Thinking
# counts toward max_tokens, and low effort keeps it inside the per-request output
# budget. Earlier turns' thinking blocks are bound to the prompt that produced
# them; the date in the instructions changes at midnight and the oldest turns
# leave the replayed history, so a later turn asks Claude to drop blocks whose
# prefix changed instead of rejecting the request.
# Caching: tools and instructions get their own breakpoints, and the automatic
# breakpoint follows the growing tool loop, so each step of a turn reads the
# previous step's prefix from cache.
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
# Explicit, so an ANTHROPIC_BASE_URL in the environment cannot send customer
# data (and the API key) to another host.
ANTHROPIC_BASE_URL = "https://api.anthropic.com"


def build_anthropic_model(model_name: str, api_key: str) -> Model:
    """One Anthropic client, with SDK retries off: the service owns retries.

    Like the other models, build it once per process and share it across turns.
    """

    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider

    if not api_key:
        raise AgentRuntimeError("agent.provider_unconfigured")
    provider = AnthropicProvider(api_key=api_key, base_url=ANTHROPIC_BASE_URL)
    provider.client.max_retries = 0
    return AnthropicModel(model_name, provider=provider)


def build_model(provider: str, model_name: str, api_key: str) -> tuple[Model, ModelSettings]:
    """The shared model for ``AGENT_PROVIDER`` and the settings every turn sends it."""

    if provider == "gemini":
        return build_gemini_model(model_name, api_key), ModelSettings()
    if provider == "openai":
        return build_openai_model(model_name, api_key), ModelSettings(**OPENAI_SETTINGS)
    if provider == "anthropic":
        return build_anthropic_model(model_name, api_key), ModelSettings(**ANTHROPIC_SETTINGS)
    raise AgentRuntimeError("agent.provider_unconfigured")
