from __future__ import annotations

from datetime import date, datetime, timedelta

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from core.audit import AuditActor, AuditService, current_audit_actor, sanitize_audit_metadata
from core.backup_bundle import export_telemetry_payload, merge_telemetry_payload
from core.database import AppEvent, AppUser, AuditEvent, Base, Policy, get_session, init_db
from tests.policy_app import PolicyService
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from core.telemetry import persist_event


def test_init_db_creates_audit_schema_and_indexes(tmp_path):
    engine = init_db(str(tmp_path / "audit_schema.db"))
    inspector = inspect(engine)
    assert "audit_events" in inspector.get_table_names()
    indexes = {idx["name"] for idx in inspector.get_indexes("audit_events")}
    assert "ix_audit_events_event_uuid" in indexes
    assert "ix_audit_events_actor_user_id" in indexes
    assert "ix_audit_events_action" in indexes
    assert "ix_audit_events_category" in indexes
    assert "ix_audit_events_object" in indexes


def test_audit_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    parent_tables = [table for table in Base.metadata.sorted_tables if table.name != "audit_events"]
    Base.metadata.create_all(engine, tables=parent_tables)
    migration_path = Path(__file__).parents[1] / "alembic" / "versions" / "d9e8f7a6b5c4_add_production_audit_events.py"
    spec = spec_from_file_location("audit_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        assert "audit_events" in inspect(connection).get_table_names()
        migration.downgrade()
        assert "audit_events" not in inspect(connection).get_table_names()


def test_audit_record_attributes_actor_and_sanitizes_metadata(mock_db_session):
    user = AppUser(email="Agent@TruckersNational.com", role="user", status="approved")
    mock_db_session.add(user)
    mock_db_session.commit()
    actor = AuditActor(user.id, user.email, user.role)

    event = AuditService(mock_db_session).record(
        "policy.manual_updated",
        category="policy",
        outcome="success",
        actor=actor,
        object_type="policy",
        object_id=42,
        metadata={
            "changed_fields": ["carrier_name", "vehicles", "bad field!"],
            "policy_number": "SECRET-123",
            "email": "recipient@example.com",
            "source": "manual",
        },
    )

    assert event is not None
    assert event.actor_user_id == user.id
    assert event.actor_email == "agent@truckersnational.com"
    assert event.metadata_json == {
        "changed_fields": ["carrier_name", "vehicles"],
        "source": "manual",
    }
    assert len(event.event_uuid) == 36


def test_current_audit_actor_ignores_password_fallback():
    assert current_audit_actor({"current_app_user_email": "password-user"}) is None
    actor = current_audit_actor(
        {
            "current_app_user_email": "OWNER@EXAMPLE.COM",
            "current_app_user": {"id": 7, "role": "admin"},
        }
    )
    assert actor == AuditActor(7, "owner@example.com", "admin")


def test_bulk_draft_audit_counts_are_allowlisted():
    assert sanitize_audit_metadata(
        {
            "prepared_count": 1,
            "queued_count": 2,
            "succeeded_count": 3,
            "failed_count": 4,
            "ambiguous_count": 5,
            "recipient": "secret@example.com",
        }
    ) == {
        "prepared_count": 1,
        "queued_count": 2,
        "succeeded_count": 3,
        "failed_count": 4,
        "ambiguous_count": 5,
    }


def test_job_failure_error_code_survives_sanitization():
    assert sanitize_audit_metadata(
        {
            "error_code": "extraction_api_key_missing",
            "attempt_count": 1,
            "error_message": "raw provider text with AIzaSecretValue123456789012345",
            "api_key": "AIzaSecretValue123456789012345",
            "storage_key": "extractions/abc/source.pdf",
        }
    ) == {
        "error_code": "extraction_api_key_missing",
        "attempt_count": 1,
    }


def test_audit_query_export_and_retention(mock_db_session):
    service = AuditService(mock_db_session)
    actor = AuditActor(None, "owner@example.com", "admin")
    old = service.record(
        "auth.login",
        category="authentication",
        outcome="success",
        actor=actor,
        timestamp=datetime.utcnow() - timedelta(days=400),
    )
    service.record(
        "coi.generated_single",
        category="coi",
        outcome="success",
        actor=actor,
        object_type="policy",
        object_id=12,
        metadata={"coi_type": "Certificate Holder"},
    )

    rows, total = service.query(
        start_date=date.today() - timedelta(days=2),
        actor_email="owner@example.com",
        category="coi",
        page=1,
        per_page=10,
    )
    assert total == 1
    assert rows[0].action == "coi.generated_single"
    exported = service.export_sanitized(category="coi").decode("utf-8")
    assert "owner@example.com" in exported
    assert "coi.generated_single" in exported

    assert old is not None
    old_uuid = old.event_uuid
    assert service.purge_expired(365) == 1
    assert mock_db_session.query(AuditEvent).filter_by(event_uuid=old_uuid).count() == 0


def test_policy_service_events_include_actor_and_changed_field_names(mock_db_session):
    user = AppUser(email="agent@example.com", role="user", status="approved")
    policy = Policy(policy_number="P-1", insured_name="Example Insured")
    mock_db_session.add_all([user, policy])
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    mock_db_session.commit()

    service = PolicyService(mock_db_session, actor=AuditActor(user.id, user.email, user.role))
    success, _ = service.update_policy(policy, {"carrier_name": "New Carrier"})

    assert success
    event = mock_db_session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
    assert event.actor_user_id == user.id
    assert event.object_id == str(policy.id)
    assert event.metadata_json["changed_fields"] == ["carrier_name"]
    assert "New Carrier" not in str(event.metadata_json)


def test_backup_payload_round_trips_audit_events_and_deduplicates(tmp_path):
    source_engine = init_db(str(tmp_path / "source.db"))
    source = get_session(source_engine)
    source_user = AppUser(email="owner@example.com", role="admin", status="approved")
    source.add(source_user)
    source.commit()
    AuditService(source).record(
        "admin.backup_exported",
        category="admin",
        outcome="success",
        actor=AuditActor(source_user.id, source_user.email, source_user.role),
    )
    payload = export_telemetry_payload(source)
    payload["audit_events"][0]["metadata_json"] = {
        "source": "backup",
        "access_token": "must-not-import",
        "policy_number": "must-not-import",
    }

    target_engine = init_db(str(tmp_path / "target.db"))
    target = get_session(target_engine)
    target_user = AppUser(email="owner@example.com", role="admin", status="approved")
    target.add(target_user)
    target.commit()

    first = merge_telemetry_payload(target, payload)
    second = merge_telemetry_payload(target, payload)

    assert first.imported_audit_events == 1
    assert second.skipped_audit_events == 1
    imported = target.query(AuditEvent).one()
    assert imported.actor_user_id == target_user.id
    assert imported.actor_email == "owner@example.com"
    assert imported.metadata_json == {"source": "backup"}
    source.close()
    target.close()


def test_backup_payload_merges_extraction_events_and_deduplicates(tmp_path):
    source_engine = init_db(str(tmp_path / "source.db"))
    source = get_session(source_engine)
    persist_event(
        source,
        "extraction_completed",
        category="extraction",
        status="success",
        correlation_id="extract_merge",
        duration_ms=321,
        metadata={"file_hash": "abc123def456", "source": "api"},
    )
    payload = export_telemetry_payload(source)

    target_engine = init_db(str(tmp_path / "target.db"))
    target = get_session(target_engine)

    first = merge_telemetry_payload(target, payload)
    second = merge_telemetry_payload(target, payload)

    assert first.imported_app_events == 1
    assert second.skipped_app_events == 1
    imported = target.query(AppEvent).one()
    assert imported.event_name == "extraction_completed"
    assert imported.category == "extraction"
    assert imported.status == "success"
    source.close()
    target.close()
