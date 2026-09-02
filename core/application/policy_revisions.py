"""Application service for immutable canonical policy revisions (Milestone 15).

Milestone 3 foundation: deterministic, tenant-scoped creation and reading of
``policy_revisions``. Milestone 15 uses this service for canonical v1 history
writes and reads while the mutable ``Policy`` remains the operational projection.
The service performs no provider calls and never commits or rolls back the
transaction; the caller's ``UnitOfWork`` owns commit/rollback.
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
from core.database import (
    Document,
    DocumentLink,
    ExtractionRun,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
)


_REVISION_NUMBER_CONSTRAINT = "uq_policy_revisions_revision_number"

# Bounded, deterministic changed-path storage. Rejection (never truncation)
# keeps stored metadata predictable.
_MAX_CHANGED_PATHS = 128
_MAX_PATH_LENGTH = 255
_INITIAL_PATH = "$"
_SCHEMA_ONLY_PATH = "$schema_version"
# Collections and product extensions are compared atomically; there is no
# list-index diffing.
_ATOMIC_CONTENT_SECTIONS = frozenset(
    {
        "vehicles",
        "drivers",
        "coverages",
        "additional_interests",
        "product_extensions",
    }
)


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


def _content_mapping(value: Any) -> Mapping[str, Any]:
    """Return stored snapshot content as a plain mapping."""

    return value if isinstance(value, Mapping) else {}


def _validated_changed_paths(value: Any) -> tuple[str, ...]:
    """Validate persisted change paths before exposing them to callers."""

    if not isinstance(value, (list, tuple)):
        raise ConflictError("revision change metadata has malformed changed paths")
    paths = tuple(value)
    if any(not isinstance(path, str) or not path.strip() for path in paths):
        raise ConflictError("revision change metadata has malformed changed paths")
    if len(set(paths)) != len(paths):
        raise ConflictError("revision change metadata has duplicate changed paths")
    return paths


def _bounded_changed_paths(paths: frozenset[str]) -> tuple[str, ...]:
    """Sort, validate, and freeze derived paths; never truncate."""

    ordered = tuple(sorted(paths))
    if len(ordered) > _MAX_CHANGED_PATHS:
        raise ApplicationValidationError(
            f"derived changed paths exceed {_MAX_CHANGED_PATHS} entries"
        )
    for path in ordered:
        if len(path) > _MAX_PATH_LENGTH:
            raise ApplicationValidationError(
                f"derived changed path exceeds {_MAX_PATH_LENGTH} characters"
            )
    return ordered


def _derive_changed_paths(
    previous_content: Mapping[str, Any] | None,
    new_content: Mapping[str, Any],
) -> tuple[str, ...]:
    """Deterministically derive bounded canonical field paths.

    Scalar mapping sections recurse to stable ``section.field`` paths;
    collections and ``product_extensions`` are atomic section paths. An
    initial revision records ``$``; a structurally identical successor under
    a new schema version records ``$schema_version``. Values are never
    inspected beyond equality, so nothing sensitive is derivable from
    storage.
    """

    if previous_content is None:
        return (_INITIAL_PATH,)
    changed: frozenset[str] = set()
    for key in sorted(set(previous_content) | set(new_content)):
        old_value = previous_content.get(key)
        new_value = new_content.get(key)
        if key in _ATOMIC_CONTENT_SECTIONS:
            if old_value != new_value:
                changed.add(key)
        elif isinstance(new_value, Mapping) and isinstance(old_value, Mapping):
            for leaf in sorted(set(old_value) | set(new_value)):
                if old_value.get(leaf) != new_value.get(leaf):
                    changed.add(f"{key}.{leaf}")
        elif old_value != new_value:
            changed.add(key)
    if not changed:
        # Identical content cannot reach this point as a no-op unless the
        # supported schema version moved; attribute the revision to that.
        return (_SCHEMA_ONLY_PATH,)
    return _bounded_changed_paths(frozenset(changed))


def _detail_from_row(row: PolicyRevision, session: Session) -> PolicyRevisionDetail:
    raw_snapshot = row.canonical_snapshot
    if not isinstance(raw_snapshot, Mapping):
        raise ConflictError(
            f"revision {row.revision_number} has a malformed canonical snapshot"
        )
    detached = json.loads(json.dumps(raw_snapshot))
    changes = (
        session.query(PolicyRevisionChange)
        .filter(
            PolicyRevisionChange.tenant_id == row.tenant_id,
            PolicyRevisionChange.policy_term_id == row.policy_term_id,
            PolicyRevisionChange.to_revision_id == row.id,
        )
        .all()
    )
    if len(changes) != 1:
        detail = "missing its change metadata" if not changes else "has duplicate change metadata"
        raise ConflictError(f"revision {row.revision_number} {detail}")
    change = changes[0]
    changed_paths = _validated_changed_paths(change.changed_paths)
    stored_summary = change.change_summary_json
    change_summary = _frozen_snapshot(
        stored_summary if isinstance(stored_summary, Mapping) else {}
    )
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
        source_document_id=(
            int(row.source_document_id)
            if row.source_document_id is not None
            else None
        ),
        source_extraction_run_id=(
            int(row.source_extraction_run_id)
            if row.source_extraction_run_id is not None
            else None
        ),
        changed_paths=changed_paths,
        change_summary=change_summary,
    )


class PolicyRevisionService:
    """Create and read immutable policy revisions inside one transaction."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def _resolve_source_references(
        self,
        *,
        tenant_id: int,
        policy_term_id: int,
        source: Any,
    ) -> tuple[int | None, int | None]:
        """Validate and resolve declared source document / run references.

        Ownership is proven only from existing tenant-scoped rows: a missing
        or cross-tenant document/run is indistinguishable from absent. The
        resolved document must belong to the target policy term, a declared
        document must agree exactly with the referenced run's document, any
        claimed content hash must match both stored hashes, and a resolved
        run/document pair must carry complete, equal stored hashes before it
        can become provenance. Nothing is created or relinked here; sources
        must already exist.
        """

        document_id = source.document_id
        extraction_run_id = source.extraction_run_id
        if document_id is None and extraction_run_id is None:
            return None, None

        run: ExtractionRun | None = None
        if extraction_run_id is not None:
            run = (
                self.session.query(ExtractionRun)
                .filter(
                    ExtractionRun.id == extraction_run_id,
                    ExtractionRun.tenant_id == tenant_id,
                )
                .one_or_none()
            )
            if run is None:
                raise ResourceNotFoundError(
                    "source extraction run not found",
                    field_errors=[
                        FieldError(
                            field="source.extraction_run_id", message="not found"
                        )
                    ],
                )
            if run.document_id is None:
                raise ApplicationValidationError(
                    "source extraction run has no linked document"
                )
            if document_id is None:
                document_id = int(run.document_id)
            elif int(document_id) != int(run.document_id):
                raise ApplicationValidationError(
                    "declared source document does not match the extraction "
                    "run's linked document"
                )

        document = (
            self.session.query(Document)
            .filter(
                Document.id == int(document_id),
                Document.tenant_id == tenant_id,
            )
            .one_or_none()
        )
        if document is None:
            raise ResourceNotFoundError(
                "source document not found",
                field_errors=[
                    FieldError(field="source.document_id", message="not found")
                ],
            )
        if (
            document.policy_term_id is None
            or int(document.policy_term_id) != int(policy_term_id)
        ):
            raise ApplicationValidationError(
                "source document does not belong to the target policy term"
            )

        claimed_hash = (
            str(source.source_document_sha256).lower()
            if source.source_document_sha256 is not None
            else None
        )
        stored_document_hash = str(document.sha256 or "").lower()
        if claimed_hash is not None and claimed_hash != stored_document_hash:
            raise ApplicationValidationError(
                "declared source document hash does not match the stored "
                "document"
            )
        if run is not None:
            stored_run_hash = str(run.document_sha256 or "").lower()
            if claimed_hash is not None and claimed_hash != stored_run_hash:
                raise ApplicationValidationError(
                    "declared source document hash does not match the "
                    "extraction run"
                )
            # A resolved run/document pair must carry complete, agreeing
            # stored hashes. An empty stored hash is missing data, not
            # agreement, and cannot become trusted provenance.
            if not stored_run_hash or not stored_document_hash:
                raise ApplicationValidationError(
                    "source extraction run and document must both record a "
                    "non-empty document hash"
                )
            if stored_run_hash != stored_document_hash:
                raise ApplicationValidationError(
                    "extraction run hash does not match the stored document"
                )
        return int(document_id), (
            int(extraction_run_id) if extraction_run_id is not None else None
        )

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
        # Source provenance resolves only after canonical no-op/conflict
        # handling so existing no-op behavior stays unchanged; invalid
        # references are still rejected before any row is inserted.
        resolved_document_id, resolved_run_id = self._resolve_source_references(
            tenant_id=resolved_tenant,
            policy_term_id=policy_term_id,
            source=snapshot.source,
        )
        new_content = json.loads(content_text)
        previous_content = (
            _content_mapping(latest.canonical_snapshot) if latest else None
        )
        changed_paths = _derive_changed_paths(previous_content, new_content)
        change_summary = {
            "initial": latest is None,
            "changed_path_count": len(changed_paths),
        }
        revision.source_document_id = resolved_document_id
        revision.source_extraction_run_id = resolved_run_id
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

        # Every successfully created revision records exactly one bounded
        # predecessor-change row (revision 1 stores a null predecessor), plus
        # one source document link when a source document was resolved.
        self.session.add(
            PolicyRevisionChange(
                tenant_id=resolved_tenant,
                policy_term_id=policy_term_id,
                from_revision_id=latest.id if latest else None,
                to_revision_id=revision.id,
                changed_paths=list(changed_paths),
                change_summary_json=change_summary,
            )
        )
        if resolved_document_id is not None:
            self.session.add(
                DocumentLink(
                    tenant_id=resolved_tenant,
                    document_id=resolved_document_id,
                    policy_revision_id=revision.id,
                    link_role="source",
                )
            )
        self.session.flush()
        return _detail_from_row(revision, self.session)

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
        return None if row is None else _detail_from_row(row, self.session)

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
        return tuple(_detail_from_row(row, self.session) for row in rows)
