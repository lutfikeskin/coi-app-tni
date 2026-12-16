"""Confirmed actions: executed by the application after a person confirms.

The model can only *prepare* a proposal (a ``prepare`` tool returns a
``PreparedAction``). There is no model-callable confirm or execute tool. The
confirm endpoint loads the stored, immutable payload, re-checks access and
preconditions, and calls the matching ``ActionSpec``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.application.agent.contracts import Evidence, ToolCall
from core.application.authorization import Capability
from core.application.errors import ProviderUnavailableError


class RemoteOutcomeUnknown(ProviderUnavailableError):
    """The remote write may have succeeded. Record the uncertainty when settling it."""

    default_error_code = "agent.action_outcome_unknown"


@dataclass(frozen=True)
class ActionResult:
    message: str
    evidence: Sequence[Evidence] = ()
    outcome: dict[str, Any] = field(default_factory=dict)


ActionHandler = Callable[[ToolCall, "ActionRequest"], ActionResult]


@dataclass(frozen=True)
class ActionRequest:
    """The stored proposal. ``payload`` is exactly what the person reviewed."""

    action_id: str
    payload: dict[str, Any]
    fingerprint: str


@dataclass(frozen=True)
class ActionSpec:
    action_type: str
    label: str
    capabilities: tuple[Capability, ...]
    execute: ActionHandler
    # Remote actions call an external system: they run with no database session,
    # and the outcome is recorded in a separate short transaction afterwards.
    remote: bool = False


class ActionRegistry:
    def __init__(self, specs: Sequence[ActionSpec] = ()) -> None:
        self._specs: dict[str, ActionSpec] = {}
        for spec in specs:
            if spec.action_type in self._specs:
                raise ValueError(f"Duplicate agent action: {spec.action_type}")
            if not spec.capabilities:
                raise ValueError(f"Agent action {spec.action_type} must require capabilities")
            self._specs[spec.action_type] = spec

    def get(self, action_type: str) -> ActionSpec | None:
        return self._specs.get(action_type)


def fingerprint(payload: dict[str, Any]) -> str:
    """Stable hash of a canonical payload; binds a confirmation to its effect."""

    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
