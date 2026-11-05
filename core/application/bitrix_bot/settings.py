"""Bitrix chat bot configuration, read from the environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

_ENABLED_VALUES = {"true": True, "1": True, "false": False, "0": False, "": False}
# The web service's spelling of a true WEB_REPORT_JOBS_* flag.
_FLAG_VALUES = {"1", "true", "yes", "on"}
DEFAULT_PUBLIC_ORIGIN = "http://127.0.0.1:8080"


def report_jobs_mode(source: Mapping[str, str]) -> str:
    """How report jobs run, by the web service's flags: "celery", "inline" or "" (off).

    Inline is for development only, as on the web service.
    """

    from core.platform.production import application_environment

    if (source.get("WEB_REPORT_JOBS_CELERY") or "").strip().lower() in _FLAG_VALUES:
        return "celery"
    inline = (source.get("WEB_REPORT_JOBS_INLINE") or "").strip().lower() in _FLAG_VALUES
    if inline and application_environment(source) != "production":
        return "inline"
    return ""


def _bounded(source: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = (source.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a whole number") from exc
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


@dataclass(frozen=True)
class BitrixBotSettings:
    """The bot is off unless ``BITRIX_BOT_ENABLED=true``.

    ``webhook_url`` and ``bot_token`` are secrets used only by the bot process.
    The web service needs only ``bot_id`` to offer account linking.
    """

    enabled: bool = False
    webhook_url: str = ""
    bot_token: str = ""
    bot_id: int | None = None
    poll_seconds: int = 5
    idle_hours: int = 8
    public_origin: str = DEFAULT_PUBLIC_ORIGIN
    # "celery", "inline" (development) or "": without one, reports are not offered
    # with a button, so a pressed report never runs inside the bot process.
    report_jobs: str = ""
    # The US Eastern hour (0-23) of the weekday morning summary. -1 turns it off.
    summary_hour: int = 8

    @property
    def configured(self) -> bool:
        return bool(self.webhook_url and self.bot_token and self.bot_id)

    @property
    def linking_available(self) -> bool:
        return self.bot_id is not None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BitrixBotSettings:
        source = os.environ if env is None else env
        raw = (source.get("BITRIX_BOT_ENABLED") or "").strip().lower()
        if raw not in _ENABLED_VALUES:
            raise ValueError("BITRIX_BOT_ENABLED must be true or false")
        bot_id_raw = (source.get("BITRIX_BOT_ID") or "").strip()
        if bot_id_raw and not bot_id_raw.isdigit():
            raise ValueError("BITRIX_BOT_ID must be a number")
        origin = (source.get("WEB_PUBLIC_ORIGIN") or DEFAULT_PUBLIC_ORIGIN).strip().rstrip("/")
        return cls(
            enabled=_ENABLED_VALUES[raw],
            webhook_url=(source.get("BITRIX_BOT_WEBHOOK_URL") or "").strip(),
            bot_token=(source.get("BITRIX_BOT_TOKEN") or "").strip(),
            bot_id=int(bot_id_raw) if bot_id_raw else None,
            poll_seconds=_bounded(source, "BITRIX_BOT_POLL_SECONDS", 5, 2, 30),
            idle_hours=_bounded(source, "BITRIX_BOT_IDLE_HOURS", 8, 1, 72),
            public_origin=origin or DEFAULT_PUBLIC_ORIGIN,
            report_jobs=report_jobs_mode(source),
            summary_hour=_bounded(source, "BITRIX_BOT_SUMMARY_HOUR", 8, -1, 23),
        )

    @classmethod
    def from_env_or_off(cls, env: Mapping[str, str] | None = None) -> BitrixBotSettings:
        """For the web service: a bad bot variable turns linking off instead of failing startup."""

        try:
            return cls.from_env(env)
        except ValueError:
            return cls()
