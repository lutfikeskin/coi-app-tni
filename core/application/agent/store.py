"""Owner-scoped agent persistence in short transactions (callers commit).

Row lock order everywhere: agent_sessions -> agent_budgets -> agent_runs.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, NoReturn

from sqlalchemy import delete, func, null, or_, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from core import agent_models as m
from core import business_time
from core.application.agent import evidence as ev_kinds
from core.application.agent.access import require_agent_access
from core.application.agent.contracts import AgentUsage, PreparedAction
from core.application.agent.settings import AgentSettings
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, ConflictError, ResourceNotFoundError
from core.application.usage_service import UsageService
from core.database import Policy
from core.telemetry import TelemetryService

Sess, Run, Msg = m.AgentSession, m.AgentRun, m.AgentMessage
Tool, Act, Budget = m.AgentToolCall, m.AgentAction, m.AgentBudget

LEASE_SECONDS, ACTIONS_PER_MINUTE, MAX_SESSIONS_PER_USER = 30, 10, 100
ADMISSION_LOCK_TIMEOUT_MS, PURGE_BATCH, PURGE_MAX_BATCHES = 2000, 500, 20


@dataclass(frozen=True)
class PageContext:
    resource_type: str | None = None
    resource_id: int | None = None


@dataclass(frozen=True)
class TurnCommand:
    message: str
    expected_version: int
    idempotency_key: str
    page_context: PageContext = field(default_factory=PageContext)
    kind: str = "message"
    action_id: str | None = None

    def digest(self) -> str:
        p = self.page_context
        body = {
            "message": self.message,
            "kind": self.kind,
            "action_id": self.action_id,
            "page": [p.resource_type, p.resource_id],
            "protocol": 1,
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Admission:
    run_id: str
    session_id: str
    status: str
    version: int
    duplicate: bool
    fence: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)
    page: dict[str, Any] | None = None
    notes: tuple[str, ...] = ()
    channel: str = "web"


def hash_key(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _deny(code: str, msg: str) -> NoReturn:
    raise ConflictError(msg, error_code=f"agent.{code}")


def _adjust_budget(budget: Budget | None, run: Run, charged: int) -> None:
    if budget is not None and budget.day == business_time.eastern_date(run.created_at):
        budget.charged_tokens = max(0, budget.charged_tokens - (run.charged_tokens - charged))
    run.charged_tokens = charged


def _close_children(
    s: Session,
    run_id: str,
    code: str,
    tenant_id: int,
    *,
    user_id: int | None = None,
    expire_actions: bool = True,
) -> None:
    s.query(Tool).filter_by(run_id=run_id, status="started").update(
        {"status": "cancelled", "error_code": code}, synchronize_session=False
    )
    if expire_actions:
        f: dict[str, Any] = {"tenant_id": tenant_id, "run_id": run_id, "status": "pending"}
        if user_id is not None:
            f["user_id"] = user_id
        s.query(Act).filter_by(**f).update(
            {"status": "expired", "payload": None, "error_code": code}, synchronize_session=False
        )


class AgentStore:
    def __init__(self, session: Session, context: RequestContext, settings: AgentSettings) -> None:
        self.db, self.settings = session, settings
        self.context = require_agent_access(context)
        self.tenant_id, self.user_id = int(context.tenant_id), int(context.user_id)

    def _q(self, model, *, by_user: bool = True, **filt):
        f: dict[str, Any] = {"tenant_id": self.tenant_id, **filt}
        if by_user:
            f["user_id"] = self.user_id
        return self.db.query(model).filter_by(**f)

    def _one(self, model, err_msg: str, *, lock: bool = False, by_user: bool = True, **filt):
        q = self._q(model, by_user=by_user, **filt)
        if (row := (q.with_for_update() if lock else q).one_or_none()) is None:
            raise ResourceNotFoundError(err_msg)
        return row

    def _add(self, row):
        self.db.add(row)
        self.db.flush()
        return row

    def _links(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return ev_kinds.links(self.db, ev_kinds.normalize(items), self.context)

    # Sessions ----------------------------------------------------------------

    def owned(self, session_id: str, *, lock: bool = False) -> Sess:
        return self._one(Sess, "Conversation is unavailable.", lock=lock, id=session_id)

    @staticmethod
    def summary(r: Sess) -> dict[str, Any]:
        t = r.title or "New conversation"
        return {
            "id": r.id,
            "version": r.version,
            "status": r.status,
            "title": t,
            "updated_at": r.updated_at,
        }

    def create(self, *, model: str, codec: str, channel: str = "web") -> dict[str, Any]:
        self._budget_lock()
        if (
            int(self._q(Sess).with_entities(func.count(Sess.id)).scalar() or 0)
            >= MAX_SESSIONS_PER_USER
        ):
            _deny("session_limit", "Delete an old conversation before starting another.")
        row = Sess(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            model=model,
            codec=codec,
            channel=channel,
        )
        return self.summary(self._add(row))

    def list(self) -> list[dict[str, Any]]:
        q = self._q(Sess).order_by(Sess.updated_at.desc(), Sess.id.desc())
        return [self.summary(r) for r in q.limit(MAX_SESSIONS_PER_USER).all()]

    def rename(self, session_id: str, title: str) -> dict[str, Any]:
        r = self.owned(session_id, lock=True)
        r.title, r.title_set_at, r.updated_at, r.version = (
            title,
            (now := datetime.utcnow()),
            now,
            r.version + 1,
        )
        self.db.flush()
        return self.summary(r)

    def delete(self, session_id: str) -> None:
        row = self.owned(session_id, lock=True)
        if self.db.query(Run.id).filter_by(session_id=row.id, status="running").first():
            _deny("busy", "Stop the running reply first.")
        cond = or_(Act.status == "executing", Act.error_code == "agent.action_outcome_unknown")
        if (
            self._q(Act, by_user=False, session_id=row.id)
            .filter(cond)
            .with_entities(Act.id)
            .first()
        ):
            msg = "A confirmed action in this conversation is still running or has an unknown outcome, so the conversation is kept. Check the action in the other system."
            _deny("action_unresolved", msg)
        for model in (Msg, Tool, Act, Run):
            self.db.execute(delete(model).where(model.session_id == row.id))
        self.db.execute(delete(Sess).where(Sess.id == row.id))

    # Authorization & loading -------------------------------------------------

    def _expired(self, run: Run) -> bool:
        return run.created_at < datetime.utcnow() - timedelta(days=self.settings.content_days)

    def _run_permitted(self, run: Run) -> bool:
        if self._expired(run):
            return False
        return all(ev_kinds.authorized(self.db, self.context, i) for i in run.evidence or [])

    def load(self, session_id: str) -> dict[str, Any]:
        row, now = self.owned(session_id), datetime.utcnow()
        rq = self._q(Run, by_user=False, session_id=row.id).order_by(Run.turn_number.desc())
        runs = list(reversed(rq.limit(40).all()))
        allowed = {r.id for r in runs if self._run_permitted(r)}
        mq = self.db.query(Msg).filter(
            Msg.session_id == row.id, Msg.run_id.in_(allowed), Msg.content.is_not(None)
        )
        msgs = mq.order_by(Msg.sequence).all()
        aq = self._q(Act, session_id=row.id).filter(Act.run_id.in_(allowed))
        by_run: dict[str, list[dict[str, Any]]] = {}
        for act in aq.order_by(Act.created_at).all():
            if act.status == "pending" and act.expires_at <= now:
                act.status, act.payload = "expired", None
            by_run.setdefault(act.run_id, []).append(self.action_view(act))
        evidence: list[dict[str, Any]] = []
        run_views = []
        for r in runs:
            ok, exp = r.id in allowed, self._expired(r)
            run_ev = ev_kinds.normalize(r.evidence or []) if ok else []
            evidence.extend(run_ev)
            run_views.append(
                {
                    "id": r.id,
                    "turn": r.turn_number,
                    "kind": r.kind,
                    "status": r.status,
                    "error_code": r.error_code,
                    "expired": exp,
                    "feedback": r.feedback,
                    "withheld": not ok and not exp,
                    "sources": ev_kinds.links(self.db, run_ev, self.context),
                    "actions": by_run.get(r.id, []),
                }
            )
        view_msgs = [{"run_id": x.run_id, "role": x.role, "text": x.content} for x in msgs]
        return self.summary(row) | {
            "messages": view_msgs,
            "runs": run_views,
            "sources": self._links(evidence),
            "withheld": any(v["withheld"] for v in run_views),
        }

    @staticmethod
    def action_view(a: Act) -> dict[str, Any]:
        return {
            "id": a.id,
            "type": a.action_type,
            "status": a.status,
            "summary": a.summary if a.status == "pending" else None,
            "expires_at": a.expires_at,
            "outcome": a.outcome,
            "error_code": a.error_code,
        }

    def replay_history(self, row: Sess, codec: str) -> list[dict[str, Any]]:
        if self.settings.history_turns == 0:
            return []
        q = self._q(Run, by_user=False, session_id=row.id, kind="message")
        q = q.filter(Run.status == "completed", Run.native_history.is_not(None))
        batches, used = [], 0
        for run in q.order_by(Run.turn_number.desc()).limit(self.settings.history_turns).all():
            if run.codec != codec:
                _deny(
                    "history_incompatible",
                    "This conversation was created by an older assistant version. Start a new conversation.",
                )
            if not self._run_permitted(run):
                _deny(
                    "history_withheld",
                    "This conversation refers to records you can no longer open. Start a new conversation.",
                )
            size = len(json.dumps(run.native_history, ensure_ascii=False).encode("utf-8"))
            if used + size > self.settings.history_bytes:
                break
            used += size
            batches.append(list(run.native_history))
        return [msg for batch in reversed(batches) for msg in batch]

    # Admission ---------------------------------------------------------------

    def _budget_lock(self) -> Budget:
        q = (
            update(Budget)
            .where(Budget.tenant_id == self.tenant_id)
            .values(version=Budget.version + 1)
        )
        if not self.db.execute(q).rowcount:
            try:
                with self.db.begin_nested():
                    self.db.add(Budget(tenant_id=self.tenant_id, day=business_time.today()))
            except IntegrityError as exc:
                raise ConflictError(
                    "The assistant is busy. Try again.", error_code="agent.busy"
                ) from exc
        return self._q(Budget, by_user=False).populate_existing().one()

    def recover(self) -> int:
        now = datetime.utcnow()
        count = interrupt_expired_runs(self.db, self.settings, now, tenant_id=self.tenant_id)
        expire_stranded_actions(self.db, now, tenant_id=self.tenant_id)
        self.db.flush()
        return count

    def resolve_page(self, page: PageContext) -> dict[str, Any] | None:
        rt, rid = page.resource_type, page.resource_id
        if rt is None and rid is None:
            return None
        if rt not in {"policy", "customer"} or rid is None:
            raise ApplicationValidationError("The page context is not supported.")
        if not ev_kinds.authorized(self.db, self.context, {"kind": rt, "id": rid}):
            return None
        if rt == "policy":
            pol = self.db.get(Policy, rid)
            num = re.sub(r"[^A-Za-z0-9 ./-]", "", str(pol.policy_number or ""))[:40]
            label = f"policy {num or '#' + str(pol.id)}"
        else:
            label = f"customer #{rid}"
        return {"resource_type": rt, "resource_id": rid, "label": label}

    def admit(
        self, session_id: str, command: TurnCommand, *, codec: str, manifest: dict[str, Any]
    ) -> Admission:
        if self.db.get_bind().dialect.name == "postgresql":
            self.db.execute(text(f"SET LOCAL lock_timeout = '{ADMISSION_LOCK_TIMEOUT_MS}ms'"))
        try:
            return self._admit(session_id, command, codec=codec, manifest=manifest)
        except DBAPIError as exc:
            code = getattr(exc.orig, "pgcode", None) or getattr(exc.orig, "sqlstate", None)
            if code in {"55P03", "40P01"}:
                raise ConflictError(
                    "The assistant is busy. Try again.", error_code="agent.busy"
                ) from exc
            raise

    def _admit(
        self, session_id: str, command: TurnCommand, *, codec: str, manifest: dict[str, Any]
    ) -> Admission:
        row = self.owned(session_id, lock=True)
        digest, key = command.digest(), hash_key(command.idempotency_key)
        if (
            prior := self.db.query(Run)
            .filter_by(session_id=row.id, idempotency_key=key)
            .one_or_none()
        ):
            if prior.request_digest != digest:
                _deny(
                    "idempotency_conflict",
                    "This request key was already used for a different message.",
                )
            return Admission(prior.id, row.id, prior.status, row.version, duplicate=True)
        is_msg = command.kind == "message"
        if row.status != "active":
            _deny("closed", "This conversation is closed.")
        if is_msg and row.version != command.expected_version:
            _deny("stale_version", "The conversation changed. Reload it before sending.")
        if is_msg and (row.model != self.settings.model or row.codec != codec):
            _deny("config_changed", "The assistant was updated. Start a new conversation.")
        page = self.resolve_page(command.page_context)
        history = self.replay_history(row, codec) if is_msg else []
        notes = self.action_notes(row) if is_msg else ()

        # Take tenant budget lock last so long history reads never block other users.
        budget = self._budget_lock()
        self.recover()
        running = self._q(Run, by_user=False, status="running")
        if running.filter_by(user_id=self.user_id).first() is not None:
            _deny("busy", "A reply is already running.")
        if running.count() >= self.settings.tenant_concurrency:
            _deny("busy", "The assistant is busy. Try again shortly.")
        now = datetime.utcnow()
        rq = self._q(Run, kind=command.kind).filter(Run.created_at > now - timedelta(minutes=1))
        cap = self.settings.turns_per_minute if is_msg else ACTIONS_PER_MINUTE
        if (
            command.kind in {"message", "action"}
            and int(rq.with_entities(func.count(Run.id)).scalar() or 0) >= cap
        ):
            _deny(
                "rate_limit",
                "Too many messages. Wait a minute."
                if is_msg
                else "Too many confirmations. Wait a minute.",
            )
        today = business_time.eastern_date(now)
        if budget.day != today:
            budget.day, budget.charged_tokens = today, sum(r.reserved_tokens for r in running.all())
        resv = self.settings.reservation_tokens if is_msg else 0
        if resv and budget.charged_tokens + resv > self.settings.daily_tokens:
            _deny("daily_limit", "The assistant's daily usage limit was reached.")
        since = business_time.start_of_day_utc(today)
        uq = self._q(Run).filter(Run.created_at >= since)
        user_today = int(
            uq.with_entities(func.coalesce(func.sum(Run.charged_tokens), 0)).scalar() or 0
        )
        if resv and user_today + resv > self.settings.user_daily_limit:
            _deny(
                "user_daily_limit",
                "You reached your daily assistant limit. It resets at midnight Eastern time.",
            )
        turn_no = (
            self.db.query(func.max(Run.turn_number)).filter_by(session_id=row.id).scalar() or 0
        ) + 1
        row.version, row.updated_at = row.version + 1, now
        if not row.title and is_msg:
            c = " ".join(command.message.split())
            row.title = (
                c if len(c) <= 64 else (c[:61].rsplit(" ", 1)[0] or c[:61]).rstrip(".,:;!?") + "..."
            )
            row.title_set_at = now
        budget.charged_tokens += resv
        ev = [{"kind": page["resource_type"], "id": page["resource_id"]}] if page else []
        run = self._add(
            Run(
                tenant_id=self.tenant_id,
                user_id=self.user_id,
                session_id=row.id,
                turn_number=turn_no,
                kind=command.kind,
                idempotency_key=key,
                request_digest=digest,
                lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                page_context=page,
                evidence=ev,
                manifest=manifest,
                reserved_tokens=resv,
                charged_tokens=resv,
                created_at=now,
            )
        )
        self.append_message(run, "user", command.message)
        return Admission(
            run.id,
            row.id,
            "running",
            row.version,
            False,
            run.fence,
            history,
            page,
            notes,
            row.channel or "web",
        )

    def action_notes(self, row: Sess) -> tuple[str, ...]:
        qmax = self.db.query(func.max(Run.turn_number)).filter_by(session_id=row.id, kind="message")
        last_msg = qmax.scalar() or 0
        q = self.db.query(Run).filter(
            Run.session_id == row.id,
            Run.kind == "action",
            Run.turn_number > last_msg,
            Run.status.in_(("completed", "failed")),
        )
        notes = []
        for r in q.order_by(Run.turn_number).all():
            mq = self.db.query(Msg.content).filter(Msg.run_id == r.id, Msg.role != "user")
            out = mq.order_by(Msg.sequence.desc()).limit(1).scalar()
            atype = (r.manifest or {}).get("action_type", "action")
            notes.append(
                f"{atype} {'succeeded' if r.status == 'completed' else 'failed'}: {(out or '')[:300]}"
            )
        return tuple(notes)

    # Running turn ------------------------------------------------------------

    def active_run(self, run_id: str, fence: int) -> Run:
        run = self._q(Run, id=run_id).with_for_update().one_or_none()
        if run is None or run.fence != fence or run.status != "running":
            _deny("interrupted", "This reply is no longer active.")
        return run

    def heartbeat(self, run_id: str, fence: int) -> None:
        run = self.active_run(run_id, fence)
        if run.cancel_requested:
            _deny("cancelled", "Stopped.")
        run.lease_expires_at = datetime.utcnow() + timedelta(seconds=LEASE_SECONDS)

    def append_message(self, run: Run, role: str, content: str) -> str:
        seq = (
            self.db.query(func.max(Msg.sequence)).filter_by(session_id=run.session_id).scalar() or 0
        ) + 1
        msg = Msg(
            tenant_id=self.tenant_id,
            session_id=run.session_id,
            run_id=run.id,
            sequence=seq,
            role=role,
            content=content,
        )
        return self._add(msg).id

    def tool_started(
        self, run_id: str, fence: int, call_id: str, name: str, version: int | None
    ) -> int:
        run = self.active_run(run_id, fence)
        run.tool_calls += 1
        cid = hash_key(f"{run.id}:{call_id}:{run.tool_calls}")
        self._add(
            Tool(
                tenant_id=self.tenant_id,
                session_id=run.session_id,
                run_id=run.id,
                call_id=cid,
                tool_name=name,
                tool_version=version,
                status="started",
            )
        )
        return run.tool_calls

    def tool_finished(
        self,
        run_id: str,
        fence: int,
        sequence: int,
        call_id: str,
        *,
        ok: bool,
        error_code: str | None,
        duration_ms: int,
        evidence: list[dict[str, Any]],
    ) -> None:
        run = self.active_run(run_id, fence)
        cid = hash_key(f"{run.id}:{call_id}:{sequence}")
        call = self.db.query(Tool).filter_by(run_id=run.id, call_id=cid).one()
        call.status, call.error_code, call.duration_ms = (
            ("completed" if ok else "failed"),
            (None if ok else error_code),
            duration_ms,
        )
        if evidence:
            run.evidence = ev_kinds.normalize([*(run.evidence or []), *evidence])

    def stage_action(
        self, run_id: str, fence: int, action: PreparedAction, target_policy_id: int | None
    ) -> dict[str, Any]:
        run, now = self.active_run(run_id, fence), datetime.utcnow()
        pending = self._q(
            Act, session_id=run.session_id, action_type=action.action_type, status="pending"
        ).all()
        sk = action.scope_keys
        replaced = [
            o
            for o in pending
            if sk is None or all((o.payload or {}).get(k) == action.payload.get(k) for k in sk)
        ]
        for o in replaced:
            o.status, o.payload = "cancelled", None
        row = self._add(
            Act(
                tenant_id=self.tenant_id,
                user_id=self.user_id,
                session_id=run.session_id,
                run_id=run.id,
                action_type=action.action_type,
                summary=action.summary,
                payload=action.payload,
                fingerprint=action.fingerprint,
                target_policy_id=target_policy_id,
                expires_at=now + timedelta(seconds=action.expires_in_seconds),
                created_at=now,
            )
        )
        return {**self.action_view(row), "replaced": [o.id for o in replaced]}

    def finalize(
        self,
        run_id: str,
        fence: int,
        *,
        status: str,
        error_code: str | None,
        usage: AgentUsage,
        text: str = "",
        native_history: list[dict[str, Any]] | None = None,
        codec: str | None = None,
        evidence: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if (sid := self._q(Run, id=run_id).with_entities(Run.session_id).scalar()) is None:
            _deny("interrupted", "This reply is no longer active.")
        session, budget, run = (
            self.owned(sid, lock=True),
            self._budget_lock(),
            self.active_run(run_id, fence),
        )
        if run.cancel_requested and status != "completed":
            status, error_code = "cancelled", "agent.cancelled"
        now, msg_id = datetime.utcnow(), None
        if status == "completed" and run.kind == "message":
            msg_id = self.append_message(run, "assistant", text or "(No answer text.)")
            run.native_history, run.codec = native_history, codec
        elif run.kind == "action" and text:
            msg_id = self.append_message(
                run, "assistant" if status == "completed" else "notice", text
            )
        if evidence:
            run.evidence = ev_kinds.normalize([*(run.evidence or []), *evidence])
        run.status, run.error_code, run.completed_at, run.model_requests = (
            status,
            error_code,
            now,
            usage.requests,
        )
        if usage.known:
            if usage.requests:
                run.input_tokens, run.output_tokens = usage.input_tokens, usage.output_tokens
                measured: dict[str, int | float] = {
                    "cache_read_tokens": usage.cache_read_tokens,
                    "cache_write_tokens": usage.cache_write_tokens,
                }
                # Never substitute extraction's fallback price for an unpriced assistant.
                rates = UsageService.PRICING.get(self.settings.model)
                if self.settings.provider == "openai" and rates and "cache_write" in rates:
                    measured["estimated_cost_usd"] = usage.estimated_cost_usd(rates)
                run.manifest = {**(run.manifest or {}), "usage": measured}
            _adjust_budget(budget, run, self._charge(status, usage))
        exp_act = status != "completed" and run.kind == "message"
        _close_children(
            self.db,
            run.id,
            error_code or "agent.interrupted",
            self.tenant_id,
            user_id=self.user_id,
            expire_actions=exp_act,
        )
        session.updated_at = now
        meta = {
            "error_code": error_code,
            "kind": run.kind,
            "model_requests": run.model_requests,
            "tool_calls": run.tool_calls,
            "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens,
        }
        dur = int((now - run.created_at).total_seconds() * 1000)
        TelemetryService(self.db).record_event(
            "agent.run.finished",
            category="agent",
            status=status,
            object_type="agent_run",
            object_id=run.id,
            correlation_id=self.context.correlation_id,
            duration_ms=dur,
            metadata=meta,
            commit=False,
        )
        self.db.flush()
        auth_ev = [
            i
            for i in ev_kinds.normalize(run.evidence or [])
            if ev_kinds.authorized(self.db, self.context, i)
        ]
        srcs = ev_kinds.links(self.db, auth_ev, self.context)
        return {
            "run_id": run.id,
            "status": status,
            "error_code": error_code,
            "message_id": msg_id,
            "version": session.version,
            "sources": srcs,
        }

    def _charge(self, status: str, usage: AgentUsage) -> int:
        """Tokens to keep charged when a run ends.

        Completed runs pay what the provider reported. A run that stopped early
        may have one request in flight whose usage was never reported (the
        provider bills it even when stopped), so it pays its reported usage plus
        one request. Only a run that never reached the model pays nothing.

        Neither is capped at the reservation: reported usage can exceed it (a
        response larger than the per-request limits), and the budget must record
        what was actually spent. ``finalize`` adds any excess to the budget row.
        """
        if not usage.requests and not usage.attempted:
            return 0
        if status == "completed" or not usage.attempted:
            # Completed, or refused before a further request was sent: every
            # request made was reported.
            return usage.total_tokens
        one_request = self.settings.input_tokens + self.settings.output_tokens
        return usage.total_tokens + one_request

    def _get_run(
        self, session_id: str, run_id: str, *, lock: bool = False, check_user: bool = False
    ) -> Run:
        self.owned(session_id)
        return self._one(
            Run,
            "That reply is unavailable.",
            lock=lock,
            by_user=check_user,
            id=run_id,
            session_id=session_id,
        )

    def run_status(self, session_id: str, run_id: str) -> dict[str, Any]:
        r = self._get_run(session_id, run_id)
        return {"id": r.id, "status": r.status, "error_code": r.error_code}

    def run_reply(self, session_id: str, run_id: str) -> dict[str, Any]:
        run = self._get_run(session_id, run_id)
        text, sources, actions = "", [], []
        if run.status == "completed" and self._run_permitted(run):
            mq = self.db.query(Msg).filter(
                Msg.run_id == run.id, Msg.role == "assistant", Msg.content.is_not(None)
            )
            msg = mq.order_by(Msg.sequence.desc()).first()
            text, sources = (
                (msg.content if msg is not None else ""),
                self._links(run.evidence or []),
            )
            aq = self._q(Act, session_id=run.session_id, run_id=run.id, status="pending")
            pending = (
                aq.filter(Act.expires_at > datetime.utcnow()).order_by(Act.created_at, Act.id).all()
            )
            actions = [self.action_view(r) for r in pending]
        return {
            "id": run.id,
            "status": run.status,
            "error_code": run.error_code,
            "text": text,
            "sources": sources,
            "actions": actions,
        }

    def set_feedback(
        self, session_id: str, run_id: str, rating: str, comment: str | None
    ) -> dict[str, Any]:
        run = self._get_run(session_id, run_id, check_user=True)
        if run.status != "completed" or run.kind != "message":
            raise ResourceNotFoundError("That answer is unavailable.")
        run.feedback, run.feedback_at = rating, datetime.utcnow()
        run.feedback_comment = (comment or "").strip()[:500] or None
        self.db.flush()
        return {"run_id": run.id, "feedback": run.feedback}

    def cancel(self, session_id: str, run_id: str) -> dict[str, Any]:
        run = self._get_run(session_id, run_id, lock=True)
        if run.status == "running":
            run.cancel_requested = True
        return {"id": run.id, "status": run.status, "cancel_requested": run.cancel_requested}

    # Actions -----------------------------------------------------------------

    def peek_action(self, action_id: str) -> Act:
        return self._one(Act, "That confirmation is unavailable.", id=action_id)

    def claim_action(self, action_id: str) -> Act:
        act, now = (
            self._one(Act, "That confirmation is unavailable.", lock=True, id=action_id),
            datetime.utcnow(),
        )
        if act.status == "pending" and act.expires_at <= now:
            act.status, act.payload = "expired", None
            self.db.flush()
        if act.status != "pending" or act.payload is None:
            _deny(
                f"action_{act.status}",
                "This proposal is no longer pending. Ask the assistant to prepare it again.",
            )
        act.status, act.confirmed_at = "executing", now
        self.db.flush()
        return act

    def settle_action(
        self, action_id: str, *, ok: bool, outcome: dict[str, Any] | None, error_code: str | None
    ) -> Act:
        act = self._one(Act, "That confirmation is unavailable.", lock=True, id=action_id)
        act.status, act.outcome, act.error_code = (
            ("executed" if ok else "failed"),
            outcome,
            error_code,
        )
        act.executed_at, act.payload = datetime.utcnow(), None
        self.db.flush()
        return act


def interrupted_charge(run: Run, settings: AgentSettings) -> int:
    if not run.reserved_tokens:
        return 0
    lim = (run.manifest or {}).get("limits") or {}
    one = int(lim.get("input_tokens") or settings.input_tokens) + int(
        lim.get("output_tokens") or settings.output_tokens
    )
    return (run.input_tokens or 0) + (run.output_tokens or 0) + one


def interrupt_expired_runs(
    session: Session, settings: AgentSettings, now: datetime, *, tenant_id: int | None = None
) -> int:
    q = session.query(Run.tenant_id).filter(Run.status == "running", Run.lease_expires_at <= now)
    if tenant_id is not None:
        q = q.filter(Run.tenant_id == tenant_id)
    count = 0
    for (tenant,) in q.distinct().order_by(Run.tenant_id):
        session.execute(
            update(Budget).where(Budget.tenant_id == tenant).values(version=Budget.version + 1)
        )
        budget = session.query(Budget).filter_by(tenant_id=tenant).populate_existing().first()
        eq = session.query(Run).filter(
            Run.tenant_id == tenant, Run.status == "running", Run.lease_expires_at <= now
        )
        expired = eq.with_for_update().all()
        for run in expired:
            run.status, run.error_code, run.completed_at = "interrupted", "agent.interrupted", now
            run.fence += 1
            _close_children(session, run.id, "agent.interrupted", tenant)
            _adjust_budget(budget, run, interrupted_charge(run, settings))
        count += len(expired)
    return count


def expire_stranded_actions(session: Session, now: datetime, *, tenant_id: int | None = None):
    q = session.query(Act).filter(
        Act.status == "executing", Act.confirmed_at <= now - timedelta(minutes=15)
    )
    if tenant_id is not None:
        q = q.filter(Act.tenant_id == tenant_id)
    return q.update(
        {"status": "failed", "error_code": "agent.action_outcome_unknown"},
        synchronize_session=False,
    )


def _drain(session: Session, fetch_q, children, parent) -> int:
    deleted = 0
    for _ in range(PURGE_MAX_BATCHES):
        if not (ids := [row_id for (row_id,) in fetch_q.limit(PURGE_BATCH)]):
            break
        for model, col in children:
            session.query(model).filter(col.in_(ids)).delete(synchronize_session=False)
        deleted += (
            session.query(parent).filter(parent.id.in_(ids)).delete(synchronize_session=False)
        )
    return deleted


def purge_agent_data(session: Session, settings: AgentSettings, now: datetime | None = None):
    """Retention: interrupt stale runs, expire proposals, erase old content.

    Every step touches only rows that still hold something to remove, so a
    sweep of an already-clean database writes nothing. Deletes run in batches
    of ``PURGE_BATCH`` ids, at most ``PURGE_MAX_BATCHES`` per call; a backlog
    drains over successive scheduled cleanups.

    The lock order is conversations, then actions or the budget, then runs:
    titles are erased before any action is touched (confirming locks the
    conversation, then the action), and stale runs are interrupted last
    (interrupting locks the budget row). Empty conversations, deleted after
    their actions, hold no runs, so no confirmation can be waiting on them.
    """
    now = now or datetime.utcnow()
    cut, mcut = (
        now - timedelta(days=settings.content_days),
        now - timedelta(days=settings.metadata_days),
    )

    def upd(q, vals):
        return q.update(vals, synchronize_session=False)

    # Conversation rows first: confirming an action locks its conversation and
    # then the action, so writing actions before titles could deadlock.
    titles = upd(
        session.query(Sess).filter(
            Sess.title.is_not(None), func.coalesce(Sess.title_set_at, Sess.created_at) < cut
        ),
        {"title": None, "title_set_at": None},
    )
    exp_act = upd(
        session.query(Act).filter(Act.status == "pending", Act.expires_at <= now),
        {"status": "expired", "payload": None},
    )
    old = session.query(Run.id).filter(
        Run.created_at < cut, Run.status != "running", Run.request_digest.is_not(None)
    )
    erased = upd(
        session.query(Msg).filter(Msg.run_id.in_(old), Msg.content.is_not(None)), {"content": None}
    )
    upd(
        session.query(Act).filter(Act.run_id.in_(old)),
        {"payload": null(), "summary": null(), "outcome": null()},
    )
    blank = {
        "page_context": null(),
        "evidence": null(),
        "native_history": null(),
        "request_digest": None,
        "feedback_comment": None,
    }
    runs_erased = upd(session.query(Run).filter(Run.id.in_(old)), blank)
    old_rq = (
        session.query(Run.id)
        .filter(Run.created_at < mcut, Run.status != "running")
        .order_by(Run.created_at)
    )
    del_runs = _drain(
        session, old_rq, ((Msg, Msg.run_id), (Tool, Tool.run_id), (Act, Act.run_id)), Run
    )
    old_sq = session.query(Sess.id).filter(
        Sess.updated_at < mcut, ~Sess.id.in_(session.query(Run.session_id))
    )
    del_sess = _drain(session, old_sq, ((Act, Act.session_id),), Sess)
    stale = interrupt_expired_runs(session, settings, now)
    expire_stranded_actions(session, now)
    session.flush()
    return {
        "runs_interrupted": stale,
        "actions_expired": exp_act,
        "messages_erased": erased,
        "runs_erased": runs_erased,
        "titles_erased": titles,
        "runs_deleted": del_runs,
        "sessions_deleted": del_sess,
    }
