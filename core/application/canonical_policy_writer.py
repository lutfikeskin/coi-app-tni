"""Canonical v1 history-authority writer for one source-neutral policy write.

Milestone 15 makes ``PolicyRevision`` the sole canonical v1 history authority
for every canonical policy-content mutation. The writer locks a term, flushes
one projection change, and appends one immutable revision. It never commits or
rolls back, never infers tenant, and never imports ``DEFAULT_TENANT_ID``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from core.application.errors import (
    ApplicationValidationError,
    CanonicalNoOpError,
    ConflictError,
    FieldError,
    ResourceNotFoundError,
)
from core.application.policy_lifecycle import sync_master_and_term_from_policy
from core.application.policy_revisions import PolicyRevisionService
from core.audit import AuditActor
from core.canonical_policy import (
    CanonicalPolicyDraft,
    CanonicalPolicySnapshot,
    SourceProvenance,
    canonical_snapshot_bytes,
    snapshot_from_draft,
    snapshot_from_policy_projection,
    snapshot_to_policy_projection,
)
from core.database import (
    Account,
    AdditionalInterest,
    Coverage,
    Document,
    Driver,
    ExtractionRun,
    Policy,
    PolicyMaster,
    PolicyRevision,
    PolicyTerm,
    Vehicle,
)

CHANGE_KIND_ISSUANCE = "issuance"
CHANGE_KIND_RE_EXTRACTION = "re_extraction"
CHANGE_KIND_MANUAL_EDIT = "manual_edit"
CHANGE_KIND_PREMIUM_SYNC = "premium_sync"
CHANGE_KIND_COI_INTEREST_ADDED = "coi_interest_added"

_ALLOWED_CHANGE_KINDS = frozenset(
    {
        CHANGE_KIND_ISSUANCE,
        CHANGE_KIND_RE_EXTRACTION,
        CHANGE_KIND_MANUAL_EDIT,
        CHANGE_KIND_PREMIUM_SYNC,
        CHANGE_KIND_COI_INTEREST_ADDED,
    }
)


class UnsuccessfulProjectionError(Exception):
    """Persist callback returned unsuccessful after the write had begun."""

    def __init__(self, message: str = ""):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class CanonicalProjectionResult:
    """Outcome of the existing projection-persistence callback."""

    success: bool
    message: str
    policy: Policy | None = None
    document: Document | None = None
    no_change: bool = False


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _stored_content_bytes(value: Any) -> bytes:
    return json.dumps(
        value if isinstance(value, Mapping) else {},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


class CanonicalPolicyWriter:
    """Lock a term, persist the current projection, then append one revision."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self._revisions = PolicyRevisionService(session, actor=actor)

    def write(
        self,
        draft: CanonicalPolicyDraft,
        persist_projection: Callable[[Mapping[str, Any]], CanonicalProjectionResult],
        *,
        policy_term_id: int,
        existing_policy: Policy | None = None,
        effective_at: datetime | None = None,
        change_kind: str | None = None,
        no_op_callback: Callable[[], CanonicalProjectionResult] | None = None,
    ) -> CanonicalProjectionResult:
        """Apply one source-neutral draft through the existing projection path.

        ``persist_projection`` receives the canonical projection mapping (as
        returned by ``snapshot_to_policy_projection``) and must flush the
        operational ``Policy`` and any source ``Document`` using the caller's
        transaction.  This method does not call providers and does not commit
        or roll back.  ``change_kind`` is forwarded to the revision service.
        An unsuccessful persist outcome raises ``UnsuccessfulProjectionError``
        so callers cannot commit partial projection work.
        """

        if not isinstance(draft, CanonicalPolicyDraft):
            raise ApplicationValidationError("draft must be a CanonicalPolicyDraft")
        if not _positive_int(policy_term_id):
            raise ApplicationValidationError("policy_term_id must be a positive integer")

        term, master = self._lock_term_and_master(policy_term_id)
        self._require_matching_tenants(draft, term, master)
        predecessor_id: int | None = None
        resolved_change_kind = change_kind or (
            CHANGE_KIND_RE_EXTRACTION if existing_policy is not None else CHANGE_KIND_ISSUANCE
        )
        if resolved_change_kind not in _ALLOWED_CHANGE_KINDS:
            raise ApplicationValidationError(
                f"change_kind must be one of: {', '.join(sorted(_ALLOWED_CHANGE_KINDS))}"
            )
        if existing_policy is not None:
            self._require_policy_links(existing_policy, term, master)
            self._require_single_policy_on_term(term, expected=1)
            self._require_linked_tenants(existing_policy, None, draft, term, master)
            predecessor_id = self._require_matching_baseline(existing_policy, term)
        else:
            self._require_issuance_term_clear(term)
            self._require_linked_tenants(None, None, draft, term, master)

        requested = snapshot_from_draft(draft)
        canonical_projection = snapshot_to_policy_projection(requested)

        # A canonical no-op must not invoke the projection callback: the normal
        # callback increments Policy.version and may touch provenance/audit
        # sidecars. An optional callback is reserved for noncanonical identity
        # work (for example a reviewed customer assignment).
        if existing_policy is not None and predecessor_id is not None:
            latest = self.session.get(PolicyRevision, predecessor_id)
            if latest is None:
                raise ConflictError("latest policy revision is missing")
            if (
                str(latest.snapshot_schema_version or "") == requested.version
                and isinstance(latest.canonical_snapshot, Mapping)
                and _stored_content_bytes(latest.canonical_snapshot)
                == canonical_snapshot_bytes(requested)
            ):
                if no_op_callback is None:
                    return CanonicalProjectionResult(
                        success=True,
                        message="No changes detected.",
                        policy=existing_policy,
                        no_change=True,
                    )
                result = no_op_callback()
                if not result.success:
                    raise UnsuccessfulProjectionError(result.message or "")
                return CanonicalProjectionResult(
                    success=True,
                    message=result.message or "No changes detected.",
                    policy=result.policy or existing_policy,
                    document=result.document,
                    no_change=True,
                )

        result = persist_projection(canonical_projection)
        if not result.success:
            raise UnsuccessfulProjectionError(result.message or "")
        if result.no_change:
            return result
        if result.policy is None:
            raise ApplicationValidationError("projection persistence did not return a policy")

        term, master = self._lock_term_and_master(policy_term_id)
        self._require_matching_tenants(draft, term, master)
        self._require_policy_links(result.policy, term, master)
        self._require_single_policy_on_term(term, expected=1)
        if existing_policy is None:
            self._require_no_revisions(term)
        document = self._complete_document_term(result.document, term)
        self._require_linked_tenants(result.policy, document, draft, term, master)
        persisted = self._snapshot_from_explicit_collections(result.policy, draft, document)
        if canonical_snapshot_bytes(persisted) != canonical_snapshot_bytes(requested):
            raise ApplicationValidationError(
                "persisted projection is not canonically equivalent to the requested draft"
            )
        term_tenant_id = int(term.tenant_id)
        result.policy.tenant_id = term_tenant_id
        for collection in self._load_children(result.policy).values():
            for child in collection:
                child.tenant_id = term_tenant_id
        sync_master_and_term_from_policy(
            master,
            term,
            result.policy,
            has_newer_term=self._has_newer_term(master, term),
        )
        self.session.flush()
        try:
            self._revisions.create_revision(
                tenant_id=int(term.tenant_id),
                policy_term_id=int(term.id),
                snapshot=persisted,
                change_kind=resolved_change_kind,
                previous_revision_id=predecessor_id,
                effective_at=effective_at,
            )
        except CanonicalNoOpError:
            return CanonicalProjectionResult(
                success=True,
                message="No changes detected.",
                policy=result.policy,
                document=document,
                no_change=True,
            )
        return CanonicalProjectionResult(
            success=result.success,
            message=result.message,
            policy=result.policy,
            document=document,
        )

    def _has_newer_term(self, master: PolicyMaster, term: PolicyTerm) -> bool:
        return (
            self.session.query(PolicyTerm.id)
            .filter(
                PolicyTerm.policy_master_id == master.id,
                PolicyTerm.term_sequence > term.term_sequence,
            )
            .first()
            is not None
        )

    def _lock_term_and_master(self, policy_term_id: int) -> tuple[PolicyTerm, PolicyMaster]:
        term = (
            self.session.query(PolicyTerm)
            .filter(PolicyTerm.id == policy_term_id)
            .with_for_update()
            .one_or_none()
        )
        if term is None:
            raise ResourceNotFoundError(
                "policy term not found",
                field_errors=[FieldError(field="policy_term_id", message="not found")],
            )
        master = (
            self.session.query(PolicyMaster)
            .filter(PolicyMaster.id == term.policy_master_id)
            .with_for_update()
            .one_or_none()
        )
        if master is None:
            raise ResourceNotFoundError(
                "policy master not found",
                field_errors=[FieldError(field="policy_master_id", message="not found")],
            )
        return term, master

    def _require_matching_tenants(
        self,
        draft: CanonicalPolicyDraft,
        term: PolicyTerm,
        master: PolicyMaster,
    ) -> None:
        if not _positive_int(term.tenant_id):
            raise ApplicationValidationError("policy term tenant must be a positive integer")
        if not _positive_int(master.tenant_id):
            raise ApplicationValidationError("policy master tenant must be a positive integer")
        if int(term.tenant_id) != int(master.tenant_id):
            raise ApplicationValidationError(
                "policy term tenant does not match the policy master tenant"
            )
        if int(term.tenant_id) != int(draft.tenant_id):
            raise ApplicationValidationError("policy term tenant does not match the draft tenant")

    def _require_policy_links(
        self,
        policy: Policy,
        term: PolicyTerm,
        master: PolicyMaster,
    ) -> None:
        if policy.policy_term_id is None or int(policy.policy_term_id) != int(term.id):
            raise ApplicationValidationError("policy is not linked to the locked policy term")
        if policy.policy_master_id is None or int(policy.policy_master_id) != int(master.id):
            raise ApplicationValidationError("policy is not linked to the locked policy master")
        if int(term.policy_master_id) != int(master.id):
            raise ApplicationValidationError(
                "locked policy term does not belong to the locked policy master"
            )

    def _require_single_policy_on_term(self, term: PolicyTerm, *, expected: int) -> None:
        count = self.session.query(Policy).filter(Policy.policy_term_id == term.id).count()
        if count > 1:
            raise ApplicationValidationError("policy term already has more than one policy")
        if count != expected:
            raise ApplicationValidationError("policy term does not have the expected single policy")

    def _revision_count(self, term: PolicyTerm) -> int:
        return (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.tenant_id == int(term.tenant_id),
                PolicyRevision.policy_term_id == int(term.id),
            )
            .count()
        )

    def _require_no_revisions(self, term: PolicyTerm) -> None:
        if self._revision_count(term) != 0:
            raise ApplicationValidationError("policy term already has a policy revision")

    def _require_issuance_term_clear(self, term: PolicyTerm) -> None:
        count = self.session.query(Policy).filter(Policy.policy_term_id == term.id).count()
        if count != 0:
            raise ApplicationValidationError("policy term already has a policy")
        self._require_no_revisions(term)

    def _require_account_tenant(self, account_id: Any, tenant_id: int) -> None:
        if account_id is None:
            return
        account = self.session.get(Account, account_id)
        if account is None or int(account.tenant_id) != tenant_id:
            raise ApplicationValidationError("linked account tenant does not match the policy term")

    def _require_linked_tenants(
        self,
        policy: Policy | None,
        document: Document | None,
        draft: CanonicalPolicyDraft,
        term: PolicyTerm,
        master: PolicyMaster,
    ) -> None:
        tenant_id = int(term.tenant_id)
        if policy is not None:
            self._require_account_tenant(policy.account_id, tenant_id)
        self._require_account_tenant(master.account_id, tenant_id)
        if document is not None and int(document.tenant_id) != tenant_id:
            raise ApplicationValidationError(
                "source document tenant does not match the policy term"
            )
        run_id = draft.source.extraction_run_id
        if run_id is not None:
            run = self.session.get(ExtractionRun, run_id)
            if run is None or int(run.tenant_id) != tenant_id:
                raise ApplicationValidationError(
                    "source extraction run tenant does not match the policy term"
                )

    def _require_matching_baseline(self, policy: Policy, term: PolicyTerm) -> int:
        latest = (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.tenant_id == int(term.tenant_id),
                PolicyRevision.policy_term_id == int(term.id),
            )
            .order_by(PolicyRevision.revision_number.desc())
            .first()
        )
        if latest is None:
            raise ConflictError("latest policy revision is required before updating the projection")
        prewrite = self._snapshot_from_explicit_collections(policy, None, None, term=term)
        if not isinstance(latest.canonical_snapshot, Mapping):
            raise ConflictError("latest policy revision has a malformed canonical snapshot")
        same_schema = str(latest.snapshot_schema_version or "") == prewrite.version
        same_bytes = _stored_content_bytes(latest.canonical_snapshot) == canonical_snapshot_bytes(
            prewrite
        )
        if not same_schema or not same_bytes:
            raise ConflictError("latest policy revision does not match the current projection")
        return int(latest.id)

    def _complete_document_term(
        self,
        document: Document | None,
        term: PolicyTerm,
    ) -> Document | None:
        if document is None:
            return None
        if document.policy_term_id is None:
            document.policy_term_id = term.id
            self.session.flush()
            return document
        if int(document.policy_term_id) != int(term.id):
            raise ApplicationValidationError(
                "source document does not belong to the target policy term"
            )
        return document

    def _load_children(self, policy: Policy) -> dict[str, Sequence[Any]]:
        policy_id = int(policy.id)
        return {
            "vehicles": tuple(
                self.session.query(Vehicle)
                .filter(Vehicle.policy_id == policy_id)
                .order_by(Vehicle.id.asc())
                .all()
            ),
            "drivers": tuple(
                self.session.query(Driver)
                .filter(Driver.policy_id == policy_id)
                .order_by(Driver.id.asc())
                .all()
            ),
            "coverages": tuple(
                self.session.query(Coverage)
                .filter(Coverage.policy_id == policy_id)
                .order_by(Coverage.id.asc())
                .all()
            ),
            "additional_interests": tuple(
                self.session.query(AdditionalInterest)
                .filter(AdditionalInterest.policy_id == policy_id)
                .order_by(AdditionalInterest.id.asc())
                .all()
            ),
        }

    def _revision_provenance(
        self,
        draft: CanonicalPolicyDraft | None,
        document: Document | None,
    ) -> SourceProvenance:
        if draft is None:
            return SourceProvenance(source_kind="import", source_system="projection")
        document_id = int(document.id) if document is not None else draft.source.document_id
        document_type = (
            document.document_type if document is not None else draft.source.document_type
        )
        digest = draft.source.source_document_sha256
        if digest is None and document is not None and document.sha256:
            digest = str(document.sha256).lower()
        return SourceProvenance(
            source_kind=draft.source.source_kind,
            source_system=draft.source.source_system,
            occurred_at=draft.source.occurred_at,
            actor_user_id=draft.source.actor_user_id,
            correlation_id=draft.source.correlation_id,
            document_id=document_id,
            document_type=document_type,
            extraction_run_id=draft.source.extraction_run_id,
            source_document_sha256=digest,
        )

    def _product_extensions_from_policy(self, policy: Policy) -> dict[str, Any]:
        """Reconstruct canonical product extensions from the durable JSON store.

        The real ``Policy`` model has no ``product_extensions`` column, so the
        writer reads them from the existing ``extraction_extras`` JSON field.
        An explicit in-memory ``product_extensions`` attribute (used by test
        projection ports) wins when present, but real persistence must survive
        ``session.expire_all()`` / reload.
        """
        explicit = getattr(policy, "product_extensions", None)
        if explicit is not None:
            return dict(explicit) if isinstance(explicit, Mapping) else explicit
        extras_text = getattr(policy, "extraction_extras", None)
        if not extras_text:
            return {}
        try:
            parsed = json.loads(str(extras_text))
        except (json.JSONDecodeError, TypeError):
            return {}
        if not isinstance(parsed, Mapping):
            return {}
        return dict(parsed.get("product_extensions", {}))

    def _snapshot_from_explicit_collections(
        self,
        policy: Policy,
        draft: CanonicalPolicyDraft | None,
        document: Document | None,
        *,
        term: PolicyTerm | None = None,
    ) -> CanonicalPolicySnapshot:
        resolved_term = term
        if resolved_term is None:
            if policy.policy_term_id is None:
                raise ApplicationValidationError("policy is not linked to a policy term")
            resolved_term = self.session.get(PolicyTerm, policy.policy_term_id)
        if resolved_term is None:
            raise ResourceNotFoundError(
                "policy term not found",
                field_errors=[FieldError(field="policy_term_id", message="not found")],
            )
        children = self._load_children(policy)
        return snapshot_from_policy_projection(
            policy,
            int(resolved_term.tenant_id),
            self._revision_provenance(draft, document),
            vehicles=children["vehicles"],
            drivers=children["drivers"],
            coverages=children["coverages"],
            additional_interests=children["additional_interests"],
            product_extensions=self._product_extensions_from_policy(policy),
        )
