"""Strict opt-in configuration for the in-app assistant."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Literal, get_args

_BOUNDS: dict[str, tuple[str, int, int]] = {
    # field: (environment variable, minimum, maximum)
    "max_requests": ("AGENT_MAX_REQUESTS", 1, 12),
    "max_tool_calls": ("AGENT_MAX_TOOL_CALLS", 1, 24),
    "deadline_seconds": ("AGENT_DEADLINE_SECONDS", 10, 300),
    "request_seconds": ("AGENT_REQUEST_SECONDS", 5, 120),
    "input_tokens": ("AGENT_INPUT_TOKENS", 1000, 200_000),
    "output_tokens": ("AGENT_OUTPUT_TOKENS", 256, 65_536),
    "daily_tokens": ("AGENT_DAILY_TOKENS", 10_000, 500_000_000),
    "tenant_concurrency": ("AGENT_TENANT_CONCURRENCY", 1, 64),
    "history_turns": ("AGENT_HISTORY_TURNS", 0, 30),
    "content_days": ("AGENT_CONTENT_DAYS", 1, 3650),
    "metadata_days": ("AGENT_METADATA_DAYS", 1, 3650),
    "turns_per_minute": ("AGENT_TURNS_PER_MINUTE", 1, 60),
}

_ENABLED_VALUES = {"true": True, "1": True, "false": False, "0": False, "": False}

# Model provider -> the environment variable holding its API key.
PROVIDER_KEYS = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}
ReasoningEffort = Literal["none", "low", "medium", "high", "xhigh", "max"]
# Claude counts the same request as about twice the tokens the defaults were
# sized for (the evaluation set measured 14.4k against 7.2k input tokens per
# request), so its per-request and daily defaults are scaled by this factor.
# Set variables win. Replayed history is measured in bytes and keeps its size
# (see ``history_bytes``).
TOKEN_SCALE = {"anthropic": 2}
_SCALED_DEFAULTS = frozenset({"input_tokens", "daily_tokens"})


@dataclass(frozen=True)
class AgentSettings:
    """Validated limits. The feature is disabled unless explicitly enabled."""

    enabled: bool = False
    provider: str = "openai"
    model: str = "gpt-6-luna"
    reasoning_effort: ReasoningEffort = "low"
    max_requests: int = 8
    max_tool_calls: int = 12
    deadline_seconds: int = 120
    request_seconds: int = 30
    input_tokens: int = 24_000
    output_tokens: int = 4_096
    daily_tokens: int = 2_000_000
    tenant_concurrency: int = 4
    history_turns: int = 12
    content_days: int = 30
    metadata_days: int = 180
    turns_per_minute: int = 6
    # AGENT_USER_DAILY_TOKENS; 0 means the default (see ``user_daily_limit``).
    user_daily_tokens: int = 0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AgentSettings:
        source = os.environ if env is None else env
        raw = (source.get("AGENT_ENABLED") or "").strip().lower()
        if raw not in _ENABLED_VALUES:
            raise ValueError("AGENT_ENABLED must be true or false")
        defaults = cls()
        provider = (source.get("AGENT_PROVIDER") or "").strip().lower() or defaults.provider
        if provider not in PROVIDER_KEYS:
            raise ValueError(f"AGENT_PROVIDER must be one of {', '.join(sorted(PROVIDER_KEYS))}")
        model = (source.get("AGENT_MODEL") or "").strip()
        if not model and provider == defaults.provider:
            model = defaults.model
        for prefix, owner in (("gpt-", "openai"), ("gemini-", "gemini"), ("claude-", "anthropic")):
            if model.lower().startswith(prefix) and provider != owner:
                raise ValueError(
                    f"AGENT_MODEL starting with {prefix} requires AGENT_PROVIDER={owner}"
                )
        effort = (source.get("AGENT_REASONING_EFFORT") or "").strip().lower()
        effort = effort or defaults.reasoning_effort
        if effort not in get_args(ReasoningEffort):
            raise ValueError(
                f"AGENT_REASONING_EFFORT must be one of {', '.join(get_args(ReasoningEffort))}"
            )
        values: dict[str, object] = {
            "enabled": _ENABLED_VALUES[raw],
            "provider": provider,
            "model": model,
            "reasoning_effort": effort,
        }
        scale = TOKEN_SCALE.get(provider, 1)
        for name, (env_name, minimum, maximum) in _BOUNDS.items():
            text = (source.get(env_name) or "").strip()
            default = getattr(defaults, name) * (scale if name in _SCALED_DEFAULTS else 1)
            value = int(text) if text else default
            if not minimum <= value <= maximum:
                raise ValueError(f"{env_name} must be between {minimum} and {maximum}")
            values[name] = value
        user_daily = (source.get("AGENT_USER_DAILY_TOKENS") or "").strip()
        values["user_daily_tokens"] = int(user_daily) if user_daily else 0
        settings = cls(**values)  # type: ignore[arg-type]
        if settings.metadata_days < settings.content_days:
            raise ValueError("AGENT_METADATA_DAYS must be at least AGENT_CONTENT_DAYS")
        # The terms are spelled out: with anthropic an unset AGENT_INPUT_TOKENS
        # is doubled, which raises the reservation that set budgets must cover.
        reservation = (
            "one turn's reservation, AGENT_MAX_REQUESTS x (AGENT_INPUT_TOKENS + "
            f"AGENT_OUTPUT_TOKENS) = {settings.max_requests} x ({settings.input_tokens} + "
            f"{settings.output_tokens}) = {settings.reservation_tokens}"
        )
        if settings.daily_tokens < settings.reservation_tokens:
            # Admission reserves the worst case of one turn; a smaller budget
            # would refuse every message.
            raise ValueError(f"AGENT_DAILY_TOKENS must be at least {reservation}")
        if user_daily and not (
            settings.reservation_tokens <= settings.user_daily_tokens <= settings.daily_tokens
        ):
            # Below one reservation a user could never send a message; above the
            # deployment budget the per-user limit would never apply.
            raise ValueError(
                f"AGENT_USER_DAILY_TOKENS must be between {reservation}, and "
                f"AGENT_DAILY_TOKENS ({settings.daily_tokens})"
            )
        if settings.enabled and not settings.model:
            raise ValueError("AGENT_ENABLED=true requires AGENT_MODEL")
        return settings

    @property
    def api_key_env(self) -> str:
        """The environment variable that must hold this provider's API key."""

        return PROVIDER_KEYS[self.provider]

    @property
    def history_bytes(self) -> int:
        """Bytes of prior turns replayed: two per token of the per-request limit.

        Counted at the token density the limit was set for, so a provider whose
        limit is scaled up for a denser tokenizer replays no more history.
        """

        return self.input_tokens * 2 // TOKEN_SCALE.get(self.provider, 1)

    @property
    def reservation_tokens(self) -> int:
        """Worst-case tokens one turn may spend; reserved at admission."""

        return self.max_requests * (self.input_tokens + self.output_tokens)

    @property
    def user_daily_limit(self) -> int:
        """Tokens one user may have charged or reserved per US Eastern day.

        ``AGENT_USER_DAILY_TOKENS`` when set. The default is half the deployment
        budget, and never less than one turn's reservation: no single account
        can use up the day for everyone. A finished reply is charged its actual
        usage, not its reservation, so half the budget still covers many replies.
        """

        if self.user_daily_tokens:
            return self.user_daily_tokens
        return min(self.daily_tokens, max(self.reservation_tokens, self.daily_tokens // 2))

    def manifest(self) -> dict[str, object]:
        """Budget values recorded with each run for reproducibility."""

        values = {field.name: getattr(self, field.name) for field in fields(self)}
        values["user_daily_tokens"] = self.user_daily_limit
        return values
