"""Milestone 5: idempotent ``Policy`` -> ``PolicyRevision #1`` backfill.

A representation migration only: the current mutable ``Policy`` projection
remains the operational write authority and is never modified. This service
builds canonical snapshots exclusively through
``snapshot_from_policy_projection`` with explicitly loaded child collections,
creates baseline revisions through :class:`PolicyRevisionService`, and treats
every non-empty revision state other than an exact Milestone 5 rerun match as
a hard abort. All-or-nothing semantics: one preflight over every policy, one
transaction with deterministically ordered term locks, one commit, and a full
rollback on any conflict or database failure (no retries).

Output is strictly aggregate counts. Reports never contain identifiers,
policy numbers, VINs, names, addresses, hashes, raw values, or exception
text. Dry-run never inserts or flushes revision rows.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Mapping

from sqlalchemy.orm import Session, selectinload

from core.application.errors import (
    ApplicationError,
    CanonicalNoOpError,
    ConflictError,
)
from core.application.policy_revisions import PolicyRevisionService
from core.canonical_policy import (
    SNAPSHOT_VERSION,
    SOURCE_KIND_IMPORT,
    SourceProvenance,
    canonical_snapshot_bytes,
    canonical_snapshot_hash,
    snapshot_from_policy_projection,
)
from core.database import (
    DocumentLink,
    Policy,
    PolicyMaster,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
)

BACKFILL_CHANGE_KIND = "backfill"
BACKFILL_SOURCE_SYSTEM = "policy-projection-backfill/v1"

# Non-sensitive failure codes used as aggregate report keys only.
FAIL_MISSING_MASTER = "missing_policy_master"
FAIL_MISSING_TERM = "missing_policy_term"
FAIL_MASTER_TERM_MISMATCH = "policy_master_term_mismatch"
FAIL_MULTIPLE_POLICIES_PER_TERM = "multiple_policies_per_term"
FAIL_INVALID_TENANT = "invalid_term_tenant"
FAIL_TENANT_MISMATCH = "master_term_tenant_mismatch"
FAIL_SNAPSHOT_BUILD = "snapshot_build_failed"
FAIL_CONFLICTING_REVISION_STATE = "conflicting_revision_state"
FAIL_CANONICAL_NOOP_REJECTED = "canonical_noop_rejected"
FAIL_TERM_LOST = "term_unavailable_under_lock"
FAIL_UNEXPECTED = "unexpected_error"

_MODE_DRY_RUN = "dry-run"
_MODE_APPLY = "apply"
_STATUS_COMPLETED = "completed"
_STATUS_ABORTED = "aborted"

_INITIAL_CHANGED_PATHS = ("$",)
_INITIAL_CHANGE_SUMMARY = {"initial": True, "changed_path_count": 1}


class _Abort(Exception):
    """Internal all-or-nothing abort carrying a non-sensitive reason code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class _PlanEntry:
    """One validated policy ready for reconciliation, ordered by term id."""

    policy_term_id: int
    tenant_id: int
    snapshot: Any


@dataclass(frozen=True)
class RevisionBackfillReport:
    """Aggregate-only outcome of one backfill invocation."""

    mode: str
    status: str
    policies_total: int = 0
    terms_eligible: int = 0
    snapshots_built: int = 0
    revisions_created: int = 0
    exact_matches_skipped: int = 0
    would_create: int = 0
    would_skip_exact_match: int = 0
    conflicting_terms: int = 0
    failure_counts: Mapping[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Aggregate counts only; safe for logs and operator output."""

        return {
            "mode": self.mode,
            "status": self.status,
            "policies_total": self.policies_total,
            "terms_eligible": self.terms_eligible,
            "snapshots_built": self.snapshots_built,
            "revisions_created": self.revisions_created,
            "exact_matches_skipped": self.exact_matches_skipped,
            "would_create": self.would_create,
            "would_skip_exact_match": self.would_skip_exact_match,
            "conflicting_terms": self.conflicting_terms,
            "failure_counts": dict(sorted(self.failure_counts.items())),
        }


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _stored_content_bytes(value: Any) -> bytes:
    """Serialize a stored canonical snapshot mapping to canonical bytes."""

    return json.dumps(
        value if isinstance(value, Mapping) else {},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


class PolicyRevisionBackfillService:
    """Create baseline ``PolicyRevision #1`` rows for every current policy.

    The caller supplies the session; this service owns that session's
    transaction boundary for the duration of one :meth:`run` invocation and
    finishes it with exactly one commit (apply success) or rollback
    (dry-run, preflight failure, conflict, or database error).
    """

    def __init__(
        self,
        session: Session,
        *,
        revision_service_factory: Any = None,
    ) -> None:
        self.session = session
        self._revision_service_factory = (
            revision_service_factory
            if revision_service_factory is not None
            else (lambda: PolicyRevisionService(session))
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, *, apply: bool) -> RevisionBackfillReport:
        mode = _MODE_APPLY if apply else _MODE_DRY_RUN
        try:
            policies = self._load_policies()
            entries, failures, snapshots_built = self._plan(policies)
        except Exception:
            # Load/planning failures must never surface raw exception text;
            # abort with an aggregate-safe reason and release the session.
            return self._abort_unexpected(mode)

        base_counts = {
            "policies_total": len(policies),
            "snapshots_built": snapshots_built,
        }

        if failures:
            return self._finish(
                RevisionBackfillReport(
                    mode=mode,
                    status=_STATUS_ABORTED,
                    terms_eligible=0,
                    failure_counts=dict(failures),
                    **base_counts,
                ),
                apply=apply,
            )

        if apply:
            report = self._reconcile_locked(entries, base_counts)
        else:
            try:
                report = self._classify_readonly(entries, base_counts)
            except Exception:
                return self._abort_unexpected(
                    mode, terms_eligible=len(entries), base_counts=base_counts
                )
        return self._finish(report, apply=apply)

    def _abort_unexpected(
        self,
        mode: str,
        *,
        terms_eligible: int = 0,
        base_counts: dict[str, int] | None = None,
    ) -> RevisionBackfillReport:
        """Roll back and report a fixed, non-sensitive failure code."""

        self.session.rollback()
        counts = dict(base_counts) if base_counts else {}
        return RevisionBackfillReport(
            mode=mode,
            status=_STATUS_ABORTED,
            terms_eligible=terms_eligible,
            failure_counts={FAIL_UNEXPECTED: 1},
            **counts,
        )

    # ------------------------------------------------------------------
    # Preflight: load once, validate structure, build every snapshot
    # ------------------------------------------------------------------

    def _load_policies(self) -> list[Policy]:
        """Load every policy deterministically with children eagerly loaded.

        Explicit eager loading prevents implicit lazy loads while snapshots
        are built; collections are later passed to the adapter explicitly.
        """

        return (
            self.session.query(Policy)
            .options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
                selectinload(Policy.policy_master),
                selectinload(Policy.policy_term),
            )
            .order_by(Policy.id.asc())
            .all()
        )

    def _plan(
        self, policies: list[Policy]
    ) -> tuple[list[_PlanEntry], Counter[str], int]:
        failures: Counter[str] = Counter()
        staged: list[tuple[int, int, Any]] = []
        snapshots_built = 0

        for policy in policies:
            master: PolicyMaster | None = policy.policy_master
            if master is None:
                failures[FAIL_MISSING_MASTER] += 1
                continue
            term: PolicyTerm | None = policy.policy_term
            if term is None:
                failures[FAIL_MISSING_TERM] += 1
                continue
            if int(master.id) != int(term.policy_master_id):
                failures[FAIL_MASTER_TERM_MISMATCH] += 1
                continue
            term_tenant = term.tenant_id
            if not _positive_int(term_tenant):
                # Tenant is never defaulted or inferred from Policy.id.
                failures[FAIL_INVALID_TENANT] += 1
                continue
            if int(master.tenant_id) != int(term_tenant):
                failures[FAIL_TENANT_MISMATCH] += 1
                continue
            provenance = SourceProvenance(
                source_kind=SOURCE_KIND_IMPORT,
                source_system=BACKFILL_SOURCE_SYSTEM,
            )
            try:
                # Explicit collection tuples: immutable, ordered inputs so
                # the adapter can never observe lazy-loaded mutation.
                snapshot = snapshot_from_policy_projection(
                    policy,
                    int(term_tenant),
                    provenance,
                    vehicles=tuple(policy.vehicles),
                    drivers=tuple(policy.drivers),
                    coverages=tuple(policy.coverages),
                    additional_interests=tuple(policy.additional_interests),
                )
            except ApplicationError:
                failures[FAIL_SNAPSHOT_BUILD] += 1
                continue
            except Exception:
                failures[FAIL_SNAPSHOT_BUILD] += 1
                continue
            snapshots_built += 1
            staged.append((int(term.id), int(term_tenant), snapshot))

        policies_per_term: Counter[int] = Counter(
            term_id for term_id, _, _ in staged
        )
        entries: list[_PlanEntry] = []
        for term_id, tenant_id, snapshot in staged:
            if policies_per_term[term_id] > 1:
                failures[FAIL_MULTIPLE_POLICIES_PER_TERM] += 1
                continue
            entries.append(
                _PlanEntry(
                    policy_term_id=term_id,
                    tenant_id=tenant_id,
                    snapshot=snapshot,
                )
            )
        # Deterministic lock/reconciliation order.
        entries.sort(key=lambda entry: (entry.tenant_id, entry.policy_term_id))
        return entries, failures, snapshots_built

    # ------------------------------------------------------------------
    # State classification
    # ------------------------------------------------------------------

    def _existing_revisions(
        self, *, tenant_id: int, policy_term_id: int
    ) -> list[PolicyRevision]:
        return (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.tenant_id == tenant_id,
                PolicyRevision.policy_term_id == policy_term_id,
            )
            .order_by(PolicyRevision.revision_number.asc())
            .all()
        )

    def _classify_state(
        self, entry: _PlanEntry
    ) -> str:
        """Classify one term's revision state without writing anything.

        Returns ``"empty"``, ``"exact_match"``, or raises :class:`_Abort`.
        """

        revisions = self._existing_revisions(
            tenant_id=entry.tenant_id,
            policy_term_id=entry.policy_term_id,
        )
        if not revisions:
            return "empty"
        if len(revisions) == 1 and self._is_exact_backfill_match(
            revisions[0], entry.snapshot
        ):
            return "exact_match"
        raise _Abort(FAIL_CONFLICTING_REVISION_STATE)

    def _is_exact_backfill_match(
        self, revision: PolicyRevision, snapshot: Any
    ) -> bool:
        """True only for a complete Milestone 5 baseline revision.

        Every identity, content, provenance, and companion-row field must
        match what this backfill would have written; ``recorded_at`` is
        deliberately ignored. A matching content hash alone is never success.
        """

        if int(revision.revision_number) != 1:
            return False
        if revision.previous_revision_id is not None:
            return False
        if (revision.snapshot_schema_version or "") != SNAPSHOT_VERSION:
            return False
        if (revision.content_hash or "") != canonical_snapshot_hash(snapshot):
            return False
        # Canonical bytes remain the equality authority; the hash above is
        # only an accelerator.
        if _stored_content_bytes(revision.canonical_snapshot) != canonical_snapshot_bytes(
            snapshot
        ):
            return False
        if (revision.change_kind or "") != BACKFILL_CHANGE_KIND:
            return False
        if (revision.source_kind or "") != SOURCE_KIND_IMPORT:
            return False
        if (revision.source_system or "") != BACKFILL_SOURCE_SYSTEM:
            return False
        if (
            revision.source_occurred_at is not None
            or revision.actor_user_id is not None
            or revision.source_correlation_id is not None
            or revision.source_document_id is not None
            or revision.source_extraction_run_id is not None
            or revision.effective_at is not None
        ):
            return False

        changes = (
            self.session.query(PolicyRevisionChange)
            .filter(
                PolicyRevisionChange.tenant_id == revision.tenant_id,
                PolicyRevisionChange.to_revision_id == revision.id,
            )
            .all()
        )
        if len(changes) != 1:
            return False
        change = changes[0]
        stored_paths = change.changed_paths
        paths = (
            [str(path) for path in stored_paths]
            if isinstance(stored_paths, (list, tuple))
            else []
        )
        if paths != list(_INITIAL_CHANGED_PATHS):
            return False
        if change.from_revision_id is not None:
            return False
        summary = change.change_summary_json
        if not isinstance(summary, Mapping):
            return False
        if dict(summary) != _INITIAL_CHANGE_SUMMARY:
            return False

        links = (
            self.session.query(DocumentLink)
            .filter(
                DocumentLink.tenant_id == revision.tenant_id,
                DocumentLink.policy_revision_id == revision.id,
            )
            .count()
        )
        return links == 0

    # ------------------------------------------------------------------
    # Apply path: one transaction, deterministic locks, one commit
    # ------------------------------------------------------------------

    def _reconcile_locked(
        self, entries: list[_PlanEntry], base_counts: dict[str, int]
    ) -> RevisionBackfillReport:
        created = 0
        skipped = 0
        try:
            for entry in entries:
                term = (
                    self.session.query(PolicyTerm)
                    .filter(
                        PolicyTerm.id == entry.policy_term_id,
                        PolicyTerm.tenant_id == entry.tenant_id,
                    )
                    .with_for_update()
                    .one_or_none()
                )
                if term is None:
                    # The validated term vanished under the lock; fail closed
                    # rather than guessing a replacement target.
                    raise _Abort(FAIL_TERM_LOST)
                state = self._classify_state(entry)
                if state == "exact_match":
                    skipped += 1
                    continue
                try:
                    self._revision_service_factory().create_revision(
                        tenant_id=entry.tenant_id,
                        policy_term_id=entry.policy_term_id,
                        snapshot=entry.snapshot,
                        change_kind=BACKFILL_CHANGE_KIND,
                        effective_at=None,
                    )
                except CanonicalNoOpError:
                    # A no-op rejection can only mean the state changed under
                    # us; it is never treated as rerun success.
                    raise _Abort(FAIL_CANONICAL_NOOP_REJECTED) from None
                created += 1
            self.session.commit()
        except _Abort as abort:
            self.session.rollback()
            return RevisionBackfillReport(
                mode=_MODE_APPLY,
                status=_STATUS_ABORTED,
                terms_eligible=len(entries),
                failure_counts={abort.code: 1},
                **base_counts,
            )
        except Exception:
            # Deadlock, serialization failure, integrity violation, or any
            # other database error: roll everything back, never retry here.
            self.session.rollback()
            return RevisionBackfillReport(
                mode=_MODE_APPLY,
                status=_STATUS_ABORTED,
                terms_eligible=len(entries),
                failure_counts={FAIL_UNEXPECTED: 1},
                **base_counts,
            )
        return RevisionBackfillReport(
            mode=_MODE_APPLY,
            status=_STATUS_COMPLETED,
            terms_eligible=len(entries),
            revisions_created=created,
            exact_matches_skipped=skipped,
            **base_counts,
        )

    # ------------------------------------------------------------------
    # Dry-run path: classification only, no inserts, no flushes
    # ------------------------------------------------------------------

    def _classify_readonly(
        self, entries: list[_PlanEntry], base_counts: dict[str, int]
    ) -> RevisionBackfillReport:
        would_create = 0
        would_skip = 0
        conflicts = 0
        failures: Counter[str] = Counter()
        for entry in entries:
            try:
                state = self._classify_state(entry)
            except _Abort as abort:
                conflicts += 1
                failures[abort.code] += 1
                continue
            if state == "exact_match":
                would_skip += 1
            else:
                would_create += 1
        status = _STATUS_ABORTED if conflicts else _STATUS_COMPLETED
        return RevisionBackfillReport(
            mode=_MODE_DRY_RUN,
            status=status,
            terms_eligible=len(entries),
            would_create=would_create,
            would_skip_exact_match=would_skip,
            conflicting_terms=conflicts,
            failure_counts=dict(failures),
            **base_counts,
        )

    def _finish(
        self, report: RevisionBackfillReport, *, apply: bool
    ) -> RevisionBackfillReport:
        # Every aborted invocation (dry-run, preflight failure, or apply-mode
        # abort) ends its transaction; only an apply-mode completion has
        # already committed and must not open a fresh transaction.
        if not apply or report.status != _STATUS_COMPLETED:
            self.session.rollback()
        return report
