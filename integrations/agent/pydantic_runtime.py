"""Pydantic AI runtime adapter.

Only product events and JSON-serialized native messages leave this module. The
adapter registers exactly the tools it is given; it never enables code
execution, web access, MCP servers or other framework built-ins.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pydantic_ai
from pydantic_ai import Agent, RunContext, Tool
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
PROVIDER_ATTEMPTS = 2
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_DELAY_SECONDS = 1.5


def encode_messages(messages: Sequence[Any]) -> list[dict[str, Any]]:
    return ModelMessagesTypeAdapter.dump_python(list(messages), mode="json")


def decode_messages(payload: Sequence[dict[str, Any]]) -> list[Any]:
    try:
        return ModelMessagesTypeAdapter.validate_python(list(payload))
    except (CoreValidationError, TypeError, ValueError) as exc:
        raise AgentRuntimeError("agent.history_incompatible") from exc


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
        )
        usage = RunUsage()
        settings = ModelSettings(
            **{
                **self._model_settings,
                "max_tokens": limits.output_tokens,
                "timeout": float(limits.request_seconds),
                "parallel_tool_calls": False,
            }
        )
        usage_limits = UsageLimits(
            request_limit=limits.max_requests,
            tool_calls_limit=limits.max_tool_calls,
            per_request_input_tokens_limit=limits.input_tokens,
        )
        try:
            # Entering the agent closes the provider's HTTP client when the turn ends.
            async with agent:
                for attempt in range(PROVIDER_ATTEMPTS):
                    started = False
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
                        await asyncio.sleep(RETRY_DELAY_SECONDS)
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
            code = "agent.provider_busy" if exc.status_code == 429 else "agent.provider_unavailable"
            raise AgentRuntimeError(code) from exc
        except ModelAPIError as exc:
            raise AgentRuntimeError("agent.provider_unavailable") from exc
        finally:
            outcome.usage = AgentUsage(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                requests=usage.requests,
                attempted=True,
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


def build_gemini_runtime(model_name: str, api_key: str) -> PydanticAIRuntime:
    """Gemini through Pydantic AI, with SDK retries off: the service owns retries."""

    from google.genai.types import HttpRetryOptions
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    if not api_key:
        raise AgentRuntimeError("agent.provider_unconfigured")
    provider = GoogleProvider(api_key=api_key, retry_options=HttpRetryOptions(attempts=1))
    return PydanticAIRuntime(GoogleModel(model_name, provider=provider))


def build_openai_runtime(model_name: str, api_key: str) -> PydanticAIRuntime:
    """OpenAI through the Responses API, with SDK retries off: the service owns retries.

    Chat Completions only allows function calling with reasoning off on the newest
    models, so the Responses API is used. ``openai_store=False`` keeps responses off
    OpenAI's servers; the service already replays history itself. Low reasoning
    effort keeps reasoning tokens well inside the per-request output budget.
    """

    from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
    from pydantic_ai.providers.openai import OpenAIProvider

    if not api_key:
        raise AgentRuntimeError("agent.provider_unconfigured")
    provider = OpenAIProvider(api_key=api_key)
    # The provider owns (and closes) the client; only its retries are turned off.
    provider.client.max_retries = 0
    settings = OpenAIResponsesModelSettings(openai_store=False, openai_reasoning_effort="low")
    return PydanticAIRuntime(OpenAIResponsesModel(model_name, provider=provider), settings)


def build_runtime(provider: str, model_name: str, api_key: str) -> PydanticAIRuntime:
    """The runtime for ``AGENT_PROVIDER``."""

    builders = {"gemini": build_gemini_runtime, "openai": build_openai_runtime}
    if provider not in builders:
        raise AgentRuntimeError("agent.provider_unconfigured")
    return builders[provider](model_name, api_key)
