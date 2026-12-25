"""The assistant's part of the application runtime: ``runtime.agent``.

Everything the assistant, the Bitrix bot and their pages need from the runtime
lives here, so the core runtime imports none of it (see core/platform/plugins.py).
"""

from __future__ import annotations

import os
import threading
from dataclasses import replace
from typing import Any

from core.application.agent.settings import AgentSettings
from core.application.authorization import Capability
from core.application.bitrix_bot.settings import BitrixBotSettings
from core.application.context import RequestContext
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from integrations.bitrix import BitrixClient


class AgentHost:
    def __init__(self, runtime: Any) -> None:
        self._runtime = runtime
        self.settings = AgentSettings.from_env()
        # The web service only needs BITRIX_BOT_ID from these, to offer account linking.
        self.bot_settings = BitrixBotSettings.from_env_or_off()
        # Tests and the evaluation script replace the model runtime here.
        self.runtime_factory = None
        self._registry = None
        self._actions = None
        self._model = None
        self._fmcsa: tuple[str, Any] | None = None
        self._crm_client: tuple[str, BitrixClient] | None = None
        self._crm_client_lock = threading.Lock()

    def current_settings(self) -> AgentSettings:
        """Re-read the flag so ``AGENT_ENABLED=false`` stops work without a deploy."""

        try:
            current = AgentSettings.from_env()
        except ValueError:
            return AgentSettings()
        if not current.enabled:
            return current
        return self.settings

    def api_key(self, settings: AgentSettings) -> str:
        """The API key for the assistant's configured provider.

        Each provider's key is the runtime setting named after its variable
        (``ANTHROPIC_API_KEY`` -> ``anthropic_api_key``).
        """

        return getattr(self._runtime.settings, settings.api_key_env.lower())

    def registry(self):
        if self._registry is None:
            from core.application.agent.registry import build_default_registry

            self._registry = build_default_registry()
        return self._registry

    def actions(self):
        if self._actions is None:
            from core.application.agent.features import build_default_actions

            self._actions = build_default_actions()
        return self._actions

    def crm_client(self) -> BitrixClient:
        """Bitrix client for interactive assistant calls: short timeout, one retry.

        Chat must answer within the reply deadline, so it does not reuse the sync
        client's long retry schedule.
        """

        url = resolve_bitrix_webhook_url(self._runtime.settings)
        if not url:
            from core.application.errors import ResourceNotFoundError

            raise ResourceNotFoundError("Bitrix is not connected.", error_code="crm.not_configured")
        normalized = url.strip().rstrip("/")
        with self._crm_client_lock:
            if self._crm_client is None or self._crm_client[0] != normalized:
                self._crm_client = (normalized, BitrixClient(url, timeout=10, retry_delays=(1.0,)))
            return self._crm_client[1]

    def fmcsa_client(self):
        """Shared FMCSA open-data client (reused for its in-process query cache).

        ``FMCSA_SOCRATA_APP_TOKEN`` is optional; when absent, requests run
        unauthenticated against Socrata open data.
        """

        from integrations.fmcsa import FmcsaClient

        token = (os.environ.get("FMCSA_SOCRATA_APP_TOKEN") or "").strip()
        if self._fmcsa is None or self._fmcsa[0] != token:
            self._fmcsa = (token, FmcsaClient(app_token=token))
        return self._fmcsa[1]

    def model_runtime(self, settings: AgentSettings):
        """A runtime over one shared model client, rebuilt only if provider, model or key change."""

        from integrations.agent.pydantic_runtime import PydanticAIRuntime, build_model

        key = (settings.provider, settings.model, self.api_key(settings))
        if self._model is None or self._model[0] != key:
            self._model = (key, *build_model(*key))
        _, model, model_settings = self._model
        return PydanticAIRuntime(model, model_settings)

    def service(
        self,
        context: RequestContext,
        *,
        web_session_id: int | None,
        access_check=None,
        omit_capabilities: frozenset[Capability] = frozenset(),
    ):
        from core.application.agent.executor import ToolExecutor
        from core.application.agent.service import AgentService
        from core.application.agent.skills import skill_catalog_text
        from integrations.agent.pydantic_runtime import CODEC

        runtime = self._runtime
        factory = self.runtime_factory or self.model_runtime
        registry = self.registry()
        grants = None
        if registry.get("daily_summary") is not None:
            # The daily summary's profile is the person's daily_summary.read, in the
            # request's context and in every re-check (check_active).
            from core.application.agent.daily_summary.profiles import (
                person_capabilities,
                person_context,
            )

            grants = person_capabilities
            with runtime.unit_of_work() as uow:
                context = person_context(uow.session, context)
        if omit_capabilities:
            context = replace(context, capabilities=context.capabilities - omit_capabilities)
            base_grants = grants

            def narrowed_grants(session, ctx, granted):
                current = base_grants(session, ctx, granted) if base_grants is not None else granted
                return current - omit_capabilities

            grants = narrowed_grants
        return AgentService(
            unit_of_work=runtime.unit_of_work,
            settings=self.settings,
            registry=registry,
            executor=ToolExecutor(registry, runtime.unit_of_work, runtime=runtime),
            runtime_factory=factory,
            codec=CODEC,
            context=context,
            web_session_id=web_session_id,
            actions=self.actions(),
            app_runtime=runtime,
            settings_source=self.current_settings,
            skills=skill_catalog_text,
            access_check=access_check,
            grants=grants,
        )
