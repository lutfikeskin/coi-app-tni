"""Strict opt-in configuration for inbox triage (shadow mode)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

_ENABLED_VALUES = {"true": True, "1": True, "false": False, "0": False, "": False}

_INT_BOUNDS: dict[str, tuple[str, int, int]] = {
    # field: (environment variable, minimum, maximum)
    "poll_minutes": ("INBOX_TRIAGE_POLL_MINUTES", 1, 60),
    "lookback_days": ("INBOX_TRIAGE_LOOKBACK_DAYS", 1, 14),
    "max_per_run": ("INBOX_TRIAGE_MAX_PER_RUN", 1, 200),
    "max_attempts": ("INBOX_TRIAGE_MAX_ATTEMPTS", 1, 10),
    "retention_days": ("INBOX_TRIAGE_RETENTION_DAYS", 7, 3650),
    "request_seconds": ("INBOX_TRIAGE_REQUEST_SECONDS", 5, 120),
}

DEFAULT_JEV_BASE_URL = "https://api.typesafe.ai/v1"
DEFAULT_JEV_MODEL = "jev-latest"
DEFAULT_EXTRACT_MODEL = "gemini-3.1-flash-lite"


@dataclass(frozen=True)
class InboxTriageSettings:
    """Validated settings. The feature is disabled unless explicitly enabled."""

    enabled: bool = False
    mailbox: str = ""
    oauth_redirect_uri: str = ""
    jev_api_key: str = ""
    jev_base_url: str = DEFAULT_JEV_BASE_URL
    jev_model: str = DEFAULT_JEV_MODEL
    extract_model: str = DEFAULT_EXTRACT_MODEL
    # Jev's probability that an email is a COI request: at or above ``accept``
    # it is a COI request, at or above ``review`` it needs a look.
    accept_threshold: float = 0.8
    review_threshold: float = 0.4
    poll_minutes: int = 5
    lookback_days: int = 2
    max_per_run: int = 50
    max_attempts: int = 3
    retention_days: int = 90
    request_seconds: int = 30

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> InboxTriageSettings:
        source = os.environ if env is None else env
        raw = (source.get("INBOX_TRIAGE_ENABLED") or "").strip().lower()
        if raw not in _ENABLED_VALUES:
            raise ValueError("INBOX_TRIAGE_ENABLED must be true or false")
        defaults = cls()
        values: dict[str, object] = {
            "enabled": _ENABLED_VALUES[raw],
            "mailbox": (source.get("INBOX_TRIAGE_MAILBOX") or "").strip().lower(),
            "oauth_redirect_uri": (source.get("INBOX_TRIAGE_OAUTH_REDIRECT_URI") or "").strip(),
            "jev_api_key": (source.get("JEV_API_KEY") or "").strip(),
            "jev_base_url": (source.get("JEV_BASE_URL") or DEFAULT_JEV_BASE_URL)
            .strip()
            .rstrip("/"),
            "jev_model": (source.get("JEV_MODEL") or DEFAULT_JEV_MODEL).strip(),
            "extract_model": (
                source.get("INBOX_TRIAGE_EXTRACT_MODEL") or DEFAULT_EXTRACT_MODEL
            ).strip(),
            "accept_threshold": _probability(
                source, "INBOX_TRIAGE_ACCEPT_THRESHOLD", defaults.accept_threshold
            ),
            "review_threshold": _probability(
                source, "INBOX_TRIAGE_REVIEW_THRESHOLD", defaults.review_threshold
            ),
        }
        for name, (env_name, minimum, maximum) in _INT_BOUNDS.items():
            text = (source.get(env_name) or "").strip()
            value = int(text) if text else getattr(defaults, name)
            if not minimum <= value <= maximum:
                raise ValueError(f"{env_name} must be between {minimum} and {maximum}")
            values[name] = value
        settings = cls(**values)  # type: ignore[arg-type]
        if settings.review_threshold > settings.accept_threshold:
            raise ValueError(
                "INBOX_TRIAGE_REVIEW_THRESHOLD must not be above INBOX_TRIAGE_ACCEPT_THRESHOLD"
            )
        if not settings.jev_base_url.startswith("https://"):
            raise ValueError("JEV_BASE_URL must be an https:// URL")
        if settings.enabled and "@" not in settings.mailbox:
            raise ValueError("INBOX_TRIAGE_ENABLED=true requires INBOX_TRIAGE_MAILBOX")
        return settings

    @property
    def gate_name(self) -> str:
        """Which model decides whether an email is a COI request."""

        return "jev" if self.jev_api_key else "gemini"


def _probability(source: Mapping[str, str], name: str, default: float) -> float:
    text = (source.get(name) or "").strip()
    if not text:
        return default
    value = float(text)
    if not 0.0 < value <= 1.0:
        raise ValueError(f"{name} must be above 0 and at most 1")
    return value
