"""The assistant's hooks into the core, found through core/platform/plugins.py.

The core never imports the assistant: it loads this module by name and calls
these hooks when it is present, so deleting the assistant leaves the rest of
the application working.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from core.application.agent.host import AgentHost
from core.application.agent.logs import log_failure
from core.application.agent.settings import AgentSettings
from core.application.bitrix_bot.settings import BitrixBotSettings

logger = logging.getLogger("worker.tasks")


def attach(runtime: Any) -> AgentHost:
    """``runtime.agent``: the assistant's settings, services and Bitrix clients."""

    return AgentHost(runtime)


# Startup checks ---------------------------------------------------------------


def validate_environment(source: Mapping[str, str], role: str) -> None:
    """Production settings the assistant and the bitrix-bot service need."""

    settings = AgentSettings.from_env(source)
    key = settings.api_key_env
    if settings.enabled and role == "web" and not (source.get(key) or "").strip():
        raise ValueError(f"AGENT_ENABLED=true requires {key} on the web service.")
    if role == "bitrix-bot":
        _validate_bitrix_bot(source)


def _https_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return parsed.scheme == "https" and bool(parsed.hostname)
    except ValueError:
        return False


def _validate_bitrix_bot(source: Mapping[str, str]) -> None:
    """A running bot answers with the assistant and links back into the web app."""

    bot = BitrixBotSettings.from_env(source)
    if not bot.configured:
        raise ValueError(
            "The bitrix-bot service requires BITRIX_BOT_WEBHOOK_URL, BITRIX_BOT_TOKEN and "
            "BITRIX_BOT_ID."
        )
    if not _https_url(bot.webhook_url):
        raise ValueError("BITRIX_BOT_WEBHOOK_URL must be an HTTPS URL.")
    if not _https_url(bot.public_origin):
        raise ValueError(
            "WEB_PUBLIC_ORIGIN must be the HTTPS address of the web service; the bot's links "
            "point there."
        )
    if not bot.enabled:
        # BITRIX_BOT_ENABLED=false is the off switch: the process waits without polling.
        return
    assistant = AgentSettings.from_env(source)
    if not assistant.enabled:
        raise ValueError("BITRIX_BOT_ENABLED=true requires AGENT_ENABLED=true.")
    if not (source.get(assistant.api_key_env) or "").strip():
        raise ValueError(
            f"BITRIX_BOT_ENABLED=true requires {assistant.api_key_env} on the bitrix-bot service."
        )


# Retention ----------------------------------------------------------------------


def retention(runtime: Any) -> dict[str, int]:
    """The worker's cleanup task, for the assistant's and the bot's stored data.

    It runs even while the assistant or the bot is off: stored chats and
    received text still expire.
    """

    return {**_purge_assistant_data(runtime), **_purge_bitrix_inbox(runtime)}


def _purge_bitrix_inbox(runtime: Any) -> dict[str, int]:
    from core.application.bitrix_bot.inbox import purge

    try:
        with runtime.unit_of_work() as uow:
            counts = purge(uow.session)
            uow.commit()
    except Exception as exc:
        log_failure(logger, "jobs.cleanup_artifacts Bitrix inbox retention failed", exc)
        return {"bitrix_inbox_purge_errors": 1}
    return counts | {"bitrix_inbox_purge_errors": 0}


def _purge_assistant_data(runtime: Any) -> dict[str, int]:
    from core.application.agent.store import purge_agent_data

    try:
        with runtime.unit_of_work() as uow:
            counts = purge_agent_data(uow.session, runtime.agent.settings)
            uow.commit()
    except Exception as exc:
        log_failure(logger, "jobs.cleanup_artifacts assistant retention failed", exc)
        return {"agent_purge_errors": 1}
    return {
        "agent_runs_interrupted": counts["runs_interrupted"],
        "agent_actions_expired": counts["actions_expired"],
        "agent_messages_erased": counts["messages_erased"],
        "agent_runs_erased": counts["runs_erased"],
        "agent_titles_erased": counts["titles_erased"],
        "agent_runs_deleted": counts["runs_deleted"],
        "agent_sessions_deleted": counts["sessions_deleted"],
        "agent_purge_errors": 0,
    }
