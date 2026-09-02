"""Tests for the Milestone 14 source-neutral draft application use case.

The tests also prove that the source-neutral application boundary does not
import extraction pipeline, provider, or Gemini modules.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from core.audit import AuditActor
from core.application.canonical_policy_writer import CanonicalProjectionResult
from core.application.errors import ApplicationValidationError
from core.application.identity_service import ReviewIdentityDecision
from core.application.policy_drafts import (
    ApplyPolicyDraftCommand,
    ApplyPolicyDraftTarget,
    apply_policy_draft,
)
from core.application.policy_factory import create_policy_from_dict
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_persistence import PolicyPersistenceService
from core.canonical_policy import (
    CanonicalPolicyDraft,
    draft_from_normalized_payload,
    snapshot_from_draft,
    snapshot_to_policy_projection,
)
from core.database import Policy, PolicyMaster, PolicyRevision, PolicyTerm


def _source(source_kind: str, source_system: str, **overrides: Any) -> dict[str, Any]:
    payload = {
        "source_kind": source_kind,
        "source_system": source_system,
        "occurred_at": "2026-04-01T12:00:00",
        "actor_user_id": 1,
        "correlation_id": f"{source_kind}-1",
    }
    payload.update(overrides)
    return payload


def _policy_facts(**overrides: Any) -> dict[str, Any]:
    payload = {
        "policy_number": "DRAFT-1001",
        "carrier_name": "Draft Carrier",
        "underwriter_name": "Draft Underwriter",
        "naic_number": "12345",
        "account_type": "Commercial",
        "state": "TX",
        "financial_responsibility_name": "Draft FR",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
        "insured_name": "Draft Insured",
        "business_name": "Draft Hauling LLC",
        "insured_address": "1 Main St",
        "insured_city": "Austin",
        "insured_state_code": "TX",
        "insured_zip": "78701",
        "premium_amount": "1500.00",
        "premium_currency": "USD",
    }
    payload.update(overrides)
    return payload


def _payload(source: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    payload = {
        "tenant_id": 1,
        "source": source,
        "policy": _policy_facts(),
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
        "product_extensions": {},
    }
    payload.update(overrides)
    return payload


def _setup_target(session, draft: CanonicalPolicyDraft) -> PolicyTerm:
    """Create a matching master and term for a canonical draft."""
    identity = draft.content.identity
    term = draft.content.term
    master = PolicyMaster(
        tenant_id=draft.tenant_id,
        carrier_name=identity.carrier_name,
        naic_number=identity.naic_number,
        policy_number_raw=identity.policy_number,
        policy_number_normalized=identity.policy_number,
        lob_code="commercial_auto",
        status="active",
    )
    session.add(master)
    session.flush()
    policy_term = PolicyTerm(
        tenant_id=draft.tenant_id,
        policy_master_id=master.id,
        term_sequence=1,
        effective_date=date.fromisoformat(term.effective_date) if term.effective_date else None,
        expiration_date=date.fromisoformat(term.expiration_date) if term.expiration_date else None,
        term_status="active",
        currency="USD",
        source_system="manual",
    )
    session.add(policy_term)
    session.flush()
    return policy_term


class ManualProjectionPort:
    """Test projection port that persists through the operational policy service.

    This is deliberately not extraction-specific: it only feeds the canonical
    projection plus a minimal manual classification sidecar. The port must not
    create a PolicyRevision; the source-neutral application service owns the
    canonical revision.
    """

    def __init__(self, session, policy_term: PolicyTerm | None = None):
        self.session = session
        self.policy_term = policy_term
        self.persistence = PolicyPersistenceService(session)
        self.review_identity = ReviewIdentityDecision(deny_customer_match=True)

    def _build_payload(self, canonical_projection: dict[str, Any]) -> dict[str, Any]:
        return {
            "policy": dict(canonical_projection["policy"]),
            "vehicles": list(canonical_projection.get("vehicles", [])),
            "drivers": list(canonical_projection.get("drivers", [])),
            "coverages": list(canonical_projection.get("coverages", [])),
            "additional_interests": list(canonical_projection.get("additional_interests", [])),
            "product_extensions": dict(canonical_projection.get("product_extensions", {})),
            "classification": {
                "policy_type": "commercial_auto",
                "document_type": "manual_entry",
            },
        }

    def persist(self, canonical_projection: dict[str, Any]) -> CanonicalProjectionResult:
        payload = self._build_payload(canonical_projection)
        existing = (
            self.session.query(Policy)
            .filter_by(policy_number=payload["policy"]["policy_number"])
            .first()
        )
        term = self.policy_term
        if term is None and existing is not None:
            term = self.session.get(PolicyTerm, existing.policy_term_id)
        if term is None:
            return CanonicalProjectionResult(
                success=False,
                message="ManualProjectionPort requires a policy term",
            )

        sidecar = self.persistence._apply_canonical_projection_to_sidecar(
            canonical_projection,
            payload,
        )
        return self.persistence._persist_canonical_projection(
            canonical_projection,
            sidecar,
            policy_term=term,
            existing_policy=existing,
            review_identity=self.review_identity,
            source="manual_edit",
            record_transaction=False,
        )


class RecordingProjectionPort:
    """Wraps another port and captures the canonical projection it receives."""

    def __init__(self, session, wrapped: ManualProjectionPort):
        self.session = session
        self.wrapped = wrapped
        self.received: dict[str, Any] | None = None

    def persist(self, canonical_projection: dict[str, Any]) -> CanonicalProjectionResult:
        self.received = canonical_projection
        return self.wrapped.persist(canonical_projection)


class NonDefaultTenantProjectionPort:
    """Projection port that does not trigger the tenant-1 identity/account
    defaults used by the legacy reviewed extraction path.

    This allows the source-neutral application service to be tested with a
    tenant that is not the legacy default.
    """

    def __init__(self, session):
        self.session = session

    def persist(self, canonical_projection: dict[str, Any]) -> CanonicalProjectionResult:
        data = dict(canonical_projection["policy"])
        data["policy_type"] = "commercial_auto"
        data["document_type"] = "manual_entry"
        data["vehicles"] = list(canonical_projection.get("vehicles", []))
        data["drivers"] = list(canonical_projection.get("drivers", []))
        data["coverages"] = list(canonical_projection.get("coverages", []))
        data["additional_interests"] = list(canonical_projection.get("additional_interests", []))
        data["product_extensions"] = dict(canonical_projection.get("product_extensions", {}))

        policy = create_policy_from_dict(data)

        # Link to the matching master/term without creating an Account with a
        # hard-coded default tenant.
        PolicyLifecycleService(self.session).ensure_master_and_term(policy)
        term = self.session.get(PolicyTerm, policy.policy_term_id)
        policy.tenant_id = int(term.tenant_id)
        policy.account_id = None
        self.session.add(policy)
        self.session.flush()

        return CanonicalProjectionResult(
            success=True,
            message="ok",
            policy=policy,
            document=None,
        )


@pytest.mark.parametrize(
    "source_kind,source_system",
    [
        ("document", "extraction"),
        ("api", "carrier-api"),
        ("import", "ams"),
        ("manual", "review-ui"),
    ],
)
def test_apply_creates_first_revision_for_all_source_kinds(
    mock_db_session, source_kind, source_system
):
    source = _source(
        source_kind,
        source_system,
        document_id=None,
        extraction_run_id=None,
    )
    draft = draft_from_normalized_payload(_payload(source))
    term = _setup_target(mock_db_session, draft)

    port = ManualProjectionPort(mock_db_session, term)
    result = apply_policy_draft(
        mock_db_session,
        ApplyPolicyDraftCommand(
            draft=draft,
            target=ApplyPolicyDraftTarget(policy_term_id=term.id),
        ),
        port.persist,
        actor=AuditActor(user_id=1, email="test@example.com"),
    )

    assert result.success is True
    assert result.policy is not None
    assert result.policy.policy_term_id == term.id

    revisions = (
        mock_db_session.query(PolicyRevision)
        .order_by(PolicyRevision.revision_number)
        .all()
    )
    assert [r.revision_number for r in revisions] == [1]
    assert revisions[0].source_kind == source_kind
    assert revisions[0].source_system == source_system
    assert revisions[0].actor_user_id == 1
    assert revisions[0].effective_at is None


def test_apply_forwards_effective_at_and_occurred_at(mock_db_session):
    source = _source("manual", "review-ui", occurred_at="2026-04-01T12:00:00")
    draft = draft_from_normalized_payload(_payload(source))
    term = _setup_target(mock_db_session, draft)

    effective_at = datetime(2026, 4, 15, 0, 0, 0)
    port = ManualProjectionPort(mock_db_session, term)
    result = apply_policy_draft(
        mock_db_session,
        ApplyPolicyDraftCommand(
            draft=draft,
            target=ApplyPolicyDraftTarget(policy_term_id=term.id),
            effective_at=effective_at,
        ),
        port.persist,
        actor=AuditActor(user_id=1, email="test@example.com"),
    )

    assert result.success is True
    revision = mock_db_session.query(PolicyRevision).one()
    assert revision.effective_at == effective_at
    assert revision.source_occurred_at == "2026-04-01T12:00:00"


def test_apply_rejects_actor_mismatch(mock_db_session):
    source = _source("manual", "review-ui", actor_user_id=2)
    draft = draft_from_normalized_payload(_payload(source))
    term = _setup_target(mock_db_session, draft)

    port = ManualProjectionPort(mock_db_session, term)
    actor = AuditActor(user_id=1, email="test@example.com")

    with pytest.raises(ApplicationValidationError, match="source actor"):
        apply_policy_draft(
            mock_db_session,
            ApplyPolicyDraftCommand(
                draft=draft,
                target=ApplyPolicyDraftTarget(policy_term_id=term.id),
            ),
            port.persist,
            actor=actor,
        )

    assert mock_db_session.query(Policy).count() == 0


def test_apply_rejects_cross_tenant_target(mock_db_session):
    source = _source("manual", "review-ui")
    payload = _payload(source, tenant_id=2)
    draft = draft_from_normalized_payload(payload)

    master = PolicyMaster(
        tenant_id=1,
        carrier_name=draft.content.identity.carrier_name,
        policy_number_raw=draft.content.identity.policy_number,
        policy_number_normalized=draft.content.identity.policy_number,
        lob_code="commercial_auto",
        status="active",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(
        tenant_id=1,
        policy_master_id=master.id,
        term_sequence=1,
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
        term_status="active",
        currency="USD",
    )
    mock_db_session.add(term)
    mock_db_session.flush()

    port = ManualProjectionPort(mock_db_session)
    actor = AuditActor(user_id=1, email="test@example.com")

    with pytest.raises(ApplicationValidationError, match="tenant"):
        apply_policy_draft(
            mock_db_session,
            ApplyPolicyDraftCommand(
                draft=draft,
                target=ApplyPolicyDraftTarget(policy_term_id=term.id),
            ),
            port.persist,
            actor=actor,
        )

    assert mock_db_session.query(Policy).count() == 0


def test_apply_accepts_valid_non_default_tenant(mock_db_session):
    source = _source("manual", "review-ui")
    payload = _payload(source, tenant_id=7)
    draft = draft_from_normalized_payload(payload)
    term = _setup_target(mock_db_session, draft)

    assert term.tenant_id == 7
    assert term.policy_master.tenant_id == 7

    port = NonDefaultTenantProjectionPort(mock_db_session)
    result = apply_policy_draft(
        mock_db_session,
        ApplyPolicyDraftCommand(
            draft=draft,
            target=ApplyPolicyDraftTarget(policy_term_id=term.id),
        ),
        port.persist,
        actor=AuditActor(user_id=1, email="test@example.com"),
    )

    assert result.success is True
    assert result.policy is not None
    assert result.policy.policy_term_id == term.id
    assert result.policy.policy_term.tenant_id == 7

    revision = mock_db_session.query(PolicyRevision).one()
    assert revision.tenant_id == 7
    assert revision.policy_term_id == term.id


def test_apply_callback_receives_canonical_projection(mock_db_session):
    source = _source("manual", "review-ui")
    draft = draft_from_normalized_payload(_payload(source))
    term = _setup_target(mock_db_session, draft)

    expected = snapshot_to_policy_projection(snapshot_from_draft(draft))

    wrapped = ManualProjectionPort(mock_db_session, term)
    recording = RecordingProjectionPort(mock_db_session, wrapped)
    result = apply_policy_draft(
        mock_db_session,
        ApplyPolicyDraftCommand(
            draft=draft,
            target=ApplyPolicyDraftTarget(policy_term_id=term.id),
        ),
        recording.persist,
        actor=AuditActor(user_id=1, email="test@example.com"),
    )

    assert result.success is True
    assert recording.received is not None
    assert recording.received == expected


def test_apply_update_creates_second_revision(mock_db_session):
    source = _source("manual", "review-ui")
    draft = draft_from_normalized_payload(_payload(source))
    term = _setup_target(mock_db_session, draft)

    port = ManualProjectionPort(mock_db_session, term)
    actor = AuditActor(user_id=1, email="test@example.com")
    first = apply_policy_draft(
        mock_db_session,
        ApplyPolicyDraftCommand(
            draft=draft,
            target=ApplyPolicyDraftTarget(policy_term_id=term.id),
        ),
        port.persist,
        actor=AuditActor(user_id=1, email="test@example.com"),
    )
    assert first.success is True

    updated = draft_from_normalized_payload(
        _payload(source, policy=_policy_facts(insured_name="Updated Insured"))
    )
    second = apply_policy_draft(
        mock_db_session,
        ApplyPolicyDraftCommand(
            draft=updated,
            target=ApplyPolicyDraftTarget(
                policy_term_id=term.id,
                existing_policy_id=first.policy.id,
            ),
        ),
        port.persist,
        actor=AuditActor(user_id=1, email="test@example.com"),
    )
    assert second.success is True

    mock_db_session.refresh(first.policy)
    assert first.policy.insured_name == "Updated Insured"

    revisions = (
        mock_db_session.query(PolicyRevision)
        .order_by(PolicyRevision.revision_number)
        .all()
    )
    assert [r.revision_number for r in revisions] == [1, 2]
    assert revisions[1].change_kind == "re_extraction"


def test_apply_product_extensions_are_canonical(mock_db_session):
    source = _source("manual", "review-ui")
    draft = draft_from_normalized_payload(
        _payload(source, product_extensions={"commercial_auto.fleet_rating": "A"})
    )
    term = _setup_target(mock_db_session, draft)

    port = ManualProjectionPort(mock_db_session, term)
    result = apply_policy_draft(
        mock_db_session,
        ApplyPolicyDraftCommand(
            draft=draft,
            target=ApplyPolicyDraftTarget(policy_term_id=term.id),
        ),
        port.persist,
        actor=AuditActor(user_id=1, email="test@example.com"),
    )

    assert result.success is True
    revision = mock_db_session.query(PolicyRevision).one()
    assert revision.canonical_snapshot["product_extensions"] == {
        "commercial_auto.fleet_rating": "A"
    }


def _module_import_names(module_name: str) -> set[str]:
    """Return the set of fully-qualified names imported by ``module_name``."""
    import ast
    import importlib.util

    spec = importlib.util.find_spec(module_name)
    assert spec is not None and spec.origin is not None
    source = Path(spec.origin).read_text()
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            for alias in node.names:
                names.add(f"{node.module}.{alias.name}")
    return names


def test_policy_drafts_does_not_import_extraction_or_gemini():
    names = _module_import_names("core.application.policy_drafts")
    names |= _module_import_names("core.application.canonical_policy_writer")
    forbidden = [n for n in names if n.startswith(("modules.extraction", "modules.gemini", "core.extraction", "core.gemini"))]
    assert not forbidden, forbidden
