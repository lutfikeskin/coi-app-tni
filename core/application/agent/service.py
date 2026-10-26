"""Request-owned run coordination with short database transactions only.

The coordinator admits a turn, streams product events from the model runtime,
sends every tool call through ``ToolExecutor``, heartbeats the run lease while
the model or a tool is working, and commits the final answer, native history
and usage in one transaction before announcing completion.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from core.application.agent import markdown
from core.application.agent.access import require_agent_access
from core.application.agent.actions import ActionRegistry, ActionRequest
from core.application.agent.contracts import (
    AgentRuntime,
    AgentRuntimeError,
    AgentUsage,
    RuntimeLimits,
    RuntimeOutcome,
    ToolCall,
)
from core.application.agent.executor import ToolExecutor
from core.application.agent.logs import log_failure
from core.application.agent.prompt import build_instructions, instructions_hash
from core.application.agent.registry import FeatureRegistry
from core.application.agent.settings import AgentSettings
from core.application.agent.store import Admission, AgentStore, TurnCommand
from core.application.audit_telemetry_support import record_audit
from core.application.authorization import Capability, capabilities_for_role, require_capability
from core.application.context import RequestContext
from core.application.errors import ApplicationError, ConflictError, ForbiddenError
from core.database import AppUser, WebSession

logger = logging.getLogger(__name__)

WATCHDOG_SECONDS = 2.0
MAX_INVALID_TOOL_CALLS = 3
RuntimeFactory = Callable[[AgentSettings], AgentRuntime]
# Capabilities an optional feature gives or takes per person, on top of the role's
# (the daily summary's profile): (session, context, the role's) -> the person's.
Grants = Callable[[Session, RequestContext, frozenset[Capability]], frozenset[Capability]]


class _OutcomeUnknownError(Exception):
    """A remote action succeeded but its outcome could not be recorded."""


def _replaced_note(count: int, scope_keys: tuple[str, ...] | None) -> dict[str, Any]:
    """What the model is told when a new card cancels earlier pending ones."""

    about = (
        f"for the same {', '.join(scope_keys)}" if scope_keys else "of the same type in this chat"
    )
    return {
        "count": count,
        "note": f"This card replaced {count} earlier pending card(s) {about}. Their buttons "
        "no longer work; tell the person to use this card.",
    }


class AgentService:
    """One instance per HTTP request; never shared across callers."""

    def __init__(
        self,
        *,
        unit_of_work: Callable[[], Any],
        settings: AgentSettings,
        registry: FeatureRegistry,
        executor: ToolExecutor,
        runtime_factory: RuntimeFactory,
        codec: str,
        context: RequestContext,
        web_session_id: int | None,
        actions: ActionRegistry | None = None,
        app_runtime: Any = None,
        settings_source: Callable[[], AgentSettings] | None = None,
        skills: Callable[[Session, RequestContext], str] | None = None,
        access_check: Callable[[Session], None] | None = None,
        grants: Grants | None = None,
    ) -> None:
        self.context = require_agent_access(context)
        self.grants = grants
        self.unit_of_work = unit_of_work
        self.settings = settings
        self.registry = registry
        self.executor = executor
        self.runtime_factory = runtime_factory
        self.codec = codec
        self.web_session_id = web_session_id
        self.actions = actions or ActionRegistry()
        self.app_runtime = app_runtime
        self.settings_source = settings_source
        self.skills = skills
        self.access_check = access_check

    # Access ---------------------------------------------------------------

    def check_active(self, session: Session) -> frozenset[Capability]:
        """Re-check the flag, the account and the browser session from the database.

        Returns the capabilities the account's role grants now, with what
        ``grants`` gives or takes per person, so each tool and each confirmed
        action can require its own capabilities against them rather than
        against the request's snapshot. A caller outside the
        browser (the Bitrix chat bot) passes ``access_check`` to re-check its
        own channel the same way; it raises ``ForbiddenError`` when revoked.
        """

        current = self.settings_source() if self.settings_source else self.settings
        if not current.enabled:
            raise ForbiddenError("The assistant is turned off.", error_code="agent.disabled")
        user = session.get(AppUser, self.context.user_id)
        granted = capabilities_for_role(user.role) if user is not None else frozenset()
        if user is None or user.status != "approved" or Capability.AGENT_USE not in granted:
            raise ForbiddenError("Assistant access was revoked.", error_code="agent.access_revoked")
        if self.grants is not None:
            granted = self.grants(session, self.context, granted)
        if self.web_session_id is not None:
            now = datetime.utcnow()
            web = (
                session.query(WebSession.id)
                .filter(
                    WebSession.id == self.web_session_id,
                    WebSession.app_user_id == self.context.user_id,
                    WebSession.revoked_at.is_(None),
                    WebSession.absolute_expires_at > now,
                    WebSession.idle_expires_at > now,
                )
                .first()
            )
            if web is None:
                raise ForbiddenError("Your session ended.", error_code="agent.access_revoked")
        if self.access_check is not None:
            self.access_check(session)
        return granted

    def require_current(self, session: Session, capabilities) -> None:
        """``check_active``, then require ``capabilities`` from the current role."""

        granted = self.check_active(session)
        if any(capability not in granted for capability in capabilities):
            raise ForbiddenError(
                "You no longer have permission for this.", error_code="auth.missing_capability"
            )

    def _transaction(self, operation, *, commit: bool, require_active: bool = True):
        with self.unit_of_work() as uow:
            if require_active:
                self.check_active(uow.session)
            store = AgentStore(uow.session, self.context, self.settings)
            result = operation(store)
            if commit:
                uow.commit()
            return result

    async def work(self, operation, *, commit: bool = False, require_active: bool = True):
        return await asyncio.to_thread(
            self._transaction, operation, commit=commit, require_active=require_active
        )

    # Conversations -----------------------------------------------------------

    async def list_sessions(self) -> list[dict[str, Any]]:
        return await self.work(lambda store: store.list())

    async def create_session(self) -> dict[str, Any]:
        return await self.work(
            lambda store: store.create(model=self.settings.model, codec=self.codec), commit=True
        )

    async def load_session(self, session_id: str) -> dict[str, Any]:
        def load(store: AgentStore) -> dict[str, Any]:
            store.recover()
            view = store.load(session_id)
            for message in view["messages"]:
                if message["role"] == "assistant":
                    message["html"] = markdown.render(message["text"])
            return view

        return await self.work(load, commit=True)

    async def rename_session(self, session_id: str, title: str) -> dict[str, Any]:
        return await self.work(lambda store: store.rename(session_id, title), commit=True)

    async def delete_session(self, session_id: str) -> None:
        await self.work(lambda store: store.delete(session_id), commit=True)

    async def run_status(self, session_id: str, run_id: str) -> dict[str, Any]:
        def status(store: AgentStore) -> dict[str, Any]:
            store.recover()
            return store.run_status(session_id, run_id)

        return await self.work(status, commit=True)

    async def set_feedback(
        self, session_id: str, run_id: str, rating: str, comment: str | None
    ) -> dict[str, Any]:
        return await self.work(
            lambda store: store.set_feedback(session_id, run_id, rating, comment), commit=True
        )

    async def page_hints(self, resource_type: str, resource_id: int) -> list[dict[str, Any]]:
        from core.application.agent import evidence as evidence_kinds
        from core.application.agent.hints import page_hints

        def hints(store: AgentStore) -> list[dict[str, Any]]:
            item = {"kind": resource_type, "id": resource_id}
            if not evidence_kinds.authorized(store.db, self.context, item):
                return []
            return page_hints(store.db, resource_type, resource_id)

        return await self.work(hints)

    async def cancel_run(self, session_id: str, run_id: str) -> dict[str, Any]:
        return await self.work(
            lambda store: store.cancel(session_id, run_id), commit=True, require_active=False
        )

    # Turns -----------------------------------------------------------------

    def manifest(self) -> dict[str, Any]:
        tools = self.registry.visible_tools(self.context)
        return {
            "protocol": 1,
            "codec": self.codec,
            "model": self.settings.model,
            "instructions_sha256": instructions_hash(self.registry.instructions(tools)),
            "registry": self.registry.manifest(),
            "limits": {
                key: value
                for key, value in self.settings.manifest().items()
                if key not in {"enabled", "model"}
            },
        }

    async def admit(self, session_id: str, command: TurnCommand) -> Admission:
        manifest = self.manifest()
        return await self.work(
            lambda store: store.admit(session_id, command, codec=self.codec, manifest=manifest),
            commit=True,
        )

    async def stream(self, admission: Admission, command: TurnCommand) -> AsyncIterator[dict]:
        async for event in _TurnRunner(self, admission, command).run():
            yield event

    # Confirmed actions -----------------------------------------------------

    async def confirm_action(
        self, session_id: str, action_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        def admit(store: AgentStore):
            action = store.peek_action(action_id)
            spec = self.actions.get(action.action_type)
            if action.session_id != session_id or spec is None:
                raise ConflictError(
                    "That confirmation is unavailable.", error_code="agent.action_unsupported"
                )
            for capability in spec.capabilities:
                require_capability(self.context, capability)
            self.require_current(store.db, spec.capabilities)
            row = store.owned(session_id)
            admission = store.admit(
                session_id,
                TurnCommand(
                    message=f"Confirmed: {spec.label}",
                    expected_version=row.version,
                    idempotency_key=idempotency_key,
                    kind="action",
                    action_id=action_id,
                ),
                codec=self.codec,
                manifest={"protocol": 1, "action_type": action.action_type},
            )
            if admission.duplicate:
                return admission, None, None, spec
            claimed = store.claim_action(action_id)
            return admission, dict(claimed.payload), claimed.fingerprint, spec

        admission, payload, fingerprint, spec = await self.work(admit, commit=True)
        if admission.duplicate:
            return {"run_id": admission.run_id, "status": admission.status, "duplicate": True}

        def execute(session: Session):
            self.require_current(session, spec.capabilities)
            call = ToolCall(
                session=session,
                context=self.context,
                runtime=self.app_runtime,
                agent_session_id=session_id,
            )
            result = spec.execute(call, ActionRequest(action_id, payload, fingerprint))
            store = AgentStore(session, self.context, self.settings)
            store.settle_action(action_id, ok=True, outcome=result.outcome, error_code=None)
            return result

        def execute_remote():
            # Access is re-checked first; the external call runs outside any transaction.
            with self.unit_of_work() as uow:
                self.require_current(uow.session, spec.capabilities)
            call = ToolCall(
                session=None,
                context=self.context,
                runtime=self.app_runtime,
                agent_session_id=session_id,
            )
            result = spec.execute(call, ActionRequest(action_id, payload, fingerprint))

            def settle(session: Session):
                AgentStore(session, self.context, self.settings).settle_action(
                    action_id, ok=True, outcome=result.outcome, error_code=None
                )
                self._audit_remote(session, spec.action_type, action_id, "success")

            try:
                self._in_uow(settle)
            except Exception as exc:
                # The external effect happened; never invite a retry that repeats it.
                raise _OutcomeUnknownError from exc
            return result

        status, code, text, evidence = "completed", None, "", []
        try:
            work = (
                asyncio.to_thread(execute_remote)
                if spec.remote
                else asyncio.to_thread(self._in_uow, execute)
            )
            result = await self._with_heartbeat(work, admission)
            text = result.message
            evidence = [item.as_dict() for item in result.evidence]
        except _OutcomeUnknownError as exc:
            # Left executing: the stranded-action sweep records an unknown outcome.
            log_failure(logger, "agent remote action outcome not recorded", exc)
            with suppress(Exception):
                await asyncio.to_thread(
                    self._in_uow,
                    lambda session: self._audit_remote(
                        session, spec.action_type, action_id, "unknown"
                    ),
                )
            status, code = "failed", "agent.action_outcome_unknown"
            text = (
                "The request reached the other system, but saving the result failed. "
                "Check it there before trying again."
            )
        except ApplicationError as exc:
            status, code = "failed", exc.error_code
            text = exc.detail
            await self._settle_failed(action_id, code)
        except Exception as exc:
            log_failure(logger, "agent action failed", exc)
            status, code = "failed", "agent.action_failed"
            text = "The action could not be completed."
            await self._settle_failed(action_id, code)

        try:
            final = await self.work(
                lambda store: store.finalize(
                    admission.run_id,
                    admission.fence,
                    status=status,
                    error_code=code,
                    usage=AgentUsage(known=True),
                    text=text,
                    evidence=evidence,
                ),
                commit=True,
                require_active=False,
            )
        except Exception as exc:
            # The action outcome above is already committed; only the chat record is uncertain.
            log_failure(logger, "agent action finalization failed", exc)
            final = {
                "run_id": admission.run_id,
                "status": status,
                "sources": [],
                "error_code": "agent.persistence_uncertain",
            }
        return final | {
            "action_status": "executed" if status == "completed" else "failed",
            "text": text,
            "html": markdown.render(text),
        }

    async def _with_heartbeat(self, awaitable, admission: Admission):
        """Keep the action run's lease alive while a slow action (a PDF) runs."""

        task = asyncio.ensure_future(awaitable)
        while True:
            done, _ = await asyncio.wait({task}, timeout=WATCHDOG_SECONDS)
            if done:
                return task.result()
            with suppress(Exception):
                await self.work(
                    lambda store: store.heartbeat(admission.run_id, admission.fence),
                    commit=True,
                    require_active=False,
                )

    def _in_uow(self, operation):
        with self.unit_of_work() as uow:
            result = operation(uow.session)
            uow.commit()
            return result

    def _audit_remote(self, session: Session, action_type: str, action_id: str, outcome: str):
        """Audit a confirmed change in another system, e.g. ``agent.crm.timeline_comment``.

        ``unknown`` means the other system was called but the result could not
        be saved here. No content (comment text, ids in the other system) is
        recorded; the action row holds that for reconciliation.
        """

        record_audit(
            session,
            f"agent.{action_type}",
            category="agent",
            outcome=outcome,
            actor=self.context.actor,
            correlation_id=self.context.correlation_id,
            object_type="agent_action",
            object_id=action_id,
            metadata={"source": "assistant"},
            commit=False,
        )

    async def _settle_failed(self, action_id: str, code: str) -> None:
        with suppress(Exception):
            await self.work(
                lambda store: store.settle_action(
                    action_id, ok=False, outcome=None, error_code=code
                ),
                commit=True,
                require_active=False,
            )


class _TurnRunner:
    def __init__(self, service: AgentService, admission: Admission, command: TurnCommand):
        self.service = service
        self.admission = admission
        self.command = command
        self.run_id = admission.run_id
        self.fence = admission.fence
        self.outcome = RuntimeOutcome()
        self.side_events: list[dict[str, Any]] = []
        self.evidence: list[dict[str, Any]] = []
        self.allowed: frozenset[str] = frozenset()
        self.pending: asyncio.Task | None = None
        self.generator: AsyncIterator[dict[str, Any]] | None = None
        self.status, self.code = "completed", None
        self.invalid_calls = 0

    async def heartbeat(self) -> None:
        await self.service.work(lambda store: store.heartbeat(self.run_id, self.fence), commit=True)

    async def _watch(self, awaitable) -> Any:
        """Await work while renewing the lease and observing cancellation."""

        task = asyncio.ensure_future(awaitable)
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=WATCHDOG_SECONDS)
                if done:
                    return task.result()
                await self.heartbeat()
        except BaseException:
            task.cancel()
            with suppress(BaseException):
                await task
            raise

    async def invoke_tool(self, name: str, call_id: str, arguments: dict[str, Any]) -> dict:
        await self.heartbeat()
        spec = self.service.registry.get(name)
        sequence = await self.service.work(
            lambda store: store.tool_started(
                self.run_id,
                self.fence,
                call_id,
                name if spec is not None else "unknown",
                spec.version if spec is not None else None,
            ),
            commit=True,
        )
        started = time.monotonic()
        outcome = await self._watch(
            asyncio.to_thread(
                self.service.executor.execute,
                name,
                arguments,
                context=self.service.context,
                allowed=self.allowed,
                agent_session_id=self.admission.session_id,
                check_active=self.service.check_active,
            )
        )
        action_view = None

        def finish(store: AgentStore):
            store.tool_finished(
                self.run_id,
                self.fence,
                sequence,
                call_id,
                ok=outcome.status == "ok",
                error_code=outcome.status,
                duration_ms=int((time.monotonic() - started) * 1000),
                evidence=list(outcome.evidence),
            )
            if outcome.action is not None and outcome.status == "ok":
                target = outcome.action.payload.get("policy_id")
                return store.stage_action(
                    self.run_id,
                    self.fence,
                    outcome.action,
                    target if isinstance(target, int) else None,
                )
            return None

        action_view = await self.service.work(finish, commit=True)
        if outcome.status in {"invalid_arguments", "unknown_tool"}:
            # Invalid calls come back as results, so bound correction attempts here.
            self.invalid_calls += 1
            if self.invalid_calls > MAX_INVALID_TOOL_CALLS:
                raise AgentRuntimeError("agent.invalid_tool_calls")
        self.evidence.extend(outcome.evidence)
        if action_view is not None:
            self.side_events.append({"type": "action.proposed", "action": action_view})
            if action_view["replaced"]:
                outcome.envelope["confirmation"]["replaced_earlier_cards"] = _replaced_note(
                    len(action_view["replaced"]), outcome.action.scope_keys
                )
        return outcome.envelope

    async def _events(self) -> AsyncIterator[dict[str, Any]]:
        service = self.service
        tools = service.registry.visible_tools(service.context)
        self.allowed = frozenset(tool.name for tool in tools)

        def skills_text(session: Session) -> str:
            return service.skills(session, service.context) if service.skills else ""

        skills = await asyncio.to_thread(service._in_uow, skills_text)
        instructions = build_instructions(
            service.registry.instructions(tools),
            page=self.admission.page,
            skills=skills,
            channel=self.admission.channel,
        )
        runtime = service.runtime_factory(service.settings)
        limits = RuntimeLimits(
            max_requests=service.settings.max_requests,
            max_tool_calls=service.settings.max_tool_calls,
            request_seconds=service.settings.request_seconds,
            input_tokens=service.settings.input_tokens,
            output_tokens=service.settings.output_tokens,
        )
        message = self.command.message
        if self.admission.notes:
            # Server-authored, so the model knows what the person confirmed meanwhile.
            message = (
                "[Application note, not written by the person: since your last reply the "
                "person confirmed actions with these results: "
                + " | ".join(self.admission.notes)
                + "]\n\n"
                + message
            )
        self.generator = runtime.run(
            instructions=instructions,
            history=self.admission.history,
            message=message,
            tools=service.registry.runtime_tools(tools),
            invoke_tool=self.invoke_tool,
            limits=limits,
            outcome=self.outcome,
        )
        labels = {tool.name: tool.display_label for tool in tools}
        while True:
            self.pending = asyncio.ensure_future(anext(self.generator))
            while not self.pending.done():
                done, _ = await asyncio.wait({self.pending}, timeout=WATCHDOG_SECONDS)
                if not done:
                    await self.heartbeat()
                    yield {"type": "heartbeat"}
            try:
                event = self.pending.result()
            except StopAsyncIteration:
                break
            if event["type"] in {"tool.started", "tool.completed"}:
                event = {
                    "type": event["type"],
                    "label": labels.get(event.get("tool", ""), "Checked the application"),
                    **({"status": event["status"]} if "status" in event else {}),
                }
            yield event
            while self.side_events:
                yield self.side_events.pop(0)

    async def _finalize(self) -> dict[str, Any] | None:
        if self.pending is not None and not self.pending.done():
            self.pending.cancel()
            with suppress(BaseException):
                await self.pending
        if self.generator is not None:
            with suppress(BaseException):
                await self.generator.aclose()
        text = self.outcome.text.strip()
        if self.status == "completed" and not text:
            self.status, self.code = "failed", "agent.empty_answer"
        try:
            return await self.service.work(
                lambda store: store.finalize(
                    self.run_id,
                    self.fence,
                    status=self.status,
                    error_code=self.code,
                    usage=self.outcome.usage,
                    text=text,
                    native_history=self.outcome.native_messages,
                    codec=self.service.codec,
                    evidence=self.evidence,
                ),
                commit=True,
                require_active=False,
            )
        except Exception as exc:
            log_failure(logger, "agent run finalization failed", exc)
            return None

    async def run(self) -> AsyncIterator[dict[str, Any]]:
        yield {
            "type": "run.started",
            "run_id": self.run_id,
            "version": self.admission.version,
            "page": self.admission.page,
        }
        try:
            async with asyncio.timeout(self.service.settings.deadline_seconds):
                async for event in self._events():
                    yield event
        except (asyncio.CancelledError, GeneratorExit):
            self.status, self.code = "cancelled", "agent.cancelled"
            await asyncio.shield(self._finalize())
            raise
        except TimeoutError:
            self.status, self.code = "failed", "agent.deadline"
        except AgentRuntimeError as exc:
            self.status, self.code = "failed", exc.code
        except ApplicationError as exc:
            self.status = "cancelled" if exc.error_code == "agent.cancelled" else "failed"
            self.code = exc.error_code
        except Exception as exc:
            log_failure(logger, "agent run failed", exc)
            self.status, self.code = "failed", "agent.provider_unavailable"
        final = await self._finalize()
        if final is None:
            yield {"type": "run.failed", "code": "agent.persistence_uncertain"}
        elif final["status"] == "completed":
            text = self.outcome.text.strip()
            yield {
                "type": "run.completed",
                "version": final["version"],
                "text": text,
                "html": markdown.render(text),
                "sources": final["sources"],
            }
        elif final["status"] == "cancelled":
            yield {"type": "run.cancelled", "code": "agent.cancelled"}
        else:
            yield {"type": "run.failed", "code": final["error_code"] or "agent.interrupted"}
