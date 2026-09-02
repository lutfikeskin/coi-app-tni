"""Source-neutral policy draft application use case (Milestone 15).

The application command ``ApplyPolicyDraft`` is the authority for turning a
``CanonicalPolicyDraft`` into a flushed (never committed) operational projection
plus an immutable ``PolicyRevision`` inside the caller's transaction. It does
not import extraction, providers, or Gemini. Projection persistence is delegated
to a source-specific callback/port supplied by the caller.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor
from core.application.canonical_policy_writer import (
    CanonicalPolicyWriter,
    CanonicalProjectionResult,
)
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
)
from core.canonical_policy import (
    CanonicalPolicyDraft,
    snapshot_from_draft,
    snapshot_to_policy_projection,
)
from core.database import Policy

CanonicalProjectionCallback = Callable[[Mapping[str, Any]], CanonicalProjectionResult]


@contextmanager
def write_savepoint(session: Session):
    """Yield a rollbackable savepoint, including SQLite's explicit BEGIN."""

    connection = session.connection()
    raw_connection = getattr(connection, "connection", None)
    if (
        connection.dialect.name == "sqlite"
        and raw_connection is not None
        and not bool(getattr(raw_connection, "in_transaction", False))
    ):
        # Python's sqlite3 legacy transaction mode does not begin a real
        # transaction for SELECTs or SAVEPOINT alone. Start it explicitly so
        # releasing this savepoint cannot commit a failed caller-owned write.
        connection.exec_driver_sql("BEGIN")
    with session.begin_nested():
        yield


@dataclass(frozen=True)
class ApplyPolicyDraftTarget:
    """Explicit write target for a canonical policy draft.

    The term is the authoritative tenant-scoped identity. The optional
    ``existing_policy_id`` selects an update; its absence selects issuance.
    """

    policy_term_id: int
    existing_policy_id: int | None = None


@dataclass(frozen=True)
class ApplyPolicyDraftCommand:
    """Public input for a source-neutral policy write.

    ``source_kind`` and provenance are carried by ``draft.source``.
    ``actor`` is a trusted service dependency, not command JSON.
    ``effective_at`` is a distinct effective timestamp forwarded to the revision.
    ``change_kind`` is an optional explicit revision change kind.
    """

    draft: CanonicalPolicyDraft
    target: ApplyPolicyDraftTarget
    effective_at: datetime | None = None
    change_kind: str | None = None


class PolicyDraftApplicationService:
    """Apply one source-neutral draft through a projection callback."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def apply(
        self,
        command: ApplyPolicyDraftCommand,
        projection_callback: CanonicalProjectionCallback,
        *,
        no_op_callback: Callable[[], CanonicalProjectionResult] | None = None,
    ) -> CanonicalProjectionResult:
        """Lock the target term, persist the projection, then append a revision.

        ``projection_callback`` receives the canonical projection derived from
        ``command.draft`` and must flush the operational ``Policy`` (and an
        optional document) without committing. It returns a
        ``CanonicalProjectionResult`` with the persisted ``Policy`` and document.
        """

        if not isinstance(command.draft, CanonicalPolicyDraft):
            raise ApplicationValidationError("draft must be a CanonicalPolicyDraft")
        if not isinstance(command.target, ApplyPolicyDraftTarget):
            raise ApplicationValidationError("target must be an ApplyPolicyDraftTarget")
        if not _positive_int(command.target.policy_term_id):
            raise ApplicationValidationError("policy_term_id must be a positive integer")

        # Trusted actor attribution is a service boundary, not a draft field.
        # Reject forged source actors before any projection work.
        trusted_actor_id = self.actor.user_id if self.actor is not None else None
        draft_actor_id = command.draft.source.actor_user_id
        if draft_actor_id is not None and draft_actor_id != trusted_actor_id:
            raise ApplicationValidationError(
                "draft source actor does not match the authenticated service actor"
            )

        existing_policy: Policy | None = None
        if command.target.existing_policy_id is not None:
            if not _positive_int(command.target.existing_policy_id):
                raise ApplicationValidationError(
                    "existing_policy_id must be a positive integer"
                )
            existing_policy = self.session.get(Policy, command.target.existing_policy_id)
            if existing_policy is None:
                raise ResourceNotFoundError(
                    "existing policy not found",
                    field_errors=[
                        FieldError(field="existing_policy_id", message="not found")
                    ],
                )

        canonical_projection = snapshot_to_policy_projection(
            snapshot_from_draft(command.draft)
        )

        def _persist_projection(
            _canonical_projection: Mapping[str, Any],
        ) -> CanonicalProjectionResult:
            return projection_callback(_canonical_projection)

        # Keep all projection/revision work inside a savepoint. The caller
        # still owns the surrounding transaction and commit, but a failed
        # callback or late equivalence/revision error cannot be committed by a
        # caller using ``commit=False``.
        with write_savepoint(self.session):
            return CanonicalPolicyWriter(self.session, actor=self.actor).write(
                command.draft,
                _persist_projection,
                policy_term_id=int(command.target.policy_term_id),
                existing_policy=existing_policy,
                effective_at=command.effective_at,
                change_kind=command.change_kind,
                no_op_callback=no_op_callback,
            )


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0
