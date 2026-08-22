"""Application service for immutable canonical policy revisions.

Milestone 3 foundation: deterministic, tenant-scoped creation and reading of
``policy_revisions``. Current operational write authority remains the existing
mutable ``Policy`` persistence; this service is not wired into production
writes. The service performs no provider calls and never commits or rolls back
the transaction; the caller's ``UnitOfWork`` owns commit/rollback.
"""

from __future__ import annotations

import json
from datetime import datetime
from types import MappingProxyType
from typing import Any, Mapping

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.application.dto.policy_revisions import PolicyRevisionDetail
from core.application.errors import (
    ApplicationValidationError,
    CanonicalNoOpError,
    ConflictError,
    FieldError,
    ResourceNotFoundError,
)
from core.canonical_policy import (
    CanonicalPolicySnapshot,
    canonical_snapshot_hash,
    canonical_snapshot_json,
)
from core.audit import AuditActor
from core.database import PolicyRevision, PolicyTerm


_REVISION_NUMBER_CONSTRAINT = "uq_policy_revisions_revision_number"


def _is_revision_number_conflict(exc: IntegrityError) -> bool:
    """Return True only for the expected revision-number unique violation.

    PostgreSQL exposes the violated constraint on the DBAPI diagnostic;
    SQLite reports only the involved columns. Any other integrity failure
    (for example an actor foreign-key mismatch) must not be misreported as a
    revision-number conflict.
    """

    constraint_name = getattr(
        getattr(exc.orig, "diag", None), "constraint_name", None
    )
    if constraint_name:
        return _REVISION_NUMBER_CONSTRAINT in str(constraint_name)
    message = str(exc.orig or "").lower()
    return (
        "unique constraint failed" in message
        and "policy_revisions.revision_number" in message
    )


def _frozen_snapshot(value: Any) -> Any:
    """Return a deeply immutable, detached copy of a stored snapshot."""

    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): _frozen_snapshot(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(_frozen_snapshot(item) for item in value)
    return value


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    """Serialize a stored canonical snapshot mapping to canonical bytes."""

    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _detail_from_row(row: PolicyRevision) -> PolicyRevisionDetail:
    raw_snapshot = row.canonical_snapshot
    detached = json.loads(json.dumps(raw_snapshot)) if isinstance(raw_snapshot, dict) else {}
    return PolicyRevisionDetail(
        id=int(row.id),
        tenant_id=int(row.tenant_id),
        policy_term_id=int(row.policy_term_id),
        revision_number=int(row.revision_number),
        previous_revision_id=(
            int(row.previous_revision_id)
            if row.previous_revision_id is not None
            else None
        ),
        snapshot_schema_version=str(row.snapshot_schema_version or ""),
        canonical_snapshot=_frozen_snapshot(detached),
        content_hash=str(row.content_hash or ""),
        change_kind=str(row.change_kind or ""),
        effective_at=row.effective_at,
        recorded_at=row.recorded_at,
        source_kind=str(row.source_kind or ""),
        source_system=row.source_system,
        source_occurred_at=row.source_occurred_at,
        actor_user_id=row.actor_user_id,
        source_correlation_id=row.source_correlation_id,
    )


class PolicyRevisionService:
    """Create and read immutable policy revisions inside one transaction."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def create_revision(
        self,
        *,
        tenant_id: int,
        policy_term_id: int,
        snapshot: CanonicalPolicySnapshot,
        change_kind: str,
        effective_at: datetime | None = None,
        previous_revision_id: int | None = None,
    ) -> PolicyRevisionDetail:
        """Append one revision for a term, rejecting canonical no-ops.

        The matching tenant-scoped ``PolicyTerm`` row is locked so concurrent
        writers serialize on revision numbering; the unique
        ``(tenant_id, policy_term_id, revision_number)`` constraint remains the
        final database guard. A canonically identical latest revision with the
        same supported snapshot schema version raises
        :class:`CanonicalNoOpError` without inserting anything. Actor
        attribution is taken only from the trusted service actor.
        """

        if not isinstance(snapshot, CanonicalPolicySnapshot):
            raise ApplicationValidationError(
                "snapshot must be a CanonicalPolicySnapshot"
            )
        resolved_tenant = int(tenant_id)
        if resolved_tenant < 1:
            raise ApplicationValidationError("tenant_id must be a positive integer")
        if snapshot.tenant_id != resolved_tenant:
            raise ApplicationValidationError(
                "snapshot tenant does not match the requested tenant"
            )
        resolved_change_kind = (change_kind or "").strip()
        if not resolved_change_kind:
            raise ApplicationValidationError("change_kind must not be empty")

        # Locking the tenant-scoped term serializes numbering per term.
        # FOR UPDATE is ignored by SQLite; the unique revision-number
        # constraint is the SQLite-side guard.
        term = (
            self.session.query(PolicyTerm)
            .filter(
                PolicyTerm.id == policy_term_id,
                PolicyTerm.tenant_id == resolved_tenant,
            )
            .with_for_update()
            .one_or_none()
        )
        if term is None:
            raise ResourceNotFoundError(
                "policy term not found",
                field_errors=[
                    FieldError(field="policy_term_id", message="not found")
                ],
            )

        # Actor attribution comes only from the trusted service actor. A
        # snapshot that claims a different actor is rejected instead of being
        # persisted, so callers cannot forge another user's attribution.
        trusted_actor_id = self.actor.user_id if self.actor is not None else None
        snapshot_actor_id = snapshot.source.actor_user_id
        if (
            snapshot_actor_id is not None
            and snapshot_actor_id != trusted_actor_id
        ):
            raise ApplicationValidationError(
                "snapshot source actor does not match the authenticated "
                "service actor"
            )

        content_text = canonical_snapshot_json(snapshot)
        content_bytes = content_text.encode("utf-8")
        content_hash = canonical_snapshot_hash(snapshot)

        latest = (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.tenant_id == resolved_tenant,
                PolicyRevision.policy_term_id == policy_term_id,
            )
            .order_by(PolicyRevision.revision_number.desc())
            .first()
        )

        if latest is not None and str(latest.content_hash) == content_hash:
            # Hash is only an accelerator; canonical bytes remain authority.
            # Matching is_canonical_noop also requires the same supported
            # snapshot schema version before content may be called a no-op.
            same_schema_version = (
                str(latest.snapshot_schema_version or "") == snapshot.version
            )
            if same_schema_version and (
                _canonical_bytes(latest.canonical_snapshot or {})
                == content_bytes
            ):
                raise CanonicalNoOpError(
                    "identical canonical content already recorded as the "
                    "latest revision"
                )
            if same_schema_version:
                raise ConflictError(
                    "canonical content hash collides with the latest revision"
                )

        if previous_revision_id is not None:
            # Only the current latest revision of this same tenant and term is
            # an acceptable explicit predecessor.
            if latest is None or int(previous_revision_id) != int(latest.id):
                raise ConflictError(
                    "previous_revision_id must reference the latest revision "
                    "of the same tenant and policy term"
                )

        revision = PolicyRevision(
            tenant_id=resolved_tenant,
            policy_term_id=policy_term_id,
            revision_number=(latest.revision_number + 1) if latest else 1,
            previous_revision_id=latest.id if latest else None,
            snapshot_schema_version=snapshot.version,
            canonical_snapshot=json.loads(content_text),
            content_hash=content_hash,
            change_kind=resolved_change_kind,
            effective_at=effective_at,
            recorded_at=datetime.utcnow(),
            source_kind=snapshot.source.source_kind,
            source_system=snapshot.source.source_system,
            source_occurred_at=snapshot.source.occurred_at,
            actor_user_id=trusted_actor_id,
            source_correlation_id=snapshot.source.correlation_id,
        )
        self.session.add(revision)
        try:
            self.session.flush()
        except IntegrityError as exc:
            if not _is_revision_number_conflict(exc):
                raise
            # Concurrent writer won the unique revision-number race.
            raise ConflictError(
                "policy revision conflicts with an existing revision number"
            ) from exc
        return _detail_from_row(revision)

    def get_revision(
        self,
        *,
        tenant_id: int,
        revision_id: int,
    ) -> PolicyRevisionDetail | None:
        """Return one revision scoped to the tenant, or None when absent."""

        row = (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.id == revision_id,
                PolicyRevision.tenant_id == int(tenant_id),
            )
            .one_or_none()
        )
        return None if row is None else _detail_from_row(row)

    def list_revisions(
        self,
        *,
        tenant_id: int,
        policy_term_id: int,
    ) -> tuple[PolicyRevisionDetail, ...]:
        """Return all revisions of one tenant-scoped term in order."""

        rows = (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.tenant_id == int(tenant_id),
                PolicyRevision.policy_term_id == policy_term_id,
            )
            .order_by(PolicyRevision.revision_number.asc())
            .all()
        )
        return tuple(_detail_from_row(row) for row in rows)
