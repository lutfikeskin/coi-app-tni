"""Optional parts of the application, loaded when present and skipped when deleted.

The in-app assistant (with the Bitrix bot and the daily summary) is optional:
deleting its files leaves the rest of TNI Ops working. The rest of the
application reaches it only through this module, by module name, never by
importing it, and checks ``runtime.agent`` (None without it).
``tests/test_optional_agent.py`` boots the application with every module
named in ``AGENT_OWNED`` hidden.
"""

from __future__ import annotations

import importlib
from types import ModuleType

# The assistant's hooks for the core: attach(runtime), validate_environment, retention.
AGENT_PLUGIN = "core.application.agent.plugin"
# Its tables, registered with the shared metadata when present.
AGENT_MODELS = ("core.agent_models", "core.bitrix_bot_models")
# Its web pages.
AGENT_ROUTERS = ("web.routes.agent", "web.routes.assistant_admin", "web.routes.bitrix_chat")
# Every module the assistant owns: one of these missing means the assistant is
# absent, not that the installation is broken.
AGENT_OWNED = (
    "core.application.agent",
    "core.application.bitrix_bot",
    "integrations.agent",
    "integrations.bigquery",
    "integrations.fmcsa",
    *AGENT_MODELS,
    *AGENT_ROUTERS,
    "worker.bitrix_bot",
)


def _owned(name: str | None) -> bool:
    return bool(name) and any(
        name == owned or name.startswith(owned + ".") for owned in AGENT_OWNED
    )


def optional_module(path: str) -> ModuleType | None:
    """``path`` imported, or None when it or an assistant module it needs is deleted.

    A missing third-party package inside a present module is still an error, so
    a broken installation is never mistaken for an absent assistant.
    """

    try:
        return importlib.import_module(path)
    except ModuleNotFoundError as exc:
        if _owned(exc.name):
            return None
        raise


def agent_plugin() -> ModuleType | None:
    return optional_module(AGENT_PLUGIN)


def register_agent_models() -> None:
    """Add the assistant's tables to the shared metadata, when it is installed."""

    for path in AGENT_MODELS:
        optional_module(path)


def agent_routers() -> list:
    """The assistant's web routers, when it is installed."""

    if agent_plugin() is None:
        return []
    return [module.router for path in AGENT_ROUTERS if (module := optional_module(path))]
