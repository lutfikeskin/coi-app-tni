"""Tests for unified new-policy finalize (manual + extraction)."""

from __future__ import annotations

from datetime import date

import pytest

import core.application.policy_persistence as policy_persistence_module
from core.application.errors import ApplicationValidationError, ConflictError
from core.application.policy_persistence import PolicyPersistenceService
from core.database import (
    AppEvent,
    AuditEvent,
    Document,
    DocumentLink,
    ExtractedField,
    Party,
    Policy,
    PolicyMaster,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
    PolicyTransaction,
)
from core.history_model import PolicyHistory
from tests.policy_app import PolicyService


def _extraction_payload(*, policy_number: str = "FIN-EXT-1") -> dict:
    return {
        "classification": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
        "policy": {
            "policy_number": policy_number,
            "carrier_name": "Finalize Carrier",
            "insured_name": "Finalize Logistics LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }


def test_manual_save_populates_enterprise_bridge_tables(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    payload = {
        "policy_number": "FIN-MAN-1",
        "carrier_name": "Manual Carrier",
        "insured_name": "Manual Insured LLC",
        "policy_type": "commercial_auto",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
    }

    success, message = persistence.save_manual_policy_from_payload(payload)

    saved = mock_db_session.query(Policy).filter_by(policy_number="FIN-MAN-1").one()
    assert success is True
    assert message == "Saved policy manually."
    assert saved.policy_master_id is not None
    assert saved.policy_term_id is not None
    assert mock_db_session.query(Document).filter_by(policy_id=saved.id).count() == 1
    assert (
        mock_db_session.query(PolicyTransaction)
        .filter_by(policy_term_id=saved.policy_term_id, transaction_type="issuance")
        .count()
        == 0
    )
    assert (
        mock_db_session.query(PolicyRevision)
        .filter_by(policy_term_id=saved.policy_term_id, change_kind="issuance")
        .count()
        == 1
    )
    assert mock_db_session.query(Party).count() >= 1


def test_extraction_save_populates_enterprise_bridge_tables(mock_db_session):
    svc = PolicyService(mock_db_session)
    success, message = svc.save_policy_from_extraction(
        _extraction_payload(policy_number="FIN-EXT-2")
    )

    saved = mock_db_session.query(Policy).filter_by(policy_number="FIN-EXT-2").one()
    assert success is True
    assert "Saved successfully" in message
    assert saved.policy_master_id is not None
    assert saved.policy_term_id is not None
    assert mock_db_session.query(PolicyMaster).filter_by(id=saved.policy_master_id).count() == 1
    assert mock_db_session.query(PolicyTerm).filter_by(id=saved.policy_term_id).count() == 1


def test_re_extraction_update_records_transaction_not_self_relationship(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = _extraction_payload(policy_number="FIN-REEXT-1")
    svc.save_policy_from_extraction(payload)

    updated_payload = _extraction_payload(policy_number="FIN-REEXT-1")
    updated_payload["policy"]["premium"] = "$9,999.00"
    success, _message = svc.save_policy_from_extraction(updated_payload)

    saved = mock_db_session.query(Policy).filter_by(policy_number="FIN-REEXT-1").one()
    assert success is True
    assert (
        mock_db_session.query(PolicyTransaction)
        .filter_by(policy_term_id=saved.policy_term_id, transaction_type="re_extraction")
        .count()
        == 0
    )
    assert (
        mock_db_session.query(PolicyRevision)
        .filter_by(policy_term_id=saved.policy_term_id, change_kind="re_extraction")
        .count()
        == 1
    )
    from core.database import PolicyRelationship

    self_links = (
        mock_db_session.query(PolicyRelationship)
        .filter(
            PolicyRelationship.policy_id == saved.id,
            PolicyRelationship.related_policy_id == saved.id,
        )
        .count()
    )
    assert self_links == 0


@pytest.mark.parametrize("commit", [True, False])
def test_zero_revision_manual_noop_rejects_before_any_mutation(mock_db_session, commit):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Zero Revision Carrier",
        policy_number_raw="ZERO-REV-1",
        policy_number_normalized="zero-rev-1",
        lob_code="commercial_auto",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(
        tenant_id=1,
        policy_master_id=master.id,
        term_sequence=1,
        term_status="active",
        currency="USD",
    )
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(
        policy_number="ZERO-REV-1",
        insured_name="Zero Revision Insured",
        carrier_name="Zero Revision Carrier",
        policy_master_id=master.id,
        policy_term_id=term.id,
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="latest policy revision is required"):
        PolicyPersistenceService(mock_db_session).update_policy(
            policy,
            {"insured_name": "Zero Revision Insured"},
            expected_version=1,
            commit=commit,
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="ZERO-REV-1").one()
    assert (refreshed.insured_name, refreshed.version) == (
        "Zero Revision Insured",
        1,
    )
    assert mock_db_session.query(PolicyRevision).count() == 0
    assert mock_db_session.query(PolicyHistory).count() == 0
    assert mock_db_session.query(PolicyTransaction).count() == 0
    assert mock_db_session.query(Document).count() == 0
    assert mock_db_session.query(AuditEvent).count() == 0
    assert mock_db_session.query(AppEvent).count() == 0


@pytest.mark.parametrize("commit", [True, False])
@pytest.mark.parametrize(
    "updated_data",
    [
        {"status": "Canceled"},
        {
            "policy": {
                "policy_status": "cancelled",
                "insured_name": "Changed Status Insured LLC",
            }
        },
        {"status": "Canceled", "vehicles": [{"vin": "TESTVIN"}]},
        {"policy_status": "cancelled", "vehicles": [{"vin": "TESTVIN"}]},
        {"status": "Canceled", "drivers": [{"name": "Test Driver"}]},
        {"policy_status": "cancelled", "drivers": [{"name": "Test Driver"}]},
        {"status": "Canceled", "coverages": [{"coverage_code": "TEST"}]},
        {"policy_status": "cancelled", "coverages": [{"coverage_code": "TEST"}]},
        {"status": "Canceled", "additional_interests": [{"name": "Test Interest"}]},
        {
            "policy_status": "cancelled",
            "additional_interests": [{"name": "Test Interest"}],
        },
    ],
    ids=[
        "status-only",
        "nested-mixed-lifecycle-and-canonical",
        "top-status-with-vehicles",
        "top-policy-status-with-vehicles",
        "top-status-with-drivers",
        "top-policy-status-with-drivers",
        "top-status-with-coverages",
        "top-policy-status-with-coverages",
        "top-status-with-additional-interests",
        "top-policy-status-with-additional-interests",
    ],
)
def test_manual_lifecycle_status_edit_is_atomically_rejected(
    mock_db_session, monkeypatch, commit, updated_data
):
    persistence = PolicyPersistenceService(mock_db_session)
    success, _ = persistence.save_manual_policy_from_payload(
        {
            "policy_number": "STATUS-EDIT-1",
            "carrier_name": "Status Carrier",
            "insured_name": "Status Insured LLC",
            "policy_type": "commercial_auto",
        }
    )
    assert success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="STATUS-EDIT-1").one()
    original_projection = (
        policy.status,
        policy.policy_status,
        policy.insured_name,
        policy.version,
    )
    before_counts = {
        "revisions": mock_db_session.query(PolicyRevision).count(),
        "revision_changes": mock_db_session.query(PolicyRevisionChange).count(),
        "history": mock_db_session.query(PolicyHistory).count(),
        "transactions": mock_db_session.query(PolicyTransaction).count(),
        "documents": mock_db_session.query(Document).count(),
        "document_links": mock_db_session.query(DocumentLink).count(),
        "extracted_fields": mock_db_session.query(ExtractedField).count(),
        "masters": mock_db_session.query(PolicyMaster).count(),
        "terms": mock_db_session.query(PolicyTerm).count(),
        "audit": mock_db_session.query(AuditEvent).count(),
        "telemetry": mock_db_session.query(AppEvent).count(),
    }

    def fail_if_savepoint_entered(_session):
        raise AssertionError("lifecycle guard must reject before savepoint")

    monkeypatch.setattr(policy_persistence_module, "write_savepoint", fail_if_savepoint_entered)

    with pytest.raises(
        ApplicationValidationError,
        match="lifecycle status edits must use the policy lifecycle authority",
    ):
        persistence.update_policy(
            policy,
            updated_data,
            expected_version=policy.version,
            commit=commit,
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="STATUS-EDIT-1").one()
    assert (
        refreshed.status,
        refreshed.policy_status,
        refreshed.insured_name,
        refreshed.version,
    ) == original_projection
    assert {
        "revisions": mock_db_session.query(PolicyRevision).count(),
        "revision_changes": mock_db_session.query(PolicyRevisionChange).count(),
        "history": mock_db_session.query(PolicyHistory).count(),
        "transactions": mock_db_session.query(PolicyTransaction).count(),
        "documents": mock_db_session.query(Document).count(),
        "document_links": mock_db_session.query(DocumentLink).count(),
        "extracted_fields": mock_db_session.query(ExtractedField).count(),
        "masters": mock_db_session.query(PolicyMaster).count(),
        "terms": mock_db_session.query(PolicyTerm).count(),
        "audit": mock_db_session.query(AuditEvent).count(),
        "telemetry": mock_db_session.query(AppEvent).count(),
    } == before_counts


def test_manual_update_requires_policy_revision_baseline(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    policy = Policy(
        policy_number="MAN-EDIT-1",
        carrier_name="Edit Carrier",
        insured_name="Edit Insured LLC",
        policy_type="commercial_auto",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    assert policy.policy_master_id is None

    with pytest.raises(ConflictError, match="latest policy revision is required"):
        persistence.update_policy(
            policy,
            {
                "policy": {
                    "premium": "$1,200.00",
                }
            },
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="MAN-EDIT-1").one()
    assert refreshed.premium is None
    assert refreshed.policy_master_id is None
    assert refreshed.policy_term_id is None
    assert mock_db_session.query(PolicyTransaction).count() == 0


def test_is_commercial_payload_uses_product_registry_lines_kind(mock_db_session, monkeypatch):
    import dataclasses

    import policyextract.registry as registry_package
    from policyextract.catalog import CATALOG_VERSION, iter_families
    from policyextract.registry import build_registry, default_manifest_sources

    persistence = PolicyPersistenceService(mock_db_session)

    # Default registry preserves exact behavior for CA, PA, legacy stubs, and blank.
    assert persistence._is_commercial_payload(Policy(policy_type="commercial_auto"), {}) is True
    assert persistence._is_commercial_payload(Policy(policy_type="personal_auto"), {}) is False
    assert persistence._is_commercial_payload(Policy(policy_type=""), {}) is False
    assert persistence._is_commercial_payload(Policy(policy_type=None), {}) is False
    for stub_type in (
        "general_liability",
        "bop",
        "commercial_package",
        "umbrella",
        "motor_truck_cargo",
        "unknown",
    ):
        assert persistence._is_commercial_payload(Policy(policy_type=stub_type), {}) is True, (
            stub_type
        )
        assert (
            persistence._is_commercial_payload(
                Policy(policy_type=None), {"classification": {"policy_type": stub_type}}
            )
            is True
        ), stub_type

    # Flipping lines_kind / schema_family in the product registry changes
    # _is_commercial_payload without any hardcoded product_id comparison.
    def _edit_manifest(manifest):
        if manifest.product_id == "personal_auto":
            return dataclasses.replace(
                manifest,
                lines=tuple(
                    dataclasses.replace(line, lines_kind="commercial") for line in manifest.lines
                ),
            )
        if manifest.product_id == "commercial_auto":
            return dataclasses.replace(
                manifest,
                lines=tuple(
                    dataclasses.replace(line, lines_kind="personal") for line in manifest.lines
                ),
            )
        return manifest

    sources = [
        (module, tuple(_edit_manifest(manifest) for manifest in manifests))
        for module, manifests in default_manifest_sources()
    ]
    custom_registry = build_registry(iter_families(), sources, catalog_version=CATALOG_VERSION)
    monkeypatch.setattr(registry_package, "default_registry", lambda: custom_registry)

    assert persistence._is_commercial_payload(Policy(policy_type="personal_auto"), {}) is True
    assert persistence._is_commercial_payload(Policy(policy_type="commercial_auto"), {}) is False
    # Legacy stubs inherit their schema family's lines_kind (now personal).
    assert persistence._is_commercial_payload(Policy(policy_type="umbrella"), {}) is False


def test_direct_extraction_save_rejects_missing_policy_number_without_integrity_error(
    mock_db_session,
):
    from core.application.errors import ApplicationValidationError

    persistence = PolicyPersistenceService(mock_db_session)
    payload = _extraction_payload(policy_number="")
    payload["classification"] = {"policy_type": "commercial_auto", "document_type": "unknown"}
    payload["policy"]["document_type"] = "unknown"

    with pytest.raises(ApplicationValidationError) as exc:
        persistence.save_policy_from_extraction(payload)
    assert any(err.code == "MISSING_POLICY_NUMBER" for err in exc.value.field_errors)
    assert mock_db_session.query(Policy).count() == 0

    # A non-empty punctuation-only value bypasses presence checks but normalizes empty.
    punct_payload = _extraction_payload(policy_number="---")
    punct_payload["classification"] = {"policy_type": "commercial_auto", "document_type": "unknown"}
    punct_payload["policy"]["document_type"] = "unknown"
    success, message = persistence.save_policy_from_extraction(punct_payload)
    assert success is False
    assert "policy number" in message.lower()
    assert mock_db_session.query(Policy).count() == 0
