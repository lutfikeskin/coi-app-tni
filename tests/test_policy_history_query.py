from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

import pytest

from core.application.policy_query import PolicyQueryService
from core.canonical_policy import SNAPSHOT_VERSION
from core.database import Policy
from core.history_model import PolicyHistory


def test_policy_history_query_is_detached_ordered_and_paginated(mock_db_session):
    policy = Policy(policy_number="HIST-1", insured_name="History LLC")
    other = Policy(policy_number="HIST-2", insured_name="Other LLC")
    mock_db_session.add_all([policy, other])
    mock_db_session.flush()
    now = datetime.utcnow()
    for index in range(12):
        mock_db_session.add(
            PolicyHistory(
                policy_id=policy.id,
                timestamp=now - timedelta(minutes=index),
                source="Manual_Edit",
                event_type="MANUAL_EDIT",
                policy_version=index + 1,
                changes=[
                    {
                        "field": "insured_name",
                        "old_value": f"old-{index}",
                        "new_value": f"new-{index}",
                    }
                ],
            )
        )
    mock_db_session.add(
        PolicyHistory(
            policy_id=other.id,
            timestamp=now + timedelta(minutes=1),
            source="Manual_Edit",
            event_type="MANUAL_EDIT",
            policy_version=1,
            changes=[],
        )
    )
    mock_db_session.commit()

    first = PolicyQueryService(mock_db_session).list_policy_history(policy.id, page=1, page_size=10)
    second = PolicyQueryService(mock_db_session).list_policy_history(
        policy.id, page=2, page_size=10
    )

    assert first is not None and second is not None
    assert first.total_items == 12
    assert first.total_pages == 2
    assert [item.policy_version for item in first.items] == list(range(1, 11))
    assert [item.policy_version for item in second.items] == [11, 12]
    assert isinstance(first.items[0].changes, tuple)
    assert first.items[0].changes[0].new_value == "new-0"


def test_policy_history_query_classifies_bitrix_premium_only_entries(mock_db_session):
    policy = Policy(policy_number="HIST-BITRIX-1", insured_name="Bitrix History LLC")
    mock_db_session.add(policy)
    mock_db_session.flush()
    mock_db_session.add_all(
        [
            PolicyHistory(
                policy_id=policy.id,
                timestamp=datetime.utcnow(),
                source="Bitrix_Premium_Import",
                event_type="BITRIX_PREMIUM_IMPORT",
                policy_version=2,
                changes=[
                    {"field": "premium", "old_value": "$100.00", "new_value": "$125.00"},
                    {"field": "premium_amount", "old_value": "100", "new_value": "125"},
                    {"field": "premium_currency", "old_value": "USD", "new_value": "USD"},
                    {"field": "premium_source", "old_value": None, "new_value": "bitrix"},
                ],
            ),
            PolicyHistory(
                policy_id=policy.id,
                timestamp=datetime.utcnow() - timedelta(minutes=1),
                source="Bitrix_Premium_Import",
                event_type="BITRIX_PREMIUM_IMPORT",
                policy_version=3,
                changes=[
                    {"field": "premium", "old_value": "$125.00", "new_value": "$150.00"},
                    {"field": "carrier_name", "old_value": "Old", "new_value": "New"},
                ],
            ),
        ]
    )
    mock_db_session.commit()

    result = PolicyQueryService(mock_db_session).list_policy_history(policy.id)

    assert result is not None
    assert result.items[0].display_kind == "bitrix_premium_sync"
    assert result.items[1].display_kind == "material_change"
    assert len(result.items[0].changes) == 4


def test_policy_history_query_validates_bounds_and_missing_policy(mock_db_session):
    service = PolicyQueryService(mock_db_session)

    assert service.list_policy_history(999999) is None
    with pytest.raises(ValueError, match="page must"):
        service.list_policy_history(1, page=0)
    with pytest.raises(ValueError, match="page_size"):
        service.list_policy_history(1, page_size=101)


from core.application.errors import ApplicationValidationError, ConflictError
from core.database import (
    PolicyMaster,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
)


def _canonical_test_content(snapshot):
    """Fill sparse test snapshots into the persisted canonical v1 shape."""
    if not isinstance(snapshot, dict):
        return snapshot
    content = {
        "identity": {
            "policy_number": "REVISIONTEST",
            "carrier_name": None,
            "underwriter_name": None,
            "naic_number": None,
            "account_type": None,
            "state": None,
            "financial_responsibility_name": None,
        },
        "term": {"effective_date": None, "expiration_date": None},
        "named_insured": {
            "insured_name": None,
            "business_name": None,
            "insured_address": None,
            "insured_city": None,
            "insured_state_code": None,
            "insured_zip": None,
        },
        "premium": {"amount": None, "currency": None, "display": None},
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
        "product_extensions": {},
    }
    for key, value in snapshot.items():
        if isinstance(value, dict) and isinstance(content.get(key), dict):
            content[key].update(value)
        else:
            content[key] = value
    return content


def _make_revision(
    session,
    term,
    number,
    snapshot,
    previous_id,
    change_kind,
    paths=None,
    *,
    source_kind: str | None = None,
):
    snapshot = _canonical_test_content(snapshot) if isinstance(snapshot, dict) else snapshot
    content_hash = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    revision = PolicyRevision(
        tenant_id=int(term.tenant_id),
        policy_term_id=int(term.id),
        revision_number=number,
        previous_revision_id=previous_id,
        snapshot_schema_version=SNAPSHOT_VERSION,
        canonical_snapshot=snapshot,
        content_hash=content_hash,
        change_kind=change_kind,
        recorded_at=datetime.utcnow() - timedelta(minutes=10 - number),
        source_kind=source_kind if source_kind is not None else change_kind,
    )
    session.add(revision)
    session.flush()
    change = PolicyRevisionChange(
        tenant_id=int(term.tenant_id),
        policy_term_id=int(term.id),
        from_revision_id=previous_id,
        to_revision_id=revision.id,
        changed_paths=paths if paths is not None else ["$"],
        change_summary_json=json.dumps(
            {
                "initial": previous_id is None,
                "changed_path_count": len(paths) if paths is not None else 1,
            }
        ),
    )
    session.add(change)
    session.flush()
    return revision


def test_revision_history_derives_tenant_from_term_master(mock_db_session):
    master = PolicyMaster(
        tenant_id=2,
        carrier_name="Carrier",
        policy_number_raw="REV-1",
        policy_number_normalized="rev-1",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=2, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(policy_number="REV-1", policy_term_id=term.id, policy_master_id=master.id)
    mock_db_session.add(policy)
    mock_db_session.flush()

    _make_revision(
        mock_db_session, term, 1, {"identity": {"carrier_name": "Carrier"}}, None, "issuance", ["$"]
    )
    result = PolicyQueryService(mock_db_session).list_policy_history(policy.id)

    assert result is not None
    assert result.total_items == 1
    assert result.items[0].policy_version == 1
    assert result.items[0].event_type == "ISSUANCE"


def test_revision_history_rejects_cross_tenant_master(mock_db_session):
    master = PolicyMaster(
        tenant_id=2,
        carrier_name="Carrier",
        policy_number_raw="REV-X",
        policy_number_normalized="rev-x",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(policy_number="REV-X", policy_term_id=term.id, policy_master_id=master.id)
    mock_db_session.add(policy)
    mock_db_session.flush()

    _make_revision(
        mock_db_session, term, 1, {"identity": {"carrier_name": "Carrier"}}, None, "issuance", ["$"]
    )
    with pytest.raises(ApplicationValidationError, match="does not match the policy master"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)


def test_revision_history_paginates_and_resolves_page_boundary_predecessor(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw="REV-PAGE",
        policy_number_normalized="rev-page",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(policy_number="REV-PAGE", policy_term_id=term.id, policy_master_id=master.id)
    mock_db_session.add(policy)
    mock_db_session.flush()

    first = _make_revision(
        mock_db_session, term, 1, {"identity": {"carrier_name": "A"}}, None, "issuance", ["$"]
    )
    second = _make_revision(
        mock_db_session,
        term,
        2,
        {"identity": {"carrier_name": "B"}},
        first.id,
        "manual_edit",
        ["identity.carrier_name"],
    )
    third = _make_revision(
        mock_db_session,
        term,
        3,
        {"identity": {"carrier_name": "C"}},
        second.id,
        "re_extraction",
        ["identity.carrier_name"],
    )
    mock_db_session.add(
        PolicyHistory(
            policy_id=policy.id,
            timestamp=datetime.utcnow() + timedelta(minutes=1),
            source="legacy",
            event_type="LEGACY",
            policy_version=99,
            changes=[{"field": "legacy", "old_value": "old", "new_value": "new"}],
        )
    )
    mock_db_session.commit()

    result = PolicyQueryService(mock_db_session).list_policy_history(policy.id, page=1, page_size=2)

    assert result.total_items == 4
    assert len(result.items) == 2
    # Newest first: legacy operational event, then revision #3.
    assert result.items[0].event_type == "LEGACY"
    assert result.items[0].entry_key.startswith("legacy:")
    assert result.items[1].policy_version == 3
    assert result.items[1].entry_key.startswith("revision:")
    # Page 2 keeps revision predecessor resolution for remaining revisions.
    page2 = PolicyQueryService(mock_db_session).list_policy_history(policy.id, page=2, page_size=2)
    assert len(page2.items) == 2
    assert page2.items[0].policy_version == 2
    assert page2.items[1].policy_version == 1


def test_merged_history_hides_synthetic_import_backfill(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw="REV-BACKFILL",
        policy_number_normalized="rev-backfill",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(
        policy_number="REV-BACKFILL",
        policy_term_id=term.id,
        policy_master_id=master.id,
    )
    mock_db_session.add(policy)
    mock_db_session.flush()
    _make_revision(
        mock_db_session,
        term,
        1,
        {"identity": {"carrier_name": "Carrier"}},
        None,
        "backfill",
        ["$"],
        source_kind="import",
    )
    mock_db_session.add(
        PolicyHistory(
            policy_id=policy.id,
            timestamp=datetime.utcnow(),
            source="AI_Extraction",
            event_type="AI_EXTRACTION",
            policy_version=1,
            changes=[{"field": "carrier_name", "old_value": None, "new_value": "Carrier"}],
        )
    )
    mock_db_session.commit()

    result = PolicyQueryService(mock_db_session).list_policy_history(policy.id)

    assert result is not None
    assert result.total_items == 1
    assert result.items[0].event_type == "AI_EXTRACTION"
    assert result.items[0].entry_key.startswith("legacy:")


def test_revision_only_history_keeps_import_backfill_when_no_legacy(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw="REV-ONLY-BF",
        policy_number_normalized="rev-only-bf",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(
        policy_number="REV-ONLY-BF",
        policy_term_id=term.id,
        policy_master_id=master.id,
    )
    mock_db_session.add(policy)
    mock_db_session.flush()
    _make_revision(
        mock_db_session,
        term,
        1,
        {"identity": {"carrier_name": "Carrier"}},
        None,
        "backfill",
        ["$"],
        source_kind="import",
    )
    mock_db_session.commit()

    result = PolicyQueryService(mock_db_session).list_policy_history(policy.id)

    assert result is not None
    assert result.total_items == 1
    assert result.items[0].event_type == "BACKFILL"
    assert result.items[0].entry_key.startswith("revision:")


def test_revision_history_fails_closed_on_missing_change_row(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw="REV-MISSING",
        policy_number_normalized="rev-missing",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(policy_number="REV-MISSING", policy_term_id=term.id, policy_master_id=master.id)
    mock_db_session.add(policy)
    mock_db_session.flush()

    snapshot = _canonical_test_content({"identity": {"carrier_name": "Carrier"}})
    revision = PolicyRevision(
        tenant_id=1,
        policy_term_id=term.id,
        revision_number=1,
        previous_revision_id=None,
        snapshot_schema_version=SNAPSHOT_VERSION,
        canonical_snapshot=snapshot,
        content_hash=hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest(),
        change_kind="issuance",
        recorded_at=datetime.utcnow(),
        source_kind="issuance",
    )
    mock_db_session.add(revision)
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="missing its change metadata"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)


def test_revision_history_fails_closed_on_predecessor_mismatch(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw="REV-CHAIN",
        policy_number_normalized="rev-chain",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(policy_number="REV-CHAIN", policy_term_id=term.id, policy_master_id=master.id)
    mock_db_session.add(policy)
    mock_db_session.flush()

    first = _make_revision(
        mock_db_session, term, 1, {"identity": {"carrier_name": "A"}}, None, "issuance", ["$"]
    )
    second = PolicyRevision(
        tenant_id=1,
        policy_term_id=term.id,
        revision_number=2,
        previous_revision_id=first.id,
        snapshot_schema_version=SNAPSHOT_VERSION,
        canonical_snapshot=_canonical_test_content({"identity": {"carrier_name": "B"}}),
        content_hash=hashlib.sha256(
            json.dumps(
                _canonical_test_content({"identity": {"carrier_name": "B"}}),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode()
        ).hexdigest(),
        change_kind="manual_edit",
        recorded_at=datetime.utcnow(),
        source_kind="manual_edit",
    )
    mock_db_session.add(second)
    mock_db_session.flush()
    # Change row points to a different predecessor.
    change = PolicyRevisionChange(
        tenant_id=1,
        policy_term_id=term.id,
        from_revision_id=None,
        to_revision_id=second.id,
        changed_paths=["identity.carrier_name"],
        change_summary_json=json.dumps({"initial": False, "changed_path_count": 1}),
    )
    mock_db_session.add(change)
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="predecessor chain is inconsistent"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)


def _revision_history_policy(session, policy_number="REV-CORRUPT"):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw=policy_number,
        policy_number_normalized=policy_number.lower(),
        lob_code="ca",
    )
    session.add(master)
    session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    session.add(term)
    session.flush()
    policy = Policy(
        policy_number=policy_number,
        policy_term_id=term.id,
        policy_master_id=master.id,
    )
    session.add(policy)
    session.flush()
    revision = _make_revision(
        session,
        term,
        1,
        {"identity": {"carrier_name": "Carrier"}},
        None,
        "issuance",
        ["$"],
    )
    session.commit()
    return policy, revision


def test_revision_history_fails_closed_on_malformed_snapshot(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw="REV-BAD",
        policy_number_normalized="rev-bad",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(policy_number="REV-BAD", policy_term_id=term.id, policy_master_id=master.id)
    mock_db_session.add(policy)
    mock_db_session.flush()

    _make_revision(mock_db_session, term, 1, ["not", "a", "mapping"], None, "issuance", ["$"])
    with pytest.raises(ConflictError, match="snapshot is malformed"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)


def test_revision_history_rejects_mapping_shaped_snapshot_corruption(mock_db_session):
    policy, revision = _revision_history_policy(mock_db_session, "REV-MAPPING-BAD")
    corrupted = dict(revision.canonical_snapshot)
    corrupted["vehicles"] = {"not": "a collection"}
    revision.canonical_snapshot = corrupted
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="snapshot is malformed"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)


def test_revision_history_rejects_snapshot_schema_mismatch(mock_db_session):
    policy, revision = _revision_history_policy(mock_db_session, "REV-SCHEMA-BAD")
    revision.snapshot_schema_version = "canonical-policy-snapshot/v0"
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="unsupported snapshot schema version"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)


def test_revision_history_rejects_snapshot_hash_mismatch(mock_db_session):
    policy, revision = _revision_history_policy(mock_db_session, "REV-HASH-BAD")
    revision.content_hash = "0" * 64
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="content hash"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)


def test_revision_history_rejects_missing_changed_paths(mock_db_session):
    master = PolicyMaster(
        tenant_id=1,
        carrier_name="Carrier",
        policy_number_raw="REV-PATHS-BAD",
        policy_number_normalized="rev-paths-bad",
        lob_code="ca",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(tenant_id=1, policy_master_id=master.id, term_sequence=1)
    mock_db_session.add(term)
    mock_db_session.flush()
    policy = Policy(
        policy_number="REV-PATHS-BAD",
        policy_term_id=term.id,
        policy_master_id=master.id,
    )
    mock_db_session.add(policy)
    mock_db_session.flush()
    _make_revision(
        mock_db_session,
        term,
        1,
        {"identity": {"carrier_name": "Carrier"}},
        None,
        "issuance",
        [],
    )
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="missing changed paths"):
        PolicyQueryService(mock_db_session).list_policy_history(policy.id)
