"""Product-owned agent contracts.

Business tools, the run coordinator and the browser depend on these types only.
Model-runtime types (Pydantic AI, Google GenAI) stay in ``integrations/agent``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, model_validator

from core.application.authorization import Capability

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from core.application.context import RequestContext

ToolEffect = Literal["read", "prepare"]
"""``read`` never changes business state. ``prepare`` stages an immutable
proposal that a person must confirm."""


def _whole_numbers(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_whole_numbers(item) for item in value]
    if isinstance(value, dict):
        return {key: _whole_numbers(item) for key, item in value.items()}
    return value


class ToolInput(BaseModel):
    """Base for every model-callable tool input: strict, no unknown fields.

    Some providers send whole numbers as floats (``7.0``); those become ints
    before strict validation. Strings are never coerced to numbers.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize_numbers(cls, data: Any) -> Any:
        return _whole_numbers(data)


@dataclass(frozen=True)
class Evidence:
    """A server-created reference to an application record.

    ``params`` holds server-built link parameters (never model text).
    """

    kind: str
    id: int | str
    params: tuple[tuple[str, str], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        item: dict[str, Any] = {"kind": self.kind, "id": self.id}
        if self.params:
            item["params"] = dict(self.params)
        return item


@dataclass(frozen=True)
class PreparedAction:
    """An immutable proposal the person confirms outside the model.

    ``scope_keys`` name the payload values that say what the proposal is about.
    A new proposal replaces pending ones of its type only when those values
    match, so several certificates for different holders stay usable. None
    replaces every pending proposal of the type.
    """

    action_type: str
    summary: dict[str, Any]
    payload: dict[str, Any]
    fingerprint: str
    expires_in_seconds: int = 600
    scope_keys: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ToolResult:
    data: Any
    evidence: Sequence[Evidence] = ()
    status: str = "ok"
    has_more: bool = False
    page: int | None = None
    limitations: Sequence[str] = ()
    action: PreparedAction | None = None


@dataclass(frozen=True)
class ToolCall:
    """Everything a handler may use. There is no SYSTEM fallback."""

    session: Session
    context: RequestContext
    runtime: Any
    agent_session_id: str | None = None


@dataclass(frozen=True)
class RemoteStep:
    """External work (a CRM call) that runs after the unit of work has closed.

    Handlers return this when they need a provider call: the database phase
    resolves identifiers, then ``run`` executes with no transaction open.
    """

    run: Callable[[], ToolResult]


ToolHandler = Callable[[ToolCall, Any], "ToolResult | RemoteStep"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[ToolInput]
    handler: ToolHandler
    capabilities: tuple[Capability, ...] = (Capability.POLICY_READ,)
    effect: ToolEffect = "read"
    version: int = 1
    result_byte_limit: int = 16_384
    label: str = ""

    @property
    def display_label(self) -> str:
        return self.label or self.name.replace("_", " ").capitalize()


@dataclass(frozen=True)
class FeatureSpec:
    """A reviewed bundle of tools and the guidance that explains them."""

    name: str
    tools: tuple[ToolSpec, ...]
    instructions: str = ""
    version: int = 1


@dataclass(frozen=True)
class RuntimeTool:
    """What the model runtime sees: a name, a description and a JSON schema."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class AgentUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    known: bool = True
    # True once the runtime sent a request, even if no response ever completed.
    attempted: bool = False
    # Both are subsets of input_tokens and already count towards the quota.
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def estimated_cost_usd(self, rates: dict[str, float]) -> float:
        """Input includes cache reads and writes. Output includes reasoning."""
        read = min(self.input_tokens, self.cache_read_tokens)
        written = min(self.input_tokens - read, self.cache_write_tokens)
        return (
            (self.input_tokens - read - written) * rates["input"]
            + read * rates["cached_input"]
            + written * rates["cache_write"]
            + self.output_tokens * rates["output"]
        )


@dataclass(frozen=True)
class RuntimeLimits:
    max_requests: int
    max_tool_calls: int
    request_seconds: int
    input_tokens: int
    output_tokens: int


@dataclass
class RuntimeOutcome:
    """Filled by the runtime while it runs; read by the coordinator at the end."""

    text: str = ""
    native_messages: list[dict[str, Any]] = field(default_factory=list)
    usage: AgentUsage = field(default_factory=AgentUsage)
    truncated: bool = False


InvokeTool = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]]


class AgentRuntime(Protocol):
    """A model runtime. ``codec`` names the native-history format it writes."""

    codec: str

    def run(
        self,
        *,
        instructions: str,
        dynamic_instructions: str = "",
        history: Sequence[dict[str, Any]],
        message: str,
        tools: Sequence[RuntimeTool],
        invoke_tool: InvokeTool,
        limits: RuntimeLimits,
        outcome: RuntimeOutcome,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield product events: ``assistant.delta``, ``tool.started``, ``tool.completed``."""
        ...


class AgentRuntimeError(Exception):
    """A safe, coded runtime failure. The code is shown to the user."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
