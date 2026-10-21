"""Owner-scoped agent persistence in short transactions. Callers commit.

Admission serializes on the tenant's ``agent_budgets`` row, so the concurrency
cap, rate limit and daily token reservation hold across every web process.
Partial unique indexes additionally allow one running run per session and per
user. Every write from a running turn carries the run's ``fence``; a process
whose lease expired cannot write or finalize.

Row locks are always taken in the same order: the conversation
(``agent_sessions``), then the budget, then runs. Admission, finalization and
the retention sweep follow it, so they cannot deadlock one another.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, null, or_, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from core import business_time
from core.agent_models import (
    AgentAction,
    AgentBudget,
    AgentMessage,
    AgentRun,
    AgentSession,
    AgentToolCall,
)
from core.application.agent import evidence as evidence_kinds
from core.application.agent.access import require_agent_access
from core.application.agent.contracts import AgentUsage, PreparedAction
from core.application.agent.settings import AgentSettings
from core.application.context import RequestContext
from core.application.errors import (
    ApplicationValidationError,
    ConflictError,
    ResourceNotFoundError,
)
from core.database import Policy
from core.telemetry import TelemetryService

LEASE_SECONDS = 30
ACTIONS_PER_MINUTE = 10
_SAFE_LABEL = re.compile(r"[^A-Za-z0-9 ./-]")
MAX_SESSIONS_PER_USER = 100
LOADED_RUNS = 40
# PostgreSQL: an admission that waits longer than this for a row lock answers
# "busy" instead of queueing behind another transaction.
ADMISSION_LOCK_TIMEOUT_MS = 2000
# SQLSTATEs for lock_timeout (lock_not_available) and deadlock_detected.
_LOCK_WAIT_FAILURES = frozenset({"55P03", "40P01"})


def _busy() -> ConflictError:
    return ConflictError("The assistant is busy. Try again.", error_code="agent.busy")


def _lock_wait_failed(exc: DBAPIError) -> bool:
    orig = exc.orig
    code = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    return code in _LOCK_WAIT_FAILURES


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
        payload = {
            "message": self.message,
            "kind": self.kind,
            "action_id": self.action_id,
            "page": [self.page_context.resource_type, self.page_context.resource_id],
            "protocol": 1,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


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


def title_from_message(message: str) -> str:
    cleaned = " ".join(message.split())
    if len(cleaned) <= 64:
        return cleaned
    shortened = cleaned[:61].rsplit(" ", 1)[0]
    return (shortened or cleaned[:61]).rstrip(".,:;!?") + "..."


class AgentStore:
    def __init__(self, session: Session, context: RequestContext, settings: AgentSettings) -> None:
        self.db = session
        self.context = require_agent_access(context)
        self.settings = settings
        self.tenant_id = int(context.tenant_id)
        self.user_id = int(context.user_id)

    # Sessions -------------------------------------------------------------

    def owned(self, session_id: str, *, lock: bool = False) -> AgentSession:
        query = self.db.query(AgentSession).filter_by(
            id=session_id, tenant_id=self.tenant_id, user_id=self.user_id
        )
        if lock:
            query = query.with_for_update()
        row = query.one_or_none()
        if row is None:
            raise ResourceNotFoundError("Conversation is unavailable.")
        return row

    @staticmethod
    def summary(row: AgentSession) -> dict[str, Any]:
        return {
            "id": row.id,
            "version": row.version,
            "status": row.status,
            "title": row.title or "New conversation",
            "updated_at": row.updated_at,
        }

    def create(self, *, model: str, codec: str, channel: str = "web") -> dict[str, Any]:
        self._budget_lock()
        count = (
            self.db.query(func.count(AgentSession.id))
            .filter_by(tenant_id=self.tenant_id, user_id=self.user_id)
            .scalar()
        )
        if int(count or 0) >= MAX_SESSIONS_PER_USER:
            raise ConflictError(
                "Delete an old conversation before starting another.",
                error_code="agent.session_limit",
            )
        row = AgentSession(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            version=1,
            status="active",
            model=model,
            codec=codec,
            channel=channel,
        )
        self.db.add(row)
        self.db.flush()
        return self.summary(row)

    def list(self) -> list[dict[str, Any]]:
        rows = (
            self.db.query(AgentSession)
            .filter_by(tenant_id=self.tenant_id, user_id=self.user_id)
            .order_by(AgentSession.updated_at.desc(), AgentSession.id.desc())
            .limit(MAX_SESSIONS_PER_USER)
            .all()
        )
        return [self.summary(row) for row in rows]

    def rename(self, session_id: str, title: str) -> dict[str, Any]:
        row = self.owned(session_id, lock=True)
        row.title = title
        row.title_set_at = row.updated_at = datetime.utcnow()
        row.version += 1
        self.db.flush()
        return self.summary(row)

    def delete(self, session_id: str) -> None:
        row = self.owned(session_id, lock=True)
        if (
            self.db.query(AgentRun.id).filter_by(session_id=row.id, status="running").first()
            is not None
        ):
            raise ConflictError("Stop the running reply first.", error_code="agent.busy")
        # A confirmed action that is still executing, or whose remote effect may
        # have happened without being recorded, is the only record of what was
        # done; keep it for reconciliation (retention removes it later).
        unresolved = (
            self.db.query(AgentAction.id)
            .filter(
                AgentAction.session_id == row.id,
                AgentAction.tenant_id == self.tenant_id,
                or_(
                    AgentAction.status == "executing",
                    AgentAction.error_code == "agent.action_outcome_unknown",
                ),
            )
            .first()
        )
        if unresolved is not None:
            raise ConflictError(
                "A confirmed action in this conversation is still running or has an unknown "
                "outcome, so the conversation is kept. Check the action in the other system.",
                error_code="agent.action_unresolved",
            )
        # Explicit child deletes: SQLite development databases do not enforce cascades.
        for model in (AgentMessage, AgentToolCall, AgentAction, AgentRun):
            self.db.execute(delete(model).where(model.session_id == row.id))
        self.db.execute(delete(AgentSession).where(AgentSession.id == row.id))

    # Authorization of stored content -------------------------------------

    def _expired(self, run: AgentRun) -> bool:
        return run.created_at < datetime.utcnow() - timedelta(days=self.settings.content_days)

    def _run_permitted(self, run: AgentRun) -> bool:
        if self._expired(run):
            return False
        return all(
            evidence_kinds.authorized(self.db, self.context, item) for item in run.evidence or []
        )

    def load(self, session_id: str) -> dict[str, Any]:
        row = self.owned(session_id)
        now = datetime.utcnow()
        runs = (
            self.db.query(AgentRun)
            .filter_by(session_id=row.id, tenant_id=self.tenant_id)
            .order_by(AgentRun.turn_number.desc())
            .limit(LOADED_RUNS)
            .all()
        )
        runs.reverse()
        allowed = {run.id for run in runs if self._run_permitted(run)}
        messages = (
            self.db.query(AgentMessage)
            .filter(
                AgentMessage.session_id == row.id,
                AgentMessage.run_id.in_(allowed),
                AgentMessage.content.is_not(None),
            )
            .order_by(AgentMessage.sequence)
            .all()
        )
        actions = (
            self.db.query(AgentAction)
            .filter(
                AgentAction.session_id == row.id,
                AgentAction.tenant_id == self.tenant_id,
                AgentAction.user_id == self.user_id,
                AgentAction.run_id.in_(allowed),
            )
            .order_by(AgentAction.created_at)
            .all()
        )
        by_run: dict[str, list[dict[str, Any]]] = {}
        for action in actions:
            if action.status == "pending" and action.expires_at <= now:
                action.status, action.payload = "expired", None
            by_run.setdefault(action.run_id, []).append(self.action_view(action))
        evidence: list[dict[str, Any]] = []
        run_views = []
        for run in runs:
            permitted = run.id in allowed
            run_evidence = evidence_kinds.normalize(run.evidence or []) if permitted else []
            evidence.extend(run_evidence)
            run_views.append(
                {
                    "id": run.id,
                    "turn": run.turn_number,
                    "kind": run.kind,
                    "status": run.status,
                    "error_code": run.error_code,
                    "expired": self._expired(run),
                    "feedback": run.feedback,
                    "withheld": not permitted and not self._expired(run),
                    "sources": evidence_kinds.links(self.db, run_evidence),
                    "actions": by_run.get(run.id, []),
                }
            )
        result = self.summary(row)
        result.update(
            messages=[
                {"run_id": message.run_id, "role": message.role, "text": message.content}
                for message in messages
            ],
            runs=run_views,
            sources=evidence_kinds.links(self.db, evidence_kinds.normalize(evidence)),
            withheld=any(view["withheld"] for view in run_views),
        )
        return result

    @staticmethod
    def action_view(action: AgentAction) -> dict[str, Any]:
        return {
            "id": action.id,
            "type": action.action_type,
            "status": action.status,
            "summary": action.summary if action.status == "pending" else None,
            "expires_at": action.expires_at,
            "outcome": action.outcome,
            "error_code": action.error_code,
        }

    def replay_history(self, row: AgentSession, codec: str) -> list[dict[str, Any]]:
        """Complete prior turns for the model, newest last, within a byte budget."""

        if self.settings.history_turns == 0:
            return []
        runs = (
            self.db.query(AgentRun)
            .filter_by(session_id=row.id, tenant_id=self.tenant_id, kind="message")
            .filter(AgentRun.status == "completed", AgentRun.native_history.is_not(None))
            .order_by(AgentRun.turn_number.desc())
            .limit(self.settings.history_turns)
            .all()
        )
        budget = self.settings.input_tokens * 2  # conservative bytes-per-token bound
        batches: list[list[dict[str, Any]]] = []
        used = 0
        for run in runs:
            if run.codec != codec:
                raise ConflictError(
                    "This conversation was created by an older assistant version. "
                    "Start a new conversation.",
                    error_code="agent.history_incompatible",
                )
            if not self._run_permitted(run):
                raise ConflictError(
                    "This conversation refers to records you can no longer open. "
                    "Start a new conversation.",
                    error_code="agent.history_withheld",
                )
            size = len(json.dumps(run.native_history, ensure_ascii=False).encode("utf-8"))
            if used + size > budget:
                break
            used += size
            batches.append(list(run.native_history))
        batches.reverse()
        return [message for batch in batches for message in batch]

    # Admission -------------------------------------------------------------

    def _budget_lock(self) -> AgentBudget:
        changed = self.db.execute(
            update(AgentBudget)
            .where(AgentBudget.tenant_id == self.tenant_id)
            .values(version=AgentBudget.version + 1)
        ).rowcount
        if not changed:
            try:
                with self.db.begin_nested():
                    self.db.add(
                        AgentBudget(
                            tenant_id=self.tenant_id,
                            day=business_time.today(),
                            charged_tokens=0,
                            version=1,
                        )
                    )
            except IntegrityError as exc:
                raise _busy() from exc
        return (
            self.db.query(AgentBudget).filter_by(tenant_id=self.tenant_id).populate_existing().one()
        )

    def recover(self) -> int:
        """Mark runs whose owner stopped heartbeating as interrupted."""

        now = datetime.utcnow()
        count = interrupt_expired_runs(self.db, self.settings, now, tenant_id=self.tenant_id)
        expire_stranded_actions(self.db, now, tenant_id=self.tenant_id)
        self.db.flush()
        return count

    def resolve_page(self, page: PageContext) -> dict[str, Any] | None:
        if page.resource_type is None and page.resource_id is None:
            return None
        if page.resource_type not in {"policy", "customer"} or page.resource_id is None:
            raise ApplicationValidationError("The page context is not supported.")
        item = {"kind": page.resource_type, "id": page.resource_id}
        if not evidence_kinds.authorized(self.db, self.context, item):
            return None
        # Only identifiers reach the instructions; names are extraction-derived text.
        if page.resource_type == "policy":
            policy = self.db.get(Policy, page.resource_id)
            number = _SAFE_LABEL.sub("", str(policy.policy_number or ""))[:40]
            label = f"policy {number or '#' + str(policy.id)}"
        else:
            label = f"customer #{page.resource_id}"
        return {
            "resource_type": page.resource_type,
            "resource_id": page.resource_id,
            "label": label,
        }

    def _bound_lock_waits(self) -> None:
        if self.db.get_bind().dialect.name == "postgresql":
            self.db.execute(text(f"SET LOCAL lock_timeout = '{ADMISSION_LOCK_TIMEOUT_MS}ms'"))

    def admit(
        self,
        session_id: str,
        command: TurnCommand,
        *,
        codec: str,
        manifest: dict[str, Any],
    ) -> Admission:
        """Admit one turn, or return the run an earlier identical request admitted.

        Everything that concerns only this conversation (idempotency, version,
        page context, history replay and action notes) runs under the
        conversation's row lock alone. The tenant-wide budget lock is taken last,
        for the concurrency, rate and budget checks and the inserts, so one
        user's long history never holds up everyone else's admission. On
        PostgreSQL a lock wait longer than ``ADMISSION_LOCK_TIMEOUT_MS`` (or a
        deadlock) answers ``agent.busy``.
        """

        self._bound_lock_waits()
        try:
            return self._admit(session_id, command, codec=codec, manifest=manifest)
        except DBAPIError as exc:
            if _lock_wait_failed(exc):
                raise _busy() from exc
            raise

    def _admit(
        self,
        session_id: str,
        command: TurnCommand,
        *,
        codec: str,
        manifest: dict[str, Any],
    ) -> Admission:
        row = self.owned(session_id, lock=True)
        digest = command.digest()
        key = hash_key(command.idempotency_key)
        prior = (
            self.db.query(AgentRun).filter_by(session_id=row.id, idempotency_key=key).one_or_none()
        )
        if prior is not None:
            if prior.request_digest != digest:
                raise ConflictError(
                    "This request key was already used for a different message.",
                    error_code="agent.idempotency_conflict",
                )
            return Admission(
                run_id=prior.id,
                session_id=row.id,
                status=prior.status,
                version=row.version,
                duplicate=True,
            )
        if row.status != "active":
            raise ConflictError("This conversation is closed.", error_code="agent.closed")
        # Confirmations do not depend on the transcript version.
        if command.kind == "message" and row.version != command.expected_version:
            raise ConflictError(
                "The conversation changed. Reload it before sending.",
                error_code="agent.stale_version",
            )
        if command.kind == "message" and (row.model != self.settings.model or row.codec != codec):
            raise ConflictError(
                "The assistant was updated. Start a new conversation.",
                error_code="agent.config_changed",
            )
        page = self.resolve_page(command.page_context)
        history = self.replay_history(row, codec) if command.kind == "message" else []
        notes = self.action_notes(row) if command.kind == "message" else ()

        # Tenant-wide checks last: the budget row serializes every admission.
        budget = self._budget_lock()
        self.recover()
        running = self.db.query(AgentRun).filter_by(tenant_id=self.tenant_id, status="running")
        if running.filter_by(user_id=self.user_id).first() is not None:
            raise ConflictError("A reply is already running.", error_code="agent.busy")
        if running.count() >= self.settings.tenant_concurrency:
            raise ConflictError(
                "The assistant is busy. Try again shortly.", error_code="agent.busy"
            )
        now = datetime.utcnow()
        recent = (
            self.db.query(func.count(AgentRun.id))
            .filter(
                AgentRun.tenant_id == self.tenant_id,
                AgentRun.user_id == self.user_id,
                AgentRun.kind == "message",  # confirmations are not messages
                AgentRun.created_at > now - timedelta(minutes=1),
            )
            .scalar()
        )
        if command.kind == "message" and int(recent or 0) >= self.settings.turns_per_minute:
            raise ConflictError("Too many messages. Wait a minute.", error_code="agent.rate_limit")
        confirmations = (
            self.db.query(func.count(AgentRun.id))
            .filter(
                AgentRun.tenant_id == self.tenant_id,
                AgentRun.user_id == self.user_id,
                AgentRun.kind == "action",
                AgentRun.created_at > now - timedelta(minutes=1),
            )
            .scalar()
        )
        if command.kind == "action" and int(confirmations or 0) >= ACTIONS_PER_MINUTE:
            raise ConflictError(
                "Too many confirmations. Wait a minute.", error_code="agent.rate_limit"
            )
        if budget.day != business_time.eastern_date(now):
            budget.day = business_time.eastern_date(now)
            budget.charged_tokens = sum(run.reserved_tokens for run in running.all())
        reservation = self.settings.reservation_tokens if command.kind == "message" else 0
        if reservation and budget.charged_tokens + reservation > self.settings.daily_tokens:
            raise ConflictError(
                "The assistant's daily usage limit was reached.", error_code="agent.daily_limit"
            )
        if reservation and self._user_charged_today(now) + reservation > (
            self.settings.user_daily_limit
        ):
            raise ConflictError(
                "You reached your daily assistant limit. It resets at midnight Eastern time.",
                error_code="agent.user_daily_limit",
            )
        turn_number = (
            self.db.query(func.max(AgentRun.turn_number)).filter_by(session_id=row.id).scalar() or 0
        ) + 1
        row.version += 1
        row.updated_at = now
        if not row.title and command.kind == "message":
            row.title, row.title_set_at = title_from_message(command.message), now
        budget.charged_tokens += reservation
        run = AgentRun(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            session_id=row.id,
            turn_number=turn_number,
            kind=command.kind,
            idempotency_key=key,
            request_digest=digest,
            status="running",
            fence=1,
            lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
            cancel_requested=False,
            page_context=page,
            evidence=[{"kind": page["resource_type"], "id": page["resource_id"]}] if page else [],
            manifest=manifest,
            reserved_tokens=reservation,
            charged_tokens=reservation,
            model_requests=0,
            tool_calls=0,
            created_at=now,
        )
        self.db.add(run)
        self.db.flush()
        self.append_message(run, "user", command.message)
        return Admission(
            run_id=run.id,
            session_id=row.id,
            status="running",
            version=row.version,
            duplicate=False,
            fence=run.fence,
            history=history,
            page=page,
            notes=notes,
            channel=row.channel or "web",
        )

    def _user_charged_today(self, now: datetime) -> int:
        """This user's tokens since midnight Eastern: charged, plus open reservations.

        A running run's ``charged_tokens`` is its reservation until it ends, so
        one sum covers both. Called under the budget lock, which serializes
        admissions; ``ix_agent_runs_user_created`` serves the query.
        """

        since = business_time.start_of_day_utc(business_time.eastern_date(now))
        total = (
            self.db.query(func.coalesce(func.sum(AgentRun.charged_tokens), 0))
            .filter(
                AgentRun.tenant_id == self.tenant_id,
                AgentRun.user_id == self.user_id,
                AgentRun.created_at >= since,
            )
            .scalar()
        )
        return int(total or 0)

    def action_notes(self, row: AgentSession) -> tuple[str, ...]:
        """Outcomes of confirmations since the last message turn, for the model."""

        last_message = (
            self.db.query(func.max(AgentRun.turn_number))
            .filter_by(session_id=row.id, kind="message")
            .scalar()
            or 0
        )
        runs = (
            self.db.query(AgentRun)
            .filter(
                AgentRun.session_id == row.id,
                AgentRun.kind == "action",
                AgentRun.turn_number > last_message,
                AgentRun.status.in_(("completed", "failed")),
            )
            .order_by(AgentRun.turn_number)
            .all()
        )
        notes = []
        for run in runs:
            outcome = (
                self.db.query(AgentMessage.content)
                .filter(AgentMessage.run_id == run.id, AgentMessage.role != "user")
                .order_by(AgentMessage.sequence.desc())
                .limit(1)
                .scalar()
            )
            action_type = (run.manifest or {}).get("action_type", "action")
            state = "succeeded" if run.status == "completed" else "failed"
            notes.append(f"{action_type} {state}: {(outcome or '')[:300]}")
        return tuple(notes)

    # Running turn ----------------------------------------------------------

    def active_run(self, run_id: str, fence: int) -> AgentRun:
        run = (
            self.db.query(AgentRun)
            .filter_by(id=run_id, tenant_id=self.tenant_id, user_id=self.user_id)
            .with_for_update()
            .one_or_none()
        )
        if run is None or run.fence != fence or run.status != "running":
            raise ConflictError("This reply is no longer active.", error_code="agent.interrupted")
        return run

    def heartbeat(self, run_id: str, fence: int) -> None:
        run = self.active_run(run_id, fence)
        if run.cancel_requested:
            raise ConflictError("Stopped.", error_code="agent.cancelled")
        run.lease_expires_at = datetime.utcnow() + timedelta(seconds=LEASE_SECONDS)

    def append_message(self, run: AgentRun, role: str, content: str) -> str:
        sequence = (
            self.db.query(func.max(AgentMessage.sequence))
            .filter_by(session_id=run.session_id)
            .scalar()
            or 0
        ) + 1
        message = AgentMessage(
            tenant_id=self.tenant_id,
            session_id=run.session_id,
            run_id=run.id,
            sequence=sequence,
            role=role,
            content=content,
        )
        self.db.add(message)
        self.db.flush()
        return message.id

    def tool_started(
        self, run_id: str, fence: int, call_id: str, name: str, version: int | None
    ) -> int:
        run = self.active_run(run_id, fence)
        run.tool_calls += 1
        self.db.add(
            AgentToolCall(
                tenant_id=self.tenant_id,
                session_id=run.session_id,
                run_id=run.id,
                call_id=hash_key(f"{run.id}:{call_id}:{run.tool_calls}"),
                tool_name=name,
                tool_version=version,
                status="started",
            )
        )
        self.db.flush()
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
        call = (
            self.db.query(AgentToolCall)
            .filter_by(run_id=run.id, call_id=hash_key(f"{run.id}:{call_id}:{sequence}"))
            .one()
        )
        call.status = "completed" if ok else "failed"
        call.error_code = None if ok else error_code
        call.duration_ms = duration_ms
        if evidence:
            run.evidence = evidence_kinds.normalize([*(run.evidence or []), *evidence])

    def stage_action(
        self, run_id: str, fence: int, action: PreparedAction, target_policy_id: int | None
    ) -> dict[str, Any]:
        run = self.active_run(run_id, fence)
        now = datetime.utcnow()
        # A newer proposal supersedes older pending ones of the same type about the
        # same thing (``scope_keys``); the caller tells the model which it replaced.
        pending = (
            self.db.query(AgentAction)
            .filter_by(
                tenant_id=self.tenant_id,
                user_id=self.user_id,
                session_id=run.session_id,
                action_type=action.action_type,
                status="pending",
            )
            .all()
        )
        replaced = [
            older
            for older in pending
            if action.scope_keys is None
            or all(
                (older.payload or {}).get(key) == action.payload.get(key)
                for key in action.scope_keys
            )
        ]
        for older in replaced:
            older.status, older.payload = "cancelled", None
        row = AgentAction(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            session_id=run.session_id,
            run_id=run.id,
            action_type=action.action_type,
            action_version=1,
            status="pending",
            summary=action.summary,
            payload=action.payload,
            fingerprint=action.fingerprint,
            target_policy_id=target_policy_id,
            expires_at=now + timedelta(seconds=action.expires_in_seconds),
            created_at=now,
        )
        self.db.add(row)
        self.db.flush()
        return {**self.action_view(row), "replaced": [older.id for older in replaced]}

    def _close_tool_calls(self, run_id: str, code: str) -> None:
        self.db.query(AgentToolCall).filter_by(run_id=run_id, status="started").update(
            {"status": "cancelled", "error_code": code}, synchronize_session=False
        )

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
        # Same lock order as admission: conversation, budget, then the run.
        session_id = (
            self.db.query(AgentRun.session_id)
            .filter_by(id=run_id, tenant_id=self.tenant_id, user_id=self.user_id)
            .scalar()
        )
        if session_id is None:
            raise ConflictError("This reply is no longer active.", error_code="agent.interrupted")
        session = self.owned(session_id, lock=True)
        budget = self._budget_lock()
        run = self.active_run(run_id, fence)
        if run.cancel_requested and status != "completed":
            status, error_code = "cancelled", "agent.cancelled"
        now = datetime.utcnow()
        message_id = None
        if status == "completed" and run.kind == "message":
            message_id = self.append_message(run, "assistant", text or "(No answer text.)")
            run.native_history = native_history
            run.codec = codec
        elif run.kind == "action" and text:
            role = "assistant" if status == "completed" else "notice"
            message_id = self.append_message(run, role, text)
        if evidence:
            run.evidence = evidence_kinds.normalize([*(run.evidence or []), *evidence])
        run.status, run.error_code, run.completed_at = status, error_code, now
        run.model_requests = usage.requests
        if usage.known:
            if usage.requests:
                run.input_tokens, run.output_tokens = usage.input_tokens, usage.output_tokens
            charged = self._charge(status, usage)
            # Releases the unused reservation, or adds spend beyond it.
            if budget.day == business_time.eastern_date(run.created_at):
                budget.charged_tokens = max(
                    0, budget.charged_tokens - (run.charged_tokens - charged)
                )
            run.charged_tokens = charged
        self._close_tool_calls(run.id, error_code or "agent.interrupted")
        session.updated_at = now
        TelemetryService(self.db).record_event(
            "agent.run.finished",
            category="agent",
            status=status,
            object_type="agent_run",
            object_id=run.id,
            correlation_id=self.context.correlation_id,
            duration_ms=int((now - run.created_at).total_seconds() * 1000),
            metadata={
                "error_code": error_code,
                "kind": run.kind,
                "model_requests": run.model_requests,
                "tool_calls": run.tool_calls,
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
            },
            commit=False,
        )
        self.db.flush()
        return {
            "run_id": run.id,
            "status": status,
            "error_code": error_code,
            "message_id": message_id,
            "version": session.version,
            "sources": evidence_kinds.links(
                self.db,
                [
                    item
                    for item in evidence_kinds.normalize(run.evidence or [])
                    if evidence_kinds.authorized(self.db, self.context, item)
                ],
            ),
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

    def run_status(self, session_id: str, run_id: str) -> dict[str, Any]:
        self.owned(session_id)
        run = (
            self.db.query(AgentRun)
            .filter_by(id=run_id, session_id=session_id, tenant_id=self.tenant_id)
            .one_or_none()
        )
        if run is None:
            raise ResourceNotFoundError("That reply is unavailable.")
        return {"id": run.id, "status": run.status, "error_code": run.error_code}

    def run_reply(self, session_id: str, run_id: str) -> dict[str, Any]:
        """A finished run's answer and sources, for a channel re-sending a reply it may have lost.

        The text and sources are withheld, as in ``load``, when the run refers
        to records the user can no longer open or its content has expired.
        """

        status = self.run_status(session_id, run_id)
        run = self.db.get(AgentRun, run_id)
        text, sources = "", []
        if run.status == "completed" and self._run_permitted(run):
            message = (
                self.db.query(AgentMessage)
                .filter(
                    AgentMessage.run_id == run.id,
                    AgentMessage.role == "assistant",
                    AgentMessage.content.is_not(None),
                )
                .order_by(AgentMessage.sequence.desc())
                .first()
            )
            text = message.content if message is not None else ""
            sources = evidence_kinds.links(self.db, evidence_kinds.normalize(run.evidence or []))
        return status | {"text": text, "sources": sources}

    def set_feedback(
        self, session_id: str, run_id: str, rating: str, comment: str | None
    ) -> dict[str, Any]:
        self.owned(session_id)
        run = (
            self.db.query(AgentRun)
            .filter_by(
                id=run_id, session_id=session_id, tenant_id=self.tenant_id, user_id=self.user_id
            )
            .one_or_none()
        )
        if run is None or run.status != "completed" or run.kind != "message":
            raise ResourceNotFoundError("That answer is unavailable.")
        run.feedback = rating
        run.feedback_comment = (comment or "").strip()[:500] or None
        run.feedback_at = datetime.utcnow()
        self.db.flush()
        return {"run_id": run.id, "feedback": run.feedback}

    def cancel(self, session_id: str, run_id: str) -> dict[str, Any]:
        self.owned(session_id)
        run = (
            self.db.query(AgentRun)
            .filter_by(id=run_id, session_id=session_id, tenant_id=self.tenant_id)
            .with_for_update()
            .one_or_none()
        )
        if run is None:
            raise ResourceNotFoundError("That reply is unavailable.")
        if run.status == "running":
            run.cancel_requested = True
        return {"id": run.id, "status": run.status, "cancel_requested": run.cancel_requested}

    # Actions ---------------------------------------------------------------

    def peek_action(self, action_id: str) -> AgentAction:
        action = (
            self.db.query(AgentAction)
            .filter_by(id=action_id, tenant_id=self.tenant_id, user_id=self.user_id)
            .one_or_none()
        )
        if action is None:
            raise ResourceNotFoundError("That confirmation is unavailable.")
        return action

    def claim_action(self, action_id: str) -> AgentAction:
        """Lock a pending, unexpired action owned by the caller and mark it executing."""

        action = (
            self.db.query(AgentAction)
            .filter_by(id=action_id, tenant_id=self.tenant_id, user_id=self.user_id)
            .with_for_update()
            .one_or_none()
        )
        if action is None:
            raise ResourceNotFoundError("That confirmation is unavailable.")
        if action.status == "pending" and action.expires_at <= datetime.utcnow():
            action.status, action.payload = "expired", None
            self.db.flush()
        if action.status != "pending" or action.payload is None:
            raise ConflictError(
                "This proposal is no longer pending. Ask the assistant to prepare it again.",
                error_code=f"agent.action_{action.status}",
            )
        action.status = "executing"
        action.confirmed_at = datetime.utcnow()
        self.db.flush()
        return action

    def settle_action(
        self,
        action_id: str,
        *,
        ok: bool,
        outcome: dict[str, Any] | None,
        error_code: str | None,
    ) -> AgentAction:
        action = (
            self.db.query(AgentAction)
            .filter_by(id=action_id, tenant_id=self.tenant_id, user_id=self.user_id)
            .with_for_update()
            .one()
        )
        action.status = "executed" if ok else "failed"
        action.outcome = outcome
        action.error_code = error_code
        action.executed_at = datetime.utcnow()
        action.payload = None
        self.db.flush()
        return action


STRANDED_ACTION_MINUTES = 15


def interrupted_charge(run: AgentRun, settings: AgentSettings) -> int:
    """Tokens an interrupted run keeps: what it recorded plus at most one request.

    Its process died without reporting usage, so one request may have been in
    flight. Not capped at the reservation, as in ``AgentStore._charge``. The
    request size comes from the limits the run was admitted under (its
    manifest), since the recovering process may run with different settings.
    A run that reserved nothing (a confirmation) never called a model.
    """

    if not run.reserved_tokens:
        return 0
    limits = (run.manifest or {}).get("limits") or {}
    one_request = int(limits.get("input_tokens") or settings.input_tokens) + int(
        limits.get("output_tokens") or settings.output_tokens
    )
    recorded = (run.input_tokens or 0) + (run.output_tokens or 0)
    return recorded + one_request


def interrupt_expired_runs(
    session: Session, settings: AgentSettings, now: datetime, *, tenant_id: int | None = None
) -> int:
    """Interrupt runs whose lease expired and release the rest of their reservation.

    Locks the tenant's budget row before its run rows, the order ``admit`` and
    ``finalize`` use, so the refund cannot race a concurrent admission. Callers
    must not lock a conversation row after this (conversations come first).
    """

    tenants = session.query(AgentRun.tenant_id).filter(
        AgentRun.status == "running", AgentRun.lease_expires_at <= now
    )
    if tenant_id is not None:
        tenants = tenants.filter(AgentRun.tenant_id == tenant_id)
    count = 0
    for (tenant,) in tenants.distinct().order_by(AgentRun.tenant_id):
        session.execute(
            update(AgentBudget)
            .where(AgentBudget.tenant_id == tenant)
            .values(version=AgentBudget.version + 1)
        )
        budget = session.query(AgentBudget).filter_by(tenant_id=tenant).populate_existing().first()
        expired = (
            session.query(AgentRun)
            .filter(
                AgentRun.tenant_id == tenant,
                AgentRun.status == "running",
                AgentRun.lease_expires_at <= now,
            )
            .with_for_update()
            .all()
        )
        for run in expired:
            run.status, run.error_code, run.completed_at = "interrupted", "agent.interrupted", now
            run.fence += 1
            session.query(AgentToolCall).filter_by(run_id=run.id, status="started").update(
                {"status": "cancelled", "error_code": "agent.interrupted"},
                synchronize_session=False,
            )
            charged = interrupted_charge(run, settings)
            # Only the day the reservation was booked still holds it.
            if budget is not None and budget.day == business_time.eastern_date(run.created_at):
                budget.charged_tokens = max(
                    0, budget.charged_tokens - (run.charged_tokens - charged)
                )
            run.charged_tokens = charged
        count += len(expired)
    return count


def expire_stranded_actions(session: Session, now: datetime, *, tenant_id: int | None = None):
    """An action still executing long after confirmation lost its process.

    Its effect may or may not have happened, so it is marked failed with an
    unknown outcome rather than retried; the payload stays for reconciliation.
    """

    query = session.query(AgentAction).filter(
        AgentAction.status == "executing",
        AgentAction.confirmed_at <= now - timedelta(minutes=STRANDED_ACTION_MINUTES),
    )
    if tenant_id is not None:
        query = query.filter(AgentAction.tenant_id == tenant_id)
    return query.update(
        {"status": "failed", "error_code": "agent.action_outcome_unknown"},
        synchronize_session=False,
    )


PURGE_BATCH = 500
PURGE_MAX_BATCHES = 20


def _delete_runs(session: Session, run_ids: list[str]) -> int:
    for model in (AgentMessage, AgentToolCall, AgentAction):
        session.query(model).filter(model.run_id.in_(run_ids)).delete(synchronize_session=False)
    return (
        session.query(AgentRun).filter(AgentRun.id.in_(run_ids)).delete(synchronize_session=False)
    )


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
    content_cutoff = now - timedelta(days=settings.content_days)
    # Conversation rows first: confirming an action locks its conversation and
    # then the action, so writing actions before titles could deadlock.
    # Titles are content (usually the first message, or a name the user typed)
    # and expire from the time they were set, whether or not the conversation
    # is still in use. The panel shows "New conversation" for an erased title.
    titles_erased = (
        session.query(AgentSession)
        .filter(
            AgentSession.title.is_not(None),
            func.coalesce(AgentSession.title_set_at, AgentSession.created_at) < content_cutoff,
        )
        .update({"title": None, "title_set_at": None}, synchronize_session=False)
    )
    expired_actions = (
        session.query(AgentAction)
        .filter(AgentAction.status == "pending", AgentAction.expires_at <= now)
        .update({"status": "expired", "payload": None}, synchronize_session=False)
    )
    # request_digest is set on every admitted run and cleared only here, so it
    # marks the runs whose content is still present. JSON columns are set to
    # SQL NULL (not JSON null) so the same check works for them.
    old_runs = session.query(AgentRun.id).filter(
        AgentRun.created_at < content_cutoff,
        AgentRun.status != "running",
        AgentRun.request_digest.is_not(None),
    )
    erased = (
        session.query(AgentMessage)
        .filter(AgentMessage.run_id.in_(old_runs), AgentMessage.content.is_not(None))
        .update({"content": None}, synchronize_session=False)
    )
    session.query(AgentAction).filter(AgentAction.run_id.in_(old_runs)).update(
        {"payload": null(), "summary": null(), "outcome": null()}, synchronize_session=False
    )
    runs_erased = (
        session.query(AgentRun)
        .filter(AgentRun.id.in_(old_runs))
        .update(
            {
                "page_context": null(),
                "evidence": null(),
                "native_history": null(),
                "request_digest": None,
                "feedback_comment": None,
            },
            synchronize_session=False,
        )
    )
    metadata_cutoff = now - timedelta(days=settings.metadata_days)
    deleted_runs = 0
    for _ in range(PURGE_MAX_BATCHES):
        doomed = [
            run_id
            for (run_id,) in session.query(AgentRun.id)
            .filter(AgentRun.created_at < metadata_cutoff, AgentRun.status != "running")
            .order_by(AgentRun.created_at)
            .limit(PURGE_BATCH)
        ]
        if not doomed:
            break
        deleted_runs += _delete_runs(session, doomed)
    sessions_deleted = 0
    for _ in range(PURGE_MAX_BATCHES):
        empty_sessions = [
            session_id
            for (session_id,) in session.query(AgentSession.id)
            .filter(
                AgentSession.updated_at < metadata_cutoff,
                ~AgentSession.id.in_(session.query(AgentRun.session_id)),
            )
            .limit(PURGE_BATCH)
        ]
        if not empty_sessions:
            break
        session.query(AgentAction).filter(AgentAction.session_id.in_(empty_sessions)).delete(
            synchronize_session=False
        )
        sessions_deleted += (
            session.query(AgentSession)
            .filter(AgentSession.id.in_(empty_sessions))
            .delete(synchronize_session=False)
        )
    stale = interrupt_expired_runs(session, settings, now)
    expire_stranded_actions(session, now)
    session.flush()
    return {
        "runs_interrupted": stale,
        "actions_expired": expired_actions,
        "messages_erased": erased,
        "runs_erased": runs_erased,
        "titles_erased": titles_erased,
        "runs_deleted": deleted_runs,
        "sessions_deleted": sessions_deleted,
    }
