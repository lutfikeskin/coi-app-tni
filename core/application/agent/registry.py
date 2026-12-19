"""Static, validated catalog of agent features and tools."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence

from core.application.agent.contracts import FeatureSpec, RuntimeTool, ToolInput, ToolSpec
from core.application.authorization import Capability
from core.application.context import RequestContext

_NAME = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_EFFECTS = {"read", "prepare"}


class FeatureRegistry:
    """Built once at startup. Registration errors fail the process, not a request."""

    def __init__(self, features: Sequence[FeatureSpec]) -> None:
        self._features = tuple(features)
        self._tools: dict[str, ToolSpec] = {}
        self._feature_of: dict[str, FeatureSpec] = {}
        feature_names: set[str] = set()
        for feature in self._features:
            if not _NAME.match(feature.name) or feature.name in feature_names:
                raise ValueError(f"Invalid or duplicate agent feature: {feature.name!r}")
            feature_names.add(feature.name)
            for tool in feature.tools:
                self._validate(tool)
                self._tools[tool.name] = tool
                self._feature_of[tool.name] = feature

    def _validate(self, tool: ToolSpec) -> None:
        if not _NAME.match(tool.name) or tool.name in self._tools:
            raise ValueError(f"Invalid or duplicate agent tool: {tool.name!r}")
        if not tool.description.strip():
            raise ValueError(f"Agent tool {tool.name} needs a description")
        if not issubclass(tool.input_model, ToolInput):
            raise TypeError(f"Agent tool {tool.name} input must extend ToolInput")
        if tool.input_model.model_config.get("extra") != "forbid":
            raise ValueError(f"Agent tool {tool.name} input must forbid unknown fields")
        if tool.effect not in _EFFECTS:
            raise ValueError(f"Agent tool {tool.name} has an unknown effect")
        if not tool.capabilities or not all(
            isinstance(capability, Capability) for capability in tool.capabilities
        ):
            raise ValueError(f"Agent tool {tool.name} must require capabilities")
        if not callable(tool.handler):
            raise TypeError(f"Agent tool {tool.name} has no handler")

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def feature_of(self, name: str) -> FeatureSpec | None:
        return self._feature_of.get(name)

    def visible_tools(self, context: RequestContext) -> tuple[ToolSpec, ...]:
        """Tools this caller could use. Execution still re-checks every call."""

        return tuple(
            tool
            for tool in self._tools.values()
            if all(context.has_capability(capability) for capability in tool.capabilities)
        )

    def runtime_tools(self, tools: Iterable[ToolSpec]) -> list[RuntimeTool]:
        return [
            RuntimeTool(
                name=tool.name,
                description=tool.description,
                parameters=tool.input_model.model_json_schema(),
            )
            for tool in tools
        ]

    def instructions(self, tools: Iterable[ToolSpec]) -> str:
        names = {tool.name for tool in tools}
        parts = [
            feature.instructions.strip()
            for feature in self._features
            if feature.instructions.strip() and any(tool.name in names for tool in feature.tools)
        ]
        return "\n\n".join(parts)

    def manifest(self) -> dict[str, object]:
        return {
            "features": {feature.name: feature.version for feature in self._features},
            "tools": {name: tool.version for name, tool in sorted(self._tools.items())},
            "instructions_sha256": hashlib.sha256(
                "\n".join(feature.instructions for feature in self._features).encode()
            ).hexdigest(),
        }


def build_default_registry() -> FeatureRegistry:
    from core.application.agent.features import (
        bitrix,
        business,
        coi,
        customer,
        documents,
        policy,
        reports,
        skills,
    )
    from core.platform.plugins import optional_module

    # Optional features: a deleted package leaves its tools out.
    fmcsa = optional_module("core.application.agent.features.fmcsa")
    daily_summary = optional_module("core.application.agent.daily_summary")
    return FeatureRegistry(
        [
            policy.FEATURE,
            customer.FEATURE,
            business.FEATURE,
            coi.FEATURE,
            documents.FEATURE,
            reports.FEATURE,
            skills.FEATURE,
            bitrix.FEATURE,
            *([fmcsa.FEATURE] if fmcsa is not None else []),
            *([daily_summary.FEATURE] if daily_summary is not None else []),
        ]
    )
