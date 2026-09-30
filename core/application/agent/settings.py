"""Strict opt-in configuration for the in-app assistant."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields

_BOUNDS: dict[str, tuple[str, int, int]] = {
    # field: (environment variable, minimum, maximum)
    "max_requests": ("AGENT_MAX_REQUESTS", 1, 12),
    "max_tool_calls": ("AGENT_MAX_TOOL_CALLS", 1, 24),
    "deadline_seconds": ("AGENT_DEADLINE_SECONDS", 10, 300),
    "request_seconds": ("AGENT_REQUEST_SECONDS", 5, 120),
    "input_tokens": ("AGENT_INPUT_TOKENS", 1000, 200_000),
    "output_tokens": ("AGENT_OUTPUT_TOKENS", 256, 16_000),
    "daily_tokens": ("AGENT_DAILY_TOKENS", 10_000, 500_000_000),
    "tenant_concurrency": ("AGENT_TENANT_CONCURRENCY", 1, 64),
    "history_turns": ("AGENT_HISTORY_TURNS", 0, 30),
    "content_days": ("AGENT_CONTENT_DAYS", 1, 3650),
    "metadata_days": ("AGENT_METADATA_DAYS", 1, 3650),
    "turns_per_minute": ("AGENT_TURNS_PER_MINUTE", 1, 60),
}

_ENABLED_VALUES = {"true": True, "1": True, "false": False, "0": False, "": False}

# Model provider -> the environment variable holding its API key.
PROVIDER_KEYS = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}


@dataclass(frozen=True)
class AgentSettings:
    """Validated limits. The feature is disabled unless explicitly enabled."""

    enabled: bool = False
    provider: str = "gemini"
    model: str = ""
    max_requests: int = 8
    max_tool_calls: int = 12
    deadline_seconds: int = 120
    request_seconds: int = 30
    input_tokens: int = 24_000
    output_tokens: int = 2_048
    daily_tokens: int = 2_000_000
    tenant_concurrency: int = 4
    history_turns: int = 12
    content_days: int = 30
    metadata_days: int = 180
    turns_per_minute: int = 6

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AgentSettings:
        source = os.environ if env is None else env
        raw = (source.get("AGENT_ENABLED") or "").strip().lower()
        if raw not in _ENABLED_VALUES:
            raise ValueError("AGENT_ENABLED must be true or false")
        provider = (source.get("AGENT_PROVIDER") or "gemini").strip().lower()
        if provider not in PROVIDER_KEYS:
            raise ValueError(f"AGENT_PROVIDER must be one of {', '.join(sorted(PROVIDER_KEYS))}")
        values: dict[str, object] = {
            "enabled": _ENABLED_VALUES[raw],
            "provider": provider,
            "model": (source.get("AGENT_MODEL") or "").strip(),
        }
        defaults = cls()
        for name, (env_name, minimum, maximum) in _BOUNDS.items():
            text = (source.get(env_name) or "").strip()
            value = int(text) if text else getattr(defaults, name)
            if not minimum <= value <= maximum:
                raise ValueError(f"{env_name} must be between {minimum} and {maximum}")
            values[name] = value
        settings = cls(**values)  # type: ignore[arg-type]
        if settings.metadata_days < settings.content_days:
            raise ValueError("AGENT_METADATA_DAYS must be at least AGENT_CONTENT_DAYS")
        if settings.daily_tokens < settings.reservation_tokens:
            # Admission reserves the worst case of one turn; a smaller budget
            # would refuse every message.
            raise ValueError(
                "AGENT_DAILY_TOKENS must be at least one turn's reservation, "
                f"AGENT_MAX_REQUESTS x (AGENT_INPUT_TOKENS + AGENT_OUTPUT_TOKENS) = "
                f"{settings.reservation_tokens}"
            )
        if settings.enabled and not settings.model:
            raise ValueError("AGENT_ENABLED=true requires AGENT_MODEL")
        return settings

    @property
    def api_key_env(self) -> str:
        """The environment variable that must hold this provider's API key."""

        return PROVIDER_KEYS[self.provider]

    @property
    def reservation_tokens(self) -> int:
        """Worst-case tokens one turn may spend; reserved at admission."""

        return self.max_requests * (self.input_tokens + self.output_tokens)

    def manifest(self) -> dict[str, object]:
        """Budget values recorded with each run for reproducibility."""

        return {field.name: getattr(self, field.name) for field in fields(self)}
