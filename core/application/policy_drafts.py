"""Source-neutral policy draft application use case (Milestone 14).

The application command ``ApplyPolicyDraft`` is the authority for turning a
``CanonicalPolicyDraft`` into a flushed (never committed) operational projection
plus an immutable ``PolicyRevision`` inside the caller's transaction. It does
not import extraction, providers, or Gemini. Projection persistence is delegated
to a source-specific callback/port supplied by the caller.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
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
    """

    draft: CanonicalPolicyDraft
    target: ApplyPolicyDraftTarget
    effective_at: datetime | None = None


class PolicyDraftApplicationService:
    """Apply one source-neutral draft through a projection callback."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def apply(
        self,
        command: ApplyPolicyDraftCommand,
        projection_callback: CanonicalProjectionCallback,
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

        def _persist_projection() -> CanonicalProjectionResult:
            return projection_callback(canonical_projection)

        return CanonicalPolicyWriter(self.session, actor=self.actor).write(
            command.draft,
            _persist_projection,
            policy_term_id=int(command.target.policy_term_id),
            existing_policy=existing_policy,
            effective_at=command.effective_at,
        )


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0
