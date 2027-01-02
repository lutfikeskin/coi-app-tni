"""Focused tests for the Milestone 15 reviewed canonical writer path."""

from __future__ import annotations

import copy
import json

import pytest

from core.application.canonical_policy_writer import (
    CHANGE_KIND_ISSUANCE,
    CHANGE_KIND_RE_EXTRACTION,
    CanonicalPolicyWriter,
    CanonicalProjectionResult,
    UnsuccessfulProjectionError,
)
from core.application.dto.extraction_review import ReviewCollectionOverrides
from core.application.errors import (
    ApplicationValidationError,
    ConflictError,
)
from core.application.extraction_review import resolve_review_edits
from core.application.identity_service import ReviewIdentityDecision
from core.application.policy_factory import create_policy_instance
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_review import PolicyReviewService
from core.application.policy_revision_backfill import (
    BACKFILL_CHANGE_KIND,
    BACKFILL_SOURCE_SYSTEM,
)
from core.application.policy_revisions import PolicyRevisionService
from core.canonical_policy import (
    SOURCE_KIND_DOCUMENT,
    SOURCE_KIND_IMPORT,
    SourceProvenance,
    draft_from_normalized_payload,
    snapshot_from_draft,
    snapshot_from_policy_projection,
)
from core.database import (
    Account,
    AdditionalInterest,
    AppEvent,
    AuditEvent,
    Coverage,
    Customer,
    Document,
    DocumentLink,
    Driver,
    ExtractedField,
    ExtractionRun,
    Policy,
    PolicyMaster,
    PolicyRelationship,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
    PolicyTransaction,
    Vehicle,
)
from core.history_model import PolicyHistory
from core.platform.unit_of_work import UnitOfWork

VALID_VIN = "1HGCM82633A004352"


def _payload(policy_number: str = "WRITER-100", **policy_overrides) -> dict:
    policy = {
        "policy_number": policy_number,
        "carrier_name": "Writer Carrier",
        "insured_name": "Writer Logistics LLC",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
        "premium": "$1,000",
    }
    policy.update(policy_overrides)
    return {
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "policy_declaration",
        },
        "policy": policy,
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
    }


def _full_payload(policy_number: str = "WRITER-FULL") -> dict:
    payload = _payload(policy_number)
    payload["vehicles"] = [{"year": 2020, "make": "Honda", "model": "Accord", "vin": VALID_VIN}]
    payload["drivers"] = [{"full_name": "Dee Driver", "license_number": "D123"}]
    payload["coverages"] = [
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "type": "Comprehensive",
            "deductible": 500,
            "vehicle_vin": VALID_VIN,
        }
    ]
    payload["additional_interests"] = [
        {"name": "Bank Interest", "address": "1 Finance Way", "interest_type": "Loss Payee"}
    ]
    return payload


def _seed_m5_baseline(session, policy: Policy) -> None:
    term = policy.policy_term
    PolicyRevisionService(session).create_revision(
        tenant_id=int(term.tenant_id),
        policy_term_id=int(term.id),
        snapshot=snapshot_from_policy_projection(
            policy,
            int(term.tenant_id),
            SourceProvenance(
                source_kind=SOURCE_KIND_IMPORT,
                source_system=BACKFILL_SOURCE_SYSTEM,
            ),
            vehicles=tuple(policy.vehicles),
            drivers=tuple(policy.drivers),
            coverages=tuple(policy.coverages),
            additional_interests=tuple(policy.additional_interests),
        ),
        change_kind=BACKFILL_CHANGE_KIND,
    )


def _counts(session, policy_id: int | None = None) -> dict[str, int]:
    history = session.query(PolicyHistory)
    docs = session.query(Document)
    txns = session.query(PolicyTransaction)
    fields = session.query(ExtractedField)
    if policy_id is not None:
        history = history.filter_by(policy_id=policy_id)
        docs = docs.filter_by(policy_id=policy_id)
        fields = fields.join(Document).filter(Document.policy_id == policy_id)
        policy = session.get(Policy, policy_id)
        if policy is not None and policy.policy_term_id is not None:
            txns = txns.filter_by(policy_term_id=policy.policy_term_id)
    return {
        "policies": session.query(Policy).count(),
        "revisions": session.query(PolicyRevision).count(),
        "changes": session.query(PolicyRevisionChange).count(),
        "links": session.query(DocumentLink).count(),
        "history": history.count(),
        "documents": docs.count(),
        "extracted_fields": fields.count(),
        "transactions": txns.count(),
    }


def _mutation_counts(session, policy_id: int | None = None) -> dict[str, int]:
    counts = _counts(session, policy_id)
    counts.update(
        {
            "masters": session.query(PolicyMaster).count(),
            "terms": session.query(PolicyTerm).count(),
            "vehicles": session.query(Vehicle).count(),
            "drivers": session.query(Driver).count(),
            "coverages": session.query(Coverage).count(),
            "additional_interests": session.query(AdditionalInterest).count(),
            "audit": session.query(AuditEvent).count(),
            "telemetry": session.query(AppEvent).count(),
        }
    )
    return counts


def test_reviewed_create_writes_revision_one(mock_db_session):
    result = PolicyReviewService(mock_db_session).save_reviewed(_payload("WRITER-CREATE"))

    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-CREATE").one()
    revision = mock_db_session.query(PolicyRevision).one()
    change = mock_db_session.query(PolicyRevisionChange).one()
    assert result.success is True
    assert result.updated_existing is False
    assert "Saved successfully" in result.message
    assert revision.revision_number == 1
    assert revision.previous_revision_id is None
    assert revision.change_kind == CHANGE_KIND_ISSUANCE
    assert revision.policy_term_id == policy.policy_term_id
    assert change.from_revision_id is None
    assert change.to_revision_id == revision.id
    assert change.changed_paths == ["$"]
    assert mock_db_session.query(PolicyTransaction).count() == 0


def test_reviewed_update_writes_second_revision_after_direct_issuance(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    assert persistence.save_policy_from_extraction(_payload("WRITER-UPDATE"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-UPDATE").one()
    first_revision = mock_db_session.query(PolicyRevision).one()

    result = PolicyReviewService(mock_db_session).save_reviewed(
        _payload("WRITER-UPDATE", premium="$2,000"),
        has_existing_policy=True,
    )

    revisions = (
        mock_db_session.query(PolicyRevision).order_by(PolicyRevision.revision_number.asc()).all()
    )
    mock_db_session.refresh(policy)
    assert result.success is True
    assert result.updated_existing is True
    assert policy.premium == "$2,000"
    assert [row.revision_number for row in revisions] == [1, 2]
    assert revisions[0].change_kind == CHANGE_KIND_ISSUANCE
    assert revisions[1].previous_revision_id == first_revision.id
    assert revisions[1].change_kind == CHANGE_KIND_RE_EXTRACTION
    assert mock_db_session.query(PolicyTransaction).count() == 0


def test_reviewed_update_clears_extracted_children_and_preserves_interests(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    created = review.save_reviewed(_full_payload("WRITER-KIDS"))
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-KIDS").one()
    first = mock_db_session.query(PolicyRevision).one()

    assert created.success is True
    assert [row.vin for row in policy.vehicles] == [VALID_VIN]
    assert [row.full_name for row in policy.drivers] == ["Dee Driver"]
    assert policy.coverages[0].vehicle_id == policy.vehicles[0].id
    assert [row.name for row in policy.additional_interests] == ["Bank Interest"]

    cleared = _payload("WRITER-KIDS", premium="$1,250")
    cleared = resolve_review_edits(
        cleared, collections=ReviewCollectionOverrides(vehicles=[], drivers=[], coverages=[])
    )
    updated = review.save_reviewed(cleared, has_existing_policy=True)
    mock_db_session.refresh(policy)
    second = (
        mock_db_session.query(PolicyRevision)
        .order_by(PolicyRevision.revision_number.desc())
        .first()
    )

    assert updated.success is True
    assert policy.vehicles == []
    assert policy.drivers == []
    assert policy.coverages == []
    assert [row.name for row in policy.additional_interests] == ["Bank Interest"]
    assert second.revision_number == 2
    assert second.previous_revision_id == first.id
    assert first.canonical_snapshot["vehicles"]
    assert first.canonical_snapshot["coverages"][0]["vehicle_vin"] == VALID_VIN
    assert second.canonical_snapshot["vehicles"] == []
    assert second.canonical_snapshot["coverages"] == []
    assert second.canonical_snapshot["drivers"] == []
    assert [row["name"] for row in second.canonical_snapshot["additional_interests"]] == [
        "Bank Interest"
    ]


def test_exact_noop_stays_revision_free(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    payload = _payload("WRITER-NOOP")
    assert review.save_reviewed(copy.deepcopy(payload)).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-NOOP").one()
    before = _counts(mock_db_session, policy.id)

    result = review.save_reviewed(copy.deepcopy(payload), has_existing_policy=True)

    assert result.success is True
    assert result.updated_existing is False
    assert result.no_change is True
    assert "No changes detected" in result.message
    assert _counts(mock_db_session, policy.id)["revisions"] == before["revisions"]
    assert mock_db_session.query(PolicyHistory).filter_by(policy_id=policy.id).count() == 0


def test_exact_noop_without_identity_does_not_relink_customer(
    mock_db_session,
    monkeypatch,
):
    review = PolicyReviewService(mock_db_session)
    payload = _payload("WRITER-NOOP-NO-IDENTITY")
    assert review.save_reviewed(copy.deepcopy(payload)).success is True

    def unexpected(*_args, **_kwargs):
        raise AssertionError("identity work must not run without an explicit decision")

    monkeypatch.setattr(review.persistence, "_link_customer_from_extraction", unexpected)
    monkeypatch.setattr(review.persistence, "_sync_identity_bridge", unexpected)

    result = review.save_reviewed(copy.deepcopy(payload), has_existing_policy=True)

    assert result.success is True
    assert result.no_change is True


def test_legacy_organization_customer_exact_noop_succeeds(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    payload = _payload("WRITER-LEGACY-ORG-NOOP")
    assert review.save_reviewed(copy.deepcopy(payload)).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-LEGACY-ORG-NOOP").one()
    legacy_customer = Customer(full_name="LEGACY LOGISTICS LLC")
    mock_db_session.add(legacy_customer)
    mock_db_session.flush()
    policy.customer_id = legacy_customer.id
    mock_db_session.commit()
    before_revisions = mock_db_session.query(PolicyRevision).count()

    result = review.save_reviewed(copy.deepcopy(payload), has_existing_policy=True)

    mock_db_session.refresh(policy)
    assert result.success is True
    assert result.no_change is True
    assert policy.customer_id == legacy_customer.id
    assert mock_db_session.query(PolicyRevision).count() == before_revisions


def test_identity_only_update_stays_revision_free(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    payload = _payload("WRITER-IDENT")
    assert review.save_reviewed(copy.deepcopy(payload)).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-IDENT").one()
    customer = Customer(full_name="Pat Contact")
    mock_db_session.add(customer)
    mock_db_session.commit()
    before = mock_db_session.query(PolicyRevision).count()

    result = review.save_reviewed(
        copy.deepcopy(payload),
        has_existing_policy=True,
        review_identity=ReviewIdentityDecision(confirm_customer_id=customer.id),
    )

    mock_db_session.refresh(policy)
    assert result.success is True
    assert result.no_change is True
    assert policy.customer_id == customer.id
    assert mock_db_session.query(PolicyRevision).count() == before
    assert mock_db_session.query(PolicyHistory).filter_by(policy_id=policy.id).count() == 0


def test_missing_baseline_rejects_reviewed_update_before_mutation(mock_db_session):
    policy = Policy(
        policy_number="WRITER-MISS",
        carrier_name="Writer Carrier",
        insured_name="Writer Logistics LLC",
        premium="$1,000",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    before = _mutation_counts(mock_db_session, policy.id)

    with pytest.raises(ConflictError, match="latest policy revision is required"):
        PolicyReviewService(mock_db_session).save_reviewed(
            _payload("WRITER-MISS", premium="$9,999"),
            has_existing_policy=True,
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-MISS").one()
    assert refreshed.premium == "$1,000"
    assert _mutation_counts(mock_db_session, refreshed.id) == before


def test_divergent_baseline_fails_before_mutation(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-DIVERGE")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-DIVERGE").one()
    policy.premium = "$9"
    mock_db_session.commit()
    before = _counts(mock_db_session, policy.id)

    with pytest.raises(ConflictError, match="does not match the current projection"):
        review.save_reviewed(
            _payload("WRITER-DIVERGE", premium="$2,000"),
            has_existing_policy=True,
        )

    mock_db_session.rollback()
    mock_db_session.refresh(policy)
    assert policy.premium == "$9"
    assert _counts(mock_db_session, policy.id) == before


def test_tenant_master_term_and_account_guards(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-GUARD")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-GUARD").one()
    term = policy.policy_term
    master = policy.policy_master
    account = Account(tenant_id=9, account_type="Commercial", display_name="Other Tenant")
    mock_db_session.add(account)
    mock_db_session.flush()
    policy.account_id = account.id
    mock_db_session.commit()

    with pytest.raises(ApplicationValidationError, match="account tenant"):
        review.save_reviewed(
            _payload("WRITER-GUARD", premium="$2,000"),
            has_existing_policy=True,
        )
    mock_db_session.rollback()

    policy.account_id = None
    master.tenant_id = 4
    mock_db_session.commit()
    with pytest.raises(ApplicationValidationError, match="master tenant"):
        review.save_reviewed(
            _payload("WRITER-GUARD", premium="$2,000"),
            has_existing_policy=True,
        )
    mock_db_session.rollback()
    mock_db_session.expire_all()
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-GUARD").one()
    master = policy.policy_master
    term = policy.policy_term
    policy.account_id = None
    master.tenant_id = term.tenant_id
    extra = Policy(
        policy_number="WRITER-GUARD-2",
        carrier_name="Other",
        insured_name="Other",
        policy_master_id=master.id,
        policy_term_id=term.id,
    )
    mock_db_session.add(extra)
    mock_db_session.commit()
    with pytest.raises(ApplicationValidationError, match="more than one policy"):
        review.save_reviewed(
            _payload("WRITER-GUARD", premium="$2,000"),
            has_existing_policy=True,
        )


def test_document_and_run_tenant_guards_and_term_completion(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-DOC")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-DOC").one()
    digest = "ab" * 32
    other_master = PolicyMaster(
        tenant_id=int(policy.policy_term.tenant_id),
        carrier_name="Other",
        policy_number_raw="OTHER",
        policy_number_normalized="OTHER",
        lob_code="commercial_auto",
    )
    mock_db_session.add(other_master)
    mock_db_session.flush()
    other_term = PolicyTerm(
        tenant_id=int(policy.policy_term.tenant_id),
        policy_master_id=other_master.id,
        term_sequence=1,
    )
    mock_db_session.add(other_term)
    mock_db_session.flush()
    wrong_term_doc = Document(
        tenant_id=int(policy.policy_term.tenant_id),
        sha256=digest,
        document_type="policy_declaration",
        source_channel="extraction",
        parse_status="extracted",
        review_status="completed",
        policy_id=policy.id,
        policy_term_id=other_term.id,
    )
    mock_db_session.add(wrong_term_doc)
    mock_db_session.commit()
    payload = _payload("WRITER-DOC", premium="$2,200")
    payload["_source_document_sha256"] = digest
    with pytest.raises(ApplicationValidationError, match="source document"):
        review.save_reviewed(payload, has_existing_policy=True)
    mock_db_session.rollback()

    mock_db_session.delete(wrong_term_doc)
    reusable = Document(
        tenant_id=int(policy.policy_term.tenant_id),
        sha256=digest,
        document_type="policy_declaration",
        source_channel="extraction",
        parse_status="extracted",
        review_status="completed",
        policy_id=policy.id,
        policy_term_id=None,
    )
    mock_db_session.add(reusable)
    mock_db_session.commit()
    completed = review.save_reviewed(copy.deepcopy(payload), has_existing_policy=True)
    mock_db_session.refresh(reusable)
    assert completed.success is True
    assert reusable.policy_term_id == policy.policy_term_id

    foreign_run = ExtractionRun(
        tenant_id=9,
        correlation_id="writer-run-tenant",
        document_sha256="cd" * 32,
        status="started",
    )
    mock_db_session.add(foreign_run)
    mock_db_session.commit()
    run_payload = _payload("WRITER-DOC", premium="$2,400")
    run_payload["_extraction_run_id"] = foreign_run.id
    with pytest.raises(ApplicationValidationError, match="extraction run tenant"):
        review.save_reviewed(run_payload, has_existing_policy=True)


def test_reused_non_latest_document_is_revision_source(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-REUSE")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-REUSE").one()
    reused = Document(
        tenant_id=int(policy.policy_term.tenant_id),
        sha256="ab" * 32,
        document_type="policy_declaration",
        source_channel="extraction",
        parse_status="extracted",
        review_status="completed",
        policy_id=policy.id,
        policy_term_id=policy.policy_term_id,
    )
    newer = Document(
        tenant_id=int(policy.policy_term.tenant_id),
        sha256="cd" * 32,
        document_type="policy_declaration",
        source_channel="extraction",
        parse_status="extracted",
        review_status="completed",
        policy_id=policy.id,
        policy_term_id=policy.policy_term_id,
    )
    mock_db_session.add_all([reused, newer])
    mock_db_session.commit()
    assert reused.id < newer.id

    payload = _payload("WRITER-REUSE", premium="$2,000")
    payload["_source_document_sha256"] = reused.sha256
    result = review.save_reviewed(payload, has_existing_policy=True)

    revision = (
        mock_db_session.query(PolicyRevision)
        .order_by(PolicyRevision.revision_number.desc())
        .first()
    )
    link = mock_db_session.query(DocumentLink).filter_by(policy_revision_id=revision.id).one()
    assert result.success is True
    assert revision.revision_number == 2
    assert revision.source_document_id == reused.id
    assert revision.source_document_id != newer.id
    assert link.document_id == reused.id


def test_run_hash_mismatch_rolls_back(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-HASH")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-HASH").one()
    before = _mutation_counts(mock_db_session, policy.id)
    run = ExtractionRun(
        tenant_id=int(policy.policy_term.tenant_id),
        correlation_id="writer-run-hash-mismatch",
        document_sha256="cd" * 32,
        status="started",
    )
    mock_db_session.add(run)
    mock_db_session.commit()
    payload = _payload("WRITER-HASH", premium="$2,500")
    payload["_extraction_run_id"] = run.id
    payload["_source_document_sha256"] = "ab" * 32

    with pytest.raises(ApplicationValidationError, match="hash"):
        review.save_reviewed(payload, has_existing_policy=True)

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-HASH").one()
    run = mock_db_session.get(ExtractionRun, run.id)
    assert refreshed.premium == "$1,000"
    assert run.document_id is None
    assert _mutation_counts(mock_db_session, refreshed.id) == before
    assert mock_db_session.query(PolicyRevision).count() == 1
    latest = mock_db_session.query(PolicyRevision).one()
    assert latest.source_extraction_run_id is None


def test_master_account_tenant_guard(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-MACCT")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-MACCT").one()
    account = Account(tenant_id=9, account_type="Commercial", display_name="Master Other")
    mock_db_session.add(account)
    mock_db_session.flush()
    policy.account_id = None
    policy.policy_master.account_id = account.id
    mock_db_session.commit()
    before = _counts(mock_db_session, policy.id)

    with pytest.raises(ApplicationValidationError, match="account tenant"):
        review.save_reviewed(
            _payload("WRITER-MACCT", premium="$2,000"),
            has_existing_policy=True,
        )

    mock_db_session.rollback()
    mock_db_session.refresh(policy)
    assert policy.premium == "$1,000"
    assert _counts(mock_db_session, policy.id) == before


def test_issuance_rejects_preexisting_revision(mock_db_session):
    payload = _payload("WRITER-PRIOR-REV")
    transient = create_policy_instance(payload)
    PolicyLifecycleService(mock_db_session).ensure_master_and_term(transient)
    mock_db_session.flush()
    term = mock_db_session.get(PolicyTerm, transient.policy_term_id)
    draft = draft_from_normalized_payload(
        {
            "tenant_id": int(term.tenant_id),
            "source": {
                "source_kind": SOURCE_KIND_IMPORT,
                "source_system": BACKFILL_SOURCE_SYSTEM,
            },
            "policy": payload["policy"],
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        }
    )
    PolicyRevisionService(mock_db_session).create_revision(
        tenant_id=int(term.tenant_id),
        policy_term_id=int(term.id),
        snapshot=snapshot_from_draft(draft),
        change_kind=BACKFILL_CHANGE_KIND,
    )
    mock_db_session.commit()
    before = _counts(mock_db_session)

    with pytest.raises(ApplicationValidationError, match="already has a policy revision"):
        PolicyReviewService(mock_db_session).save_reviewed(payload)

    mock_db_session.rollback()
    assert mock_db_session.query(Policy).count() == 0
    assert mock_db_session.query(PolicyRevision).count() == 1
    assert _counts(mock_db_session) == before


def test_re_extraction_preserves_existing_additional_interests(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    initial = _payload("WRITER-INTEREST", premium="$1,000")
    initial["additional_interests"] = [
        {
            "name": "Manual Certificate Holder",
            "address": "100 Main St",
            "interest_type": "Certificate Holder",
        }
    ]
    assert review.save_reviewed(initial).success is True

    update = _payload("WRITER-INTEREST", premium="$2,000")
    update["additional_interests"] = [
        {
            "name": "Extracted Replacement",
            "address": "200 Other St",
            "interest_type": "Additional Insured",
        }
    ]
    result = review.save_reviewed(update, has_existing_policy=True)

    mock_db_session.expire_all()
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-INTEREST").one()
    assert result.success is True
    assert policy.premium == "$2,000"
    assert [
        (interest.name, interest.address, interest.interest_type)
        for interest in policy.additional_interests
    ] == [
        ("Manual Certificate Holder", "100 Main St", "Certificate Holder"),
        ("Extracted Replacement", "200 Other St", "Additional Insured"),
    ]
    assert (
        mock_db_session.query(PolicyRevision)
        .filter_by(policy_term_id=policy.policy_term_id)
        .count()
        == 2
    )


def test_late_equivalence_rolls_back_projection_and_side_tables(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-EQ")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-EQ").one()
    before = _mutation_counts(mock_db_session, policy.id)
    draft = draft_from_normalized_payload(
        {
            "tenant_id": int(policy.policy_term.tenant_id),
            "source": {"source_kind": SOURCE_KIND_DOCUMENT, "source_system": "extraction"},
            "policy": _payload("WRITER-EQ", premium="$3,000")["policy"],
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        }
    )

    def persist_mismatch(canonical_projection: dict) -> CanonicalProjectionResult:
        success, message = PolicyPersistenceService(mock_db_session).save_policy_from_extraction(
            _payload("WRITER-EQ", premium="$4,000"),
            commit=False,
        )
        mock_db_session.refresh(policy)
        return CanonicalProjectionResult(
            success=success,
            message=message,
            policy=policy,
            document=None,
        )

    with pytest.raises(ApplicationValidationError, match="not canonically equivalent"):
        CanonicalPolicyWriter(mock_db_session).write(
            draft,
            persist_mismatch,
            policy_term_id=int(policy.policy_term_id),
            existing_policy=policy,
        )

    mock_db_session.rollback()
    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-EQ").one()
    assert refreshed.premium == "$1,000"
    assert _mutation_counts(mock_db_session, refreshed.id) == before


def test_late_revision_failure_rolls_back_projection_history_and_provenance(
    mock_db_session, monkeypatch
):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-REVFAIL")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-REVFAIL").one()
    before = _mutation_counts(mock_db_session, policy.id)

    def boom(*args, **kwargs):
        raise RuntimeError("revision exploded")

    monkeypatch.setattr(PolicyRevisionService, "create_revision", boom)
    with pytest.raises(RuntimeError, match="revision exploded"):
        review.save_reviewed(
            _payload("WRITER-REVFAIL", premium="$2,000"),
            has_existing_policy=True,
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-REVFAIL").one()
    assert refreshed.premium == "$1,000"
    assert _mutation_counts(mock_db_session, refreshed.id) == before
    assert mock_db_session.query(AppEvent).filter_by(event_name="policy_save_failed").count() == 0
    assert mock_db_session.query(AuditEvent).filter_by(action="policy.save.failed").count() == 0


def test_late_equivalence_through_reviewed_save_commits_no_observability(
    mock_db_session, monkeypatch
):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-EQ-REV")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-EQ-REV").one()
    before = _mutation_counts(mock_db_session, policy.id)

    def persist_then_mismatch(self, draft, persist_projection, **kwargs):
        from core.canonical_policy import snapshot_from_draft, snapshot_to_policy_projection

        canonical_projection = snapshot_to_policy_projection(snapshot_from_draft(draft))
        result = persist_projection(canonical_projection)
        if not result.success:
            raise UnsuccessfulProjectionError(result.message or "")
        raise ApplicationValidationError(
            "persisted projection is not canonically equivalent to the requested draft"
        )

    monkeypatch.setattr(CanonicalPolicyWriter, "write", persist_then_mismatch)
    with pytest.raises(ApplicationValidationError, match="not canonically equivalent"):
        review.save_reviewed(
            _payload("WRITER-EQ-REV", premium="$2,000"),
            has_existing_policy=True,
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-EQ-REV").one()
    assert refreshed.premium == "$1,000"
    assert _mutation_counts(mock_db_session, refreshed.id) == before
    assert mock_db_session.query(AppEvent).filter_by(event_name="policy_save_failed").count() == 0
    assert mock_db_session.query(AuditEvent).filter_by(action="policy.save.failed").count() == 0


def test_reviewed_duplicate_create_leaves_all_tables_unchanged(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-DUP")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-DUP").one()
    before = _mutation_counts(mock_db_session, policy.id)
    before_premium = policy.premium

    result = review.save_reviewed(
        _payload("WRITER-DUP", premium="$2,000"),
        has_existing_policy=True,
        duplicate_action="create_new",
        commit=True,
    )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-DUP").one()
    assert result.success is False
    assert "Cannot create a new policy" in result.message
    assert result.updated_existing is False
    assert refreshed.premium == before_premium
    assert _mutation_counts(mock_db_session, refreshed.id) == before
    assert (
        mock_db_session.query(AppEvent)
        .filter_by(event_name="policy_save_skipped_duplicate")
        .count()
        == 0
    )
    assert mock_db_session.query(AppEvent).filter_by(event_name="policy_save_failed").count() == 0
    assert (
        mock_db_session.query(AuditEvent).filter_by(action="policy.save_skipped_duplicate").count()
        == 0
    )


def test_duplicate_create_persistence_sibling_writes_no_observability(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-DUP-SIB")).success is True
    before = _mutation_counts(mock_db_session)
    payload = _payload("WRITER-DUP-SIB", premium="$2,000")
    payload["_duplicate_action"] = "create_new"

    success, message = PolicyPersistenceService(mock_db_session).save_policy_from_extraction(
        payload,
        commit=True,
    )

    mock_db_session.expire_all()
    assert success is False
    assert "Cannot create a new policy" in message
    assert _mutation_counts(mock_db_session) == before
    assert (
        mock_db_session.query(AppEvent)
        .filter_by(event_name="policy_save_skipped_duplicate")
        .count()
        == 0
    )
    assert (
        mock_db_session.query(AuditEvent).filter_by(action="policy.save_skipped_duplicate").count()
        == 0
    )


def test_unsuccessful_update_after_scalar_history_mutation_rolls_back(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_full_payload("WRITER-SOFT-UPD")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-SOFT-UPD").one()
    child_vins = [row.vin for row in policy.vehicles]
    child_drivers = [row.full_name for row in policy.drivers]
    before = _mutation_counts(mock_db_session, policy.id)
    before_premium = policy.premium

    result = review.save_reviewed(
        _payload("WRITER-SOFT-UPD", premium="$9,999"),
        has_existing_policy=True,
        review_identity=ReviewIdentityDecision(confirm_customer_id=999_999),
        commit=True,
    )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-SOFT-UPD").one()
    assert result.success is False
    assert "not found" in result.message.lower()
    assert result.updated_existing is False
    assert refreshed.premium == before_premium
    assert [row.vin for row in refreshed.vehicles] == child_vins
    assert [row.full_name for row in refreshed.drivers] == child_drivers
    assert mock_db_session.query(PolicyRevision).count() == 1
    assert mock_db_session.query(PolicyRevision).one().revision_number == 1
    assert _mutation_counts(mock_db_session, refreshed.id) == before


def test_unsuccessful_create_after_master_term_creation_adds_no_rows(mock_db_session):
    before = _mutation_counts(mock_db_session)

    result = PolicyReviewService(mock_db_session).save_reviewed(
        _payload("WRITER-SOFT-CREATE"),
        review_identity=ReviewIdentityDecision(confirm_customer_id=999_999),
        commit=True,
    )

    mock_db_session.expire_all()
    assert result.success is False
    assert "not found" in result.message.lower()
    assert result.updated_existing is False
    assert mock_db_session.query(Policy).count() == 0
    assert mock_db_session.query(PolicyMaster).count() == 0
    assert mock_db_session.query(PolicyTerm).count() == 0
    assert mock_db_session.query(PolicyRevision).count() == 0
    assert _mutation_counts(mock_db_session) == before


def test_writer_unsuccessful_projection_raises_instead_of_returning(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-SOFT-WRITER")).success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-SOFT-WRITER").one()
    before = _mutation_counts(mock_db_session, policy.id)
    draft = draft_from_normalized_payload(
        {
            "tenant_id": int(policy.policy_term.tenant_id),
            "source": {"source_kind": SOURCE_KIND_DOCUMENT, "source_system": "extraction"},
            "policy": _payload("WRITER-SOFT-WRITER", premium="$9,999")["policy"],
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        }
    )

    def persist_false_after_mutation(canonical_projection: dict) -> CanonicalProjectionResult:
        policy.premium = "$9,999"
        mock_db_session.add(
            PolicyHistory(
                policy_id=policy.id,
                source="AI_Re-Extraction",
                event_type="AI_EXTRACTION",
                policy_version=2,
                changes=[{"field": "premium", "old_value": "$1,000", "new_value": "$9,999"}],
            )
        )
        mock_db_session.flush()
        return CanonicalProjectionResult(success=False, message="projection failed after mutation")

    with pytest.raises(UnsuccessfulProjectionError, match="projection failed after mutation"):
        CanonicalPolicyWriter(mock_db_session).write(
            draft,
            persist_false_after_mutation,
            policy_term_id=int(policy.policy_term_id),
            existing_policy=policy,
        )

    assert mock_db_session.query(PolicyHistory).filter_by(policy_id=policy.id).count() == 1
    mock_db_session.rollback()
    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="WRITER-SOFT-WRITER").one()
    assert refreshed.premium == "$1,000"
    assert _mutation_counts(mock_db_session, refreshed.id) == before


def test_reviewed_endorsement_stays_revision_free(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("WRITER-END-PARENT")).success is True
    before = mock_db_session.query(PolicyRevision).count()

    result = review.save_reviewed(
        {
            "policy_data_source": "endorsement_summary",
            "endorsement": {
                "parent_policy_number": "WRITER-END-PARENT",
                "endorsement_type": "vehicle_add",
                "changes_summary": "added a vehicle",
            },
        }
    )

    assert result.success is True
    assert mock_db_session.query(PolicyRevision).count() == before


def test_direct_bulk_and_relationship_paths_create_revisions(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    review = PolicyReviewService(mock_db_session)
    assert persistence.save_policy_from_extraction(_payload("WRITER-DIRECT"))[0] is True
    assert persistence.save_policy_from_extraction(_payload("WRITER-REL-OLD"))[0] is True
    assert (
        persistence.save_with_relationship(
            _payload("WRITER-REL-NEW"),
            mock_db_session.query(Policy).filter_by(policy_number="WRITER-REL-OLD").one().id,
            "related",
        )[0]
        is True
    )
    review.save_extracted_batch(
        [
            {"filename": "bulk.pdf", "data": _payload("WRITER-BULK")},
            {
                "filename": "manual-skip.pdf",
                "data": {"extractable": False, "message": "not a policy"},
            },
        ]
    )
    persistence.save_manual_policy_from_payload(
        {
            "policy_number": "WRITER-MANUAL",
            "carrier_name": "Manual Carrier",
            "insured_name": "Manual Insured LLC",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "policy_type": "commercial_auto",
        }
    )
    before = mock_db_session.query(PolicyRevision).count()
    persistence.save_endorsement_from_extraction(
        {
            "endorsement": {
                "parent_policy_number": "WRITER-DIRECT",
                "endorsement_type": "vehicle_add",
                "changes_summary": "added a vehicle",
            }
        }
    )

    # Direct, bulk, relationship, and manual saves now route through the canonical writer.
    # Endorsements remain revision-free.
    assert mock_db_session.query(PolicyRevision).count() == 5
    assert mock_db_session.query(PolicyRevision).count() == before


def test_commit_true_persists_and_commit_false_needs_uow(tmp_path):
    from core.database import Base, create_engine, get_session

    engine = create_engine(f"sqlite:///{tmp_path / 'writer-commit.db'}")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    result = PolicyReviewService(session).save_reviewed(_payload("WRITER-COMMIT"), commit=True)
    session.close()
    reopened = get_session(engine)
    assert result.success is True
    assert reopened.query(Policy).filter_by(policy_number="WRITER-COMMIT").count() == 1
    assert reopened.query(PolicyRevision).count() == 1
    reopened.close()

    with UnitOfWork(engine) as uow:
        pending = PolicyReviewService(uow.session).save_reviewed(
            _payload("WRITER-UOW"),
            commit=False,
        )
        assert pending.success is True
        assert uow.session.query(Policy).filter_by(policy_number="WRITER-UOW").count() == 1
        assert uow.session.query(PolicyRevision).count() == 2
    leftover = get_session(engine)
    assert leftover.query(Policy).filter_by(policy_number="WRITER-UOW").count() == 0
    assert leftover.query(PolicyRevision).count() == 1
    leftover.close()

    with UnitOfWork(engine) as uow:
        saved = PolicyReviewService(uow.session).save_reviewed(
            _payload("WRITER-UOW"),
            commit=False,
        )
        assert saved.success is True
        uow.commit()
    committed = get_session(engine)
    assert committed.query(Policy).filter_by(policy_number="WRITER-UOW").count() == 1
    assert committed.query(PolicyRevision).count() == 2
    committed.close()
    engine.dispose()


def test_commit_false_unsuccessful_projection_cannot_be_committed_via_uow(tmp_path):
    from core.database import Base, create_engine, get_session

    engine = create_engine(f"sqlite:///{tmp_path / 'writer-fail-uow.db'}")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    seeded = PolicyReviewService(session).save_reviewed(_payload("WRITER-UOW-FAIL"), commit=True)
    policy = session.query(Policy).filter_by(policy_number="WRITER-UOW-FAIL").one()
    before_premium = policy.premium
    before_history = session.query(PolicyHistory).filter_by(policy_id=policy.id).count()
    before_revisions = session.query(PolicyRevision).count()
    session.close()
    assert seeded.success is True

    with UnitOfWork(engine) as uow:
        with pytest.raises(UnsuccessfulProjectionError, match="not found"):
            PolicyReviewService(uow.session).save_reviewed(
                _payload("WRITER-UOW-FAIL", premium="$9,999"),
                has_existing_policy=True,
                review_identity=ReviewIdentityDecision(confirm_customer_id=999_999),
                commit=False,
            )
        dirty = uow.session.query(Policy).filter_by(policy_number="WRITER-UOW-FAIL").one()
        assert dirty.premium == before_premium
        assert (
            uow.session.query(PolicyHistory).filter_by(policy_id=dirty.id).count() == before_history
        )
        assert uow.committed is False

    leftover = get_session(engine)
    restored = leftover.query(Policy).filter_by(policy_number="WRITER-UOW-FAIL").one()
    assert restored.premium == before_premium
    assert leftover.query(PolicyHistory).filter_by(policy_id=restored.id).count() == before_history
    assert leftover.query(PolicyRevision).count() == before_revisions
    leftover.close()
    engine.dispose()


def test_reviewed_duplicate_create_commit_false_cannot_be_committed_via_uow(tmp_path):
    from core.database import Base, create_engine, get_session

    engine = create_engine(f"sqlite:///{tmp_path / 'writer-dup-uow.db'}")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    seeded = PolicyReviewService(session).save_reviewed(_payload("WRITER-DUP-UOW"), commit=True)
    before = _mutation_counts(session)
    session.close()
    assert seeded.success is True

    with UnitOfWork(engine) as uow:
        with pytest.raises(UnsuccessfulProjectionError, match="Cannot create a new policy"):
            PolicyReviewService(uow.session).save_reviewed(
                _payload("WRITER-DUP-UOW", premium="$2,000"),
                has_existing_policy=True,
                duplicate_action="create_new",
                commit=False,
            )
        assert (
            uow.session.query(AppEvent)
            .filter_by(event_name="policy_save_skipped_duplicate")
            .count()
            == 0
        )
        assert uow.session.query(AppEvent).filter_by(event_name="policy_save_failed").count() == 0
        uow.commit()

    leftover = get_session(engine)
    assert leftover.query(Policy).filter_by(policy_number="WRITER-DUP-UOW").count() == 1
    assert (
        leftover.query(Policy).filter_by(policy_number="WRITER-DUP-UOW").one().premium == "$1,000"
    )
    assert _mutation_counts(leftover) == before
    leftover.close()
    engine.dispose()


def _full_payload_with_extensions(policy_number: str = "WRITER-FULL-EXT") -> dict:
    payload = _full_payload(policy_number)
    payload["product_extensions"] = {"commercial_auto.fleet_rating": "A"}
    return payload


def test_reviewed_save_product_extensions_roundtrip(mock_db_session):
    """Durable product extensions survive session expiry and a revision 2 update."""
    review = PolicyReviewService(mock_db_session)
    created = review.save_reviewed(_full_payload_with_extensions("WRITER-EXT"))
    assert created.success is True

    first = mock_db_session.query(PolicyRevision).one()
    assert first.canonical_snapshot["product_extensions"] == {"commercial_auto.fleet_rating": "A"}
    assert first.canonical_snapshot["vehicles"]
    assert first.canonical_snapshot["drivers"]
    assert first.canonical_snapshot["coverages"]
    assert first.canonical_snapshot["additional_interests"]

    # Prove durable storage by reloading from the database before the update.
    mock_db_session.expire_all()
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-EXT").one()

    update = _payload("WRITER-EXT", premium="$1,250")
    update["product_extensions"] = {"commercial_auto.fleet_rating": "A"}
    update["vehicles"] = []
    update["drivers"] = []
    update["coverages"] = []
    update["additional_interests"] = []

    updated = review.save_reviewed(update, has_existing_policy=True)
    assert updated.success is True

    mock_db_session.expire_all()
    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-EXT").one()

    assert mock_db_session.query(Policy).filter_by(policy_number="WRITER-EXT").count() == 1
    assert mock_db_session.query(Vehicle).filter_by(policy_id=policy.id).count() == 1
    assert mock_db_session.query(Driver).filter_by(policy_id=policy.id).count() == 1
    assert mock_db_session.query(Coverage).filter_by(policy_id=policy.id).count() == 1
    assert mock_db_session.query(AdditionalInterest).filter_by(policy_id=policy.id).count() == 1

    revisions = (
        mock_db_session.query(PolicyRevision).order_by(PolicyRevision.revision_number.asc()).all()
    )
    assert [row.revision_number for row in revisions] == [1, 2]
    assert revisions[1].canonical_snapshot["vehicles"] == first.canonical_snapshot["vehicles"]
    assert revisions[1].canonical_snapshot["drivers"] == first.canonical_snapshot["drivers"]
    assert revisions[1].canonical_snapshot["coverages"] == first.canonical_snapshot["coverages"]
    assert [row["name"] for row in revisions[1].canonical_snapshot["additional_interests"]] == [
        "Bank Interest"
    ]
    assert revisions[1].canonical_snapshot["product_extensions"] == {
        "commercial_auto.fleet_rating": "A"
    }

    extras = json.loads(policy.extraction_extras or "{}")
    assert extras.get("product_extensions") == {"commercial_auto.fleet_rating": "A"}


def test_reviewed_save_preserves_extracted_field_and_run_provenance(mock_db_session):
    """Real public save_reviewed creates Document, ExtractedField, and run links."""
    review = PolicyReviewService(mock_db_session)
    digest = "ab" * 32
    run = ExtractionRun(
        tenant_id=1,
        correlation_id="provenance-run",
        document_sha256=digest,
        status="started",
    )
    mock_db_session.add(run)
    mock_db_session.flush()

    payload = _full_payload("WRITER-PROV")
    payload["product_extensions"] = {"commercial_auto.fleet_rating": "A"}
    payload["_extraction_run_id"] = run.id
    payload["_source_document_sha256"] = digest
    payload["_source_filename"] = "provenance-test.pdf"
    payload["_original_extraction_result"] = {
        "policy": {
            "policy_number": "RAW-PROV",
            "carrier_name": "Raw Carrier",
            "insured_name": "Raw Insured",
            "effective_date": "2025-12-01",
            "expiration_date": "2026-12-01",
            "premium": "$900",
            "field_confidences": {"policy_number": "high", "insured_name": "high"},
        },
        "field_evidence": {
            "policy_number": [{"source": "model_output", "page": 1}],
            "insured_name": [{"source": "ocr", "page": 1}],
            "coverages": [{"source": "model_output", "page": 2}],
        },
        "coverages": [
            {
                "coverage_code": "RAW-COMP",
                "family": "physical_damage",
                "type": "Comprehensive",
                "deductible": 500,
                "vehicle_vin": VALID_VIN,
            }
        ],
    }

    result = review.save_reviewed(payload)
    assert result.success is True

    policy = mock_db_session.query(Policy).filter_by(policy_number="WRITER-PROV").one()
    extras = json.loads(policy.extraction_extras or "{}")
    assert extras.get("product_extensions") == {"commercial_auto.fleet_rating": "A"}

    revisions = (
        mock_db_session.query(PolicyRevision).order_by(PolicyRevision.revision_number.asc()).all()
    )
    assert len(revisions) == 1
    revision = revisions[0]
    assert revision.source_extraction_run_id == run.id
    assert revision.source_document_id is not None

    document = mock_db_session.get(Document, revision.source_document_id)
    assert document is not None
    assert document.policy_id == policy.id
    assert document.policy_term_id == policy.policy_term_id
    assert document.sha256 == digest

    run = mock_db_session.get(ExtractionRun, run.id)
    assert run.document_id == document.id
    assert run.policy_id == policy.id

    fields = {
        f.field_name: f
        for f in mock_db_session.query(ExtractedField).filter_by(document_id=document.id).all()
    }
    assert "policy_number" in fields or "insured_name" in fields
    assert "coverages" in fields

    policy_number_field = fields.get("policy_number") or fields.get("insured_name")
    assert policy_number_field is not None
    assert policy_number_field.extraction_run_id == run.id
    assert policy_number_field.confidence is not None
    assert policy_number_field.provenance is not None
    assert policy_number_field.raw_value == {"value": "RAW-PROV"}
    assert policy_number_field.normalized_value == {"value": "WRITER-PROV"}

    coverages_field = fields["coverages"]
    assert coverages_field.extraction_run_id == run.id
    assert coverages_field.raw_value is not None
    assert coverages_field.normalized_value is not None
    assert any(item["coverage_code"] == "RAW-COMP" for item in coverages_field.raw_value["items"])
    assert any(
        item["coverage_code"] == "COMP" for item in coverages_field.normalized_value["items"]
    )

    assert (
        mock_db_session.query(DocumentLink)
        .filter_by(policy_revision_id=revision.id, document_id=document.id)
        .count()
        == 1
    )


def test_geico_zero_suffix_reupload_keeps_the_stored_number_and_is_a_noop(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    first = _payload("1234567890-00", carrier_name="GEICO")
    assert review.save_reviewed(copy.deepcopy(first)).success is True
    policy = mock_db_session.query(Policy).one()
    before = _counts(mock_db_session, policy.id)

    result = review.save_reviewed(
        copy.deepcopy(_payload("1234567890", carrier_name="GEICO")), has_existing_policy=True
    )

    assert result.success is True
    assert result.no_change is True
    assert mock_db_session.query(Policy).count() == 1
    assert mock_db_session.query(Policy).one().policy_number == "1234567890-00"
    assert _counts(mock_db_session, policy.id)["revisions"] == before["revisions"]


def test_geico_zero_suffix_update_with_real_changes_keeps_the_stored_number(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    assert (
        persistence.save_policy_from_extraction(_payload("1234567890", carrier_name="GEICO"))[0]
        is True
    )

    saved, _message = persistence.save_policy_from_extraction(
        _payload("1234567890-00", carrier_name="GEICO", premium="$2,000")
    )

    assert saved is True
    policy = mock_db_session.query(Policy).one()
    assert policy.policy_number == "1234567890"
    assert policy.premium == "$2,000"


def test_geico_zero_suffix_save_with_relationship_links_the_stored_policy(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    assert review.save_reviewed(_payload("1234567890-00", carrier_name="GEICO")).success is True
    assert review.save_reviewed(_payload("WRITER-PRIOR", carrier_name="GEICO")).success is True
    stored = mock_db_session.query(Policy).filter_by(policy_number="1234567890-00").one()
    prior = mock_db_session.query(Policy).filter_by(policy_number="WRITER-PRIOR").one()

    saved, _message = PolicyPersistenceService(mock_db_session).save_with_relationship(
        _payload("1234567890", carrier_name="GEICO", premium="$2,000"),
        prior.id,
        "renewal_of",
    )

    assert saved is True
    assert mock_db_session.query(Policy).count() == 2
    links = mock_db_session.query(PolicyRelationship).all()
    assert [(link.policy_id, link.related_policy_id) for link in links] == [(stored.id, prior.id)]
