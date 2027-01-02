"""Request-owned run coordination with short database transactions only."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from core.application.agent import contracts, markdown
from core.application.agent.access import require_agent_access
from core.application.agent.actions import ActionRegistry, ActionRequest, RemoteOutcomeUnknown
from core.application.agent.executor import ToolExecutor
from core.application.agent.logs import log_failure
from core.application.agent.prompt import (
    build_instructions,
    instructions_hash,
    page_context_note,
    turn_context,
)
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
OUTPUT_TRUNCATED_NOTE = "(This reply reached the length limit and was cut short. Ask for the rest or a narrower filter.)"
RuntimeFactory = Callable[[AgentSettings], contracts.AgentRuntime]
Grants = Callable[[Session, RequestContext, frozenset[Capability]], frozenset[Capability]]
# Strong references to disconnect-finalization tasks so GC cannot drop them
# while running in the background after a client disconnect (audit L9).
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def _on_background_task_done(task: asyncio.Task[Any]) -> None:
    _BACKGROUND_TASKS.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log_failure(logger, "agent background finalization failed", exc)


def _track_background_task(coro) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_on_background_task_done)
    return task


async def drain_background_tasks(timeout: float = 5.0) -> None:
    """Wait briefly for detached disconnect-finalization tasks to finish on shutdown."""
    pending = tuple(_BACKGROUND_TASKS)
    if not pending:
        return
    done, still_pending = await asyncio.wait(pending, timeout=timeout)
    for task in done:
        if not task.cancelled():
            with suppress(BaseException):
                task.exception()
    for task in still_pending:
        task.cancel()
    if still_pending:
        await asyncio.gather(*still_pending, return_exceptions=True)


class _OutcomeUnknownError(Exception):
    pass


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
        self.unit_of_work, self.settings, self.registry = unit_of_work, settings, registry
        self.executor, self.runtime_factory, self.codec = executor, runtime_factory, codec
        self.web_session_id, self.actions = web_session_id, actions or ActionRegistry()
        self.app_runtime, self.settings_source = app_runtime, settings_source
        self.skills, self.access_check, self.grants = skills, access_check, grants

    def check_active(self, session: Session) -> frozenset[Capability]:
        if not (self.settings_source() if self.settings_source else self.settings).enabled:
            raise ForbiddenError("The assistant is turned off.", error_code="agent.disabled")
        user = session.get(AppUser, self.context.user_id)
        granted = capabilities_for_role(user.role) if user is not None else frozenset()
        if user is None or user.status != "approved" or Capability.AGENT_USE not in granted:
            raise ForbiddenError("Assistant access was revoked.", error_code="agent.access_revoked")
        if self.grants is not None:
            granted = self.grants(session, self.context, granted)
        if self.web_session_id is not None:
            now, ws = datetime.utcnow(), WebSession
            q = session.query(ws.id).filter(
                ws.id == self.web_session_id,
                ws.app_user_id == self.context.user_id,
                ws.revoked_at.is_(None),
                ws.absolute_expires_at > now,
                ws.idle_expires_at > now,
            )
            if q.first() is None:
                raise ForbiddenError("Your session ended.", error_code="agent.access_revoked")
        if self.access_check is not None:
            self.access_check(session)
        return granted

    def require_current(self, session: Session, capabilities) -> None:
        granted = self.check_active(session)
        if any(cap not in granted for cap in capabilities):
            raise ForbiddenError(
                "You no longer have permission for this.", error_code="auth.missing_capability"
            )

    def _in_uow(self, op):
        with self.unit_of_work() as uow:
            res = op(uow.session)
            uow.commit()
            return res

    async def work(self, op, *, commit: bool = False, require_active: bool = True):
        def run():
            with self.unit_of_work() as uow:
                if require_active:
                    self.check_active(uow.session)
                res = op(AgentStore(uow.session, self.context, self.settings))
                if commit:
                    uow.commit()
                return res

        return await asyncio.to_thread(run)

    # Conversations -----------------------------------------------------------

    async def list_sessions(self) -> list[dict[str, Any]]:
        return await self.work(lambda s: s.list())

    async def create_session(self) -> dict[str, Any]:
        return await self.work(
            lambda s: s.create(model=self.settings.model, codec=self.codec), commit=True
        )

    async def load_session(self, session_id: str) -> dict[str, Any]:
        def load(store: AgentStore) -> dict[str, Any]:
            store.recover()
            view = store.load(session_id)
            for msg in view["messages"]:
                if msg["role"] == "assistant":
                    msg["html"] = markdown.render(msg["text"])
            return view

        return await self.work(load, commit=True)

    async def rename_session(self, session_id: str, title: str) -> dict[str, Any]:
        return await self.work(lambda s: s.rename(session_id, title), commit=True)

    async def delete_session(self, session_id: str) -> None:
        await self.work(lambda s: s.delete(session_id), commit=True)

    async def run_status(self, session_id: str, run_id: str) -> dict[str, Any]:
        def check(store: AgentStore) -> dict[str, Any]:
            store.recover()
            return store.run_status(session_id, run_id)

        return await self.work(check, commit=True)

    async def set_feedback(
        self, session_id: str, run_id: str, rating: str, comment: str | None
    ) -> dict[str, Any]:
        return await self.work(
            lambda s: s.set_feedback(session_id, run_id, rating, comment), commit=True
        )

    async def page_hints(self, resource_type: str, resource_id: int) -> list[dict[str, Any]]:
        from core.application.agent import evidence as ev
        from core.application.agent.hints import page_hints

        def load(store: AgentStore) -> list[dict[str, Any]]:
            if not ev.authorized(
                store.db, self.context, {"kind": resource_type, "id": resource_id}
            ):
                return []
            return page_hints(store.db, resource_type, resource_id)

        return await self.work(load)

    async def cancel_run(self, session_id: str, run_id: str) -> dict[str, Any]:
        return await self.work(
            lambda s: s.cancel(session_id, run_id), commit=True, require_active=False
        )

    # Turns -------------------------------------------------------------------

    def manifest(self) -> dict[str, Any]:
        tools = self.registry.visible_tools(self.context)
        limits = {
            k: v for k, v in self.settings.manifest().items() if k not in {"enabled", "model"}
        }
        ihash = instructions_hash(self.registry.instructions(tools))
        return {
            "protocol": 1,
            "codec": self.codec,
            "model": self.settings.model,
            "instructions_sha256": ihash,
            "registry": self.registry.manifest(),
            "limits": limits,
        }

    async def admit(self, session_id: str, command: TurnCommand) -> Admission:
        mf = self.manifest()
        return await self.work(
            lambda s: s.admit(session_id, command, codec=self.codec, manifest=mf), commit=True
        )

    async def stream(
        self, admission: Admission, command: TurnCommand, *, include_tool_name: bool = False
    ) -> AsyncIterator[dict]:
        runner = _TurnRunner(self, admission, command, include_tool_name=include_tool_name).run()
        try:
            async for ev in runner:
                yield ev
        finally:
            await runner.aclose()

    # Confirmed actions -------------------------------------------------------

    async def confirm_action(
        self, session_id: str, action_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        def admit(store: AgentStore):
            act = store.peek_action(action_id)
            spec = self.actions.get(act.action_type)
            if act.session_id != session_id or spec is None:
                raise ConflictError(
                    "That confirmation is unavailable.", error_code="agent.action_unsupported"
                )
            for cap in spec.capabilities:
                require_capability(self.context, cap)
            self.require_current(store.db, spec.capabilities)
            ver = store.owned(session_id).version
            cmd = TurnCommand(
                f"Confirmed: {spec.label}", ver, idempotency_key, kind="action", action_id=action_id
            )
            mf = {"protocol": 1, "action_type": act.action_type}
            adm = store.admit(session_id, cmd, codec=self.codec, manifest=mf)
            if adm.duplicate:
                return adm, None, None, spec
            c = store.claim_action(action_id)
            return adm, dict(c.payload), c.fingerprint, spec

        adm, payload, fp, spec = await self.work(admit, commit=True)
        if adm.duplicate:
            return {"run_id": adm.run_id, "status": adm.status, "duplicate": True}

        req = ActionRequest(action_id, payload, fp)

        def call_for(s: Session | None) -> contracts.ToolCall:
            return contracts.ToolCall(
                s, self.context, self.app_runtime, agent_session_id=session_id
            )

        def settle(s: Session, res: Any) -> None:
            AgentStore(s, self.context, self.settings).settle_action(
                action_id, ok=True, outcome=res.outcome, error_code=None
            )

        def run_action():
            if not spec.remote:

                def local(s: Session):
                    self.require_current(s, spec.capabilities)
                    res = spec.execute(call_for(s), req)
                    settle(s, res)
                    return res

                return self._in_uow(local)
            # Remote call runs strictly outside any open DB transaction.
            with self.unit_of_work() as uow:
                self.require_current(uow.session, spec.capabilities)
            res = spec.execute(call_for(None), req)
            try:

                def settle_remote(s: Session) -> None:
                    settle(s, res)
                    self._audit_remote(s, spec.action_type, action_id, "success")

                self._in_uow(settle_remote)
            except Exception as exc:
                raise _OutcomeUnknownError from exc
            return res

        status, code, text, evidence = "completed", None, "", []
        try:
            task = asyncio.ensure_future(asyncio.to_thread(run_action))

            def heartbeat(store: AgentStore) -> None:
                store.heartbeat(adm.run_id, adm.fence)

            while not (await asyncio.wait({task}, timeout=WATCHDOG_SECONDS))[0]:
                with suppress(Exception):
                    await self.work(heartbeat, commit=True, require_active=False)
            result = task.result()
            text, evidence = result.message, [item.as_dict() for item in result.evidence]
        except _OutcomeUnknownError as exc:
            log_failure(logger, "agent remote action outcome not recorded", exc)
            with suppress(Exception):

                def audit_unknown(s: Session) -> None:
                    self._audit_remote(s, spec.action_type, action_id, "unknown")

                await asyncio.to_thread(self._in_uow, audit_unknown)
            status, code = "failed", "agent.action_outcome_unknown"
            text = "The request reached the other system, but saving the result failed. Check it there before trying again."
        except Exception as exc:
            if isinstance(exc, ApplicationError):
                status, code, text = "failed", exc.error_code, exc.detail
            else:
                log_failure(logger, "agent action failed", exc)
                status, code, text = (
                    "failed",
                    "agent.action_failed",
                    "The action could not be completed.",
                )
            audit_uncertain = spec.remote and isinstance(exc, RemoteOutcomeUnknown)
            with suppress(Exception):

                def settle_failed(store: AgentStore) -> None:
                    store.settle_action(action_id, ok=False, outcome=None, error_code=code)
                    if audit_uncertain:
                        self._audit_remote(store.db, spec.action_type, action_id, "unknown")

                await self.work(settle_failed, commit=True, require_active=False)

        final = await self._finalize_run(
            adm.run_id,
            adm.fence,
            "agent action finalization failed",
            status=status,
            error_code=code,
            usage=contracts.AgentUsage(known=True),
            text=text,
            evidence=evidence,
        ) or {
            "run_id": adm.run_id,
            "status": status,
            "sources": [],
            "error_code": "agent.persistence_uncertain",
        }
        ast = "executed" if status == "completed" else "failed"
        return final | {"action_status": ast, "text": text, "html": markdown.render(text)}

    async def _finalize_run(
        self, run_id: str, fence: int, label: str, **kw
    ) -> dict[str, Any] | None:
        try:
            return await self.work(
                lambda s: s.finalize(run_id, fence, **kw), commit=True, require_active=False
            )
        except Exception as exc:
            log_failure(logger, label, exc)
            return None

    def _audit_remote(self, session: Session, action_type: str, action_id: str, outcome: str):
        kw = {
            "category": "agent",
            "outcome": outcome,
            "actor": self.context.actor,
            "correlation_id": self.context.correlation_id,
            "object_type": "agent_action",
            "object_id": action_id,
            "metadata": {"source": "assistant"},
            "commit": False,
        }
        record_audit(session, f"agent.{action_type}", **kw)


class _TurnRunner:
    def __init__(
        self,
        service: AgentService,
        admission: Admission,
        command: TurnCommand,
        *,
        include_tool_name: bool = False,
    ):
        self.service, self.admission, self.command = service, admission, command
        self.include_tool_name, self.run_id, self.fence = (
            include_tool_name,
            admission.run_id,
            admission.fence,
        )
        self.outcome = contracts.RuntimeOutcome()
        self.side_events: list[dict[str, Any]] = []
        self.evidence: list[dict[str, Any]] = []
        self.allowed: frozenset[str] = frozenset()
        self.pending: asyncio.Task | None = None
        self.generator: AsyncIterator[dict[str, Any]] | None = None
        self._finalize_task: asyncio.Task[dict[str, Any] | None] | None = None
        self.status, self.code, self.invalid_calls = "completed", None, 0

    async def invoke_tool(self, name: str, call_id: str, arguments: dict[str, Any]) -> dict:
        svc, spec = self.service, self.service.registry.get(name)

        def start(s: AgentStore) -> int:
            s.heartbeat(self.run_id, self.fence)
            tname, tver = (name, spec.version) if spec else ("unknown", None)
            return s.tool_started(self.run_id, self.fence, call_id, tname, tver)

        seq, started = await svc.work(start, commit=True), time.monotonic()
        ek = {
            "context": svc.context,
            "allowed": self.allowed,
            "agent_session_id": self.admission.session_id,
            "check_active": svc.check_active,
        }
        outcome = await asyncio.to_thread(svc.executor.execute, name, arguments, **ek)

        def finish(s: AgentStore):
            kw = {
                "ok": outcome.status == "ok",
                "error_code": outcome.status,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "evidence": list(outcome.evidence),
            }
            s.tool_finished(self.run_id, self.fence, seq, call_id, **kw)
            if outcome.action is not None and outcome.status == "ok":
                pid = outcome.action.payload.get("policy_id")
                return s.stage_action(
                    self.run_id, self.fence, outcome.action, pid if isinstance(pid, int) else None
                )
            return None

        action_view = await svc.work(finish, commit=True)
        if outcome.status in {"invalid_arguments", "unknown_tool"}:
            self.invalid_calls += 1
            if self.invalid_calls > 3:
                raise contracts.AgentRuntimeError("agent.invalid_tool_calls")
        self.evidence.extend(outcome.evidence)
        if action_view is not None:
            self.side_events.append({"type": "action.proposed", "action": action_view})
            if repl := action_view["replaced"]:
                sk = outcome.action.scope_keys
                about = f"for the same {', '.join(sk)}" if sk else "of the same type in this chat"
                note = f"This card replaced {len(repl)} earlier pending card(s) {about}. Their buttons no longer work; tell the person to use this card."
                outcome.envelope["confirmation"]["replaced_earlier_cards"] = {
                    "count": len(repl),
                    "note": note,
                }
        return outcome.envelope

    async def _events(self) -> AsyncIterator[dict[str, Any]]:
        svc, st = self.service, self.service.settings
        tools = svc.registry.visible_tools(svc.context)
        self.allowed = frozenset(t.name for t in tools)
        skills = await asyncio.to_thread(
            svc._in_uow, lambda s: svc.skills(s, svc.context) if svc.skills else ""
        )
        instr = build_instructions(svc.registry.instructions(tools), channel=self.admission.channel)
        limits = contracts.RuntimeLimits(
            st.max_requests,
            st.max_tool_calls,
            st.request_seconds,
            st.input_tokens,
            st.output_tokens,
        )
        prefixes = []
        if self.admission.notes:
            joined = " | ".join(self.admission.notes)
            prefixes.append(
                f"[Application note, not written by the person: since your last reply the person confirmed actions with these results: {joined}]"
            )
        if note := page_context_note(self.admission.page):
            prefixes.append(note)
        msg = "\n\n".join([*prefixes, self.command.message]) if prefixes else self.command.message
        rk = {
            "instructions": instr,
            "dynamic_instructions": turn_context(skills),
            "history": self.admission.history,
            "message": msg,
            "tools": svc.registry.runtime_tools(tools),
            "invoke_tool": self.invoke_tool,
            "limits": limits,
            "outcome": self.outcome,
        }
        self.generator = svc.runtime_factory(st).run(**rk)
        labels = {t.name: t.display_label for t in tools}

        def heartbeat(store: AgentStore) -> None:
            store.heartbeat(self.run_id, self.fence)

        while True:
            self.pending = asyncio.ensure_future(anext(self.generator))
            while not self.pending.done():
                if not (await asyncio.wait({self.pending}, timeout=WATCHDOG_SECONDS))[0]:
                    await svc.work(heartbeat, commit=True)
                    yield {"type": "heartbeat"}
            try:
                ev = self.pending.result()
            except StopAsyncIteration:
                break
            if ev["type"] in {"tool.started", "tool.completed"}:
                tname = ev.get("tool", "")
                ev = {
                    "type": ev["type"],
                    "label": labels.get(tname, "Checked the application"),
                    **({"tool": tname} if self.include_tool_name and tname else {}),
                    **({"status": ev["status"]} if "status" in ev else {}),
                }
            yield ev
            while self.side_events:
                yield self.side_events.pop(0)

    def _final_text(self) -> str:
        text = self.outcome.text.strip()
        if not text or not self.outcome.truncated:
            return text
        return f"{text}{'\n```' if text.count('```') % 2 else ''}\n\n{OUTPUT_TRUNCATED_NOTE}"

    async def _finalize(self) -> dict[str, Any] | None:
        if self.pending is not None and not self.pending.done():
            self.pending.cancel()
            with suppress(BaseException):
                await self.pending
        if self.generator is not None:
            with suppress(BaseException):
                await self.generator.aclose()
        text = self._final_text()
        if self.status == "completed" and not text:
            self.status = "failed"
            self.code = "agent.output_truncated" if self.outcome.truncated else "agent.empty_answer"
        return await self.service._finalize_run(
            self.run_id,
            self.fence,
            "agent run finalization failed",
            status=self.status,
            error_code=self.code,
            usage=self.outcome.usage,
            text=text,
            native_history=self.outcome.native_messages,
            codec=self.service.codec,
            evidence=self.evidence,
        )

    def _start_finalize(self) -> asyncio.Task[dict[str, Any] | None]:
        if self._finalize_task is None:
            self._finalize_task = _track_background_task(self._finalize())
        return self._finalize_task

    async def run(self) -> AsyncIterator[dict[str, Any]]:
        final: dict[str, Any] | None = None
        try:
            yield {
                "type": "run.started",
                "run_id": self.run_id,
                "version": self.admission.version,
                "page": self.admission.page,
            }
            async with asyncio.timeout(self.service.settings.deadline_seconds):
                async for ev in self._events():
                    yield ev
        except (asyncio.CancelledError, GeneratorExit):
            self.status, self.code = "cancelled", "agent.cancelled"
            raise
        except TimeoutError:
            self.status, self.code = "failed", "agent.deadline"
        except contracts.AgentRuntimeError as exc:
            self.status, self.code = "failed", exc.code
        except ApplicationError as exc:
            self.status = "cancelled" if exc.error_code == "agent.cancelled" else "failed"
            self.code = exc.error_code
        except Exception as exc:
            log_failure(logger, "agent run failed", exc)
            self.status, self.code = "failed", "agent.provider_unavailable"
        except BaseException:
            self.status, self.code = "failed", "agent.interrupted"
            raise
        finally:
            final = await asyncio.shield(self._start_finalize())
        if final is None:
            yield {"type": "run.failed", "code": "agent.persistence_uncertain"}
        elif final["status"] == "completed":
            text = self._final_text()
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
