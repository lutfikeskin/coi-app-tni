from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta

from core.application.telemetry_queries import build_window, coi_stats, extraction_stats
from core.application.usage_service import UsageService
from core.database import ApiUsage, AppEvent, get_session, init_db
from core.telemetry import TelemetryService, persist_event, private_hash, redact_payload


def test_private_hash_is_keyed_by_the_salt_and_wider_than_32_bits(monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SALT", "salt-one")
    first = private_hash("POL-12345")
    assert len(first) == 16
    assert first == hmac.new(b"salt-one", b"POL-12345", hashlib.sha256).hexdigest()[:16]
    assert first != hashlib.sha256(b"salt-one:POL-12345").hexdigest()[:16]
    assert (
        private_hash("POL-12345", length=32)
        == hmac.new(b"salt-one", b"POL-12345", hashlib.sha256).hexdigest()[:32]
    )

    monkeypatch.setenv("TELEMETRY_HASH_SALT", "salt-two")
    assert private_hash("POL-12345") != first
    assert private_hash(12345) == private_hash("12345")

    redacted = redact_payload(
        {"policy_number": "POL-12345", "vin": "1HGCM82633A004352", "address": "1 Main St"}
    )
    assert redacted["policy_number"] == f"policy#{private_hash('POL-12345')}"
    assert redacted["vin"] == f"vin#{private_hash('1HGCM82633A004352')}"
    assert redacted["address"] == f"addr#{private_hash('1 Main St')}"
    assert all(len(value.split("#", 1)[1]) == 16 for value in redacted.values())


def test_redact_payload_masks_sensitive_fields(monkeypatch):
    monkeypatch.setenv("TELEMETRY_HASH_SALT", "test-salt")
    payload = {
        "api_key": "AIzaSyExampleSecretValue",
        "policy_number": "POL-12345",
        "vin": "1HGCM82633A004352",
        "insured_name": "Jane Doe",
        "nested": {"email": "jane@example.com"},
    }

    redacted = redact_payload(payload)

    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["policy_number"].startswith("policy#")
    assert redacted["vin"].startswith("vin#")
    assert redacted["insured_name"].startswith("name#")
    assert redacted["nested"]["email"] == "[REDACTED]"
    assert redacted["policy_number"] == f"policy#{private_hash('POL-12345')}"


def test_redact_payload_preserves_operational_hashes():
    redacted = redact_payload({"file_hash": "abcdef123456", "layout_fingerprint": "layout-v1"})
    assert redacted["file_hash"] == "abcdef123456"
    assert redacted["layout_fingerprint"] == "layout-v1"


def test_telemetry_service_records_event_with_redacted_metadata(tmp_path):
    db_path = tmp_path / "telemetry.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    telemetry = TelemetryService(session)

    telemetry.record_event(
        "coi_generated_single",
        category="coi",
        status="success",
        correlation_id="coi_123",
        object_type="policy",
        object_id="42",
        count_value=1,
        message="failure for jane@example.com on policy POL-12345",
        metadata={
            "policy_number": "POL-12345",
            "holder_name": "Jane Doe",
            "output_bytes": 2048,
        },
    )

    event = session.query(AppEvent).one()
    assert event.event_name == "coi_generated_single"
    assert event.category == "coi"
    assert event.status == "success"
    assert event.correlation_id == "coi_123"
    assert event.object_type == "policy"
    assert event.object_id == "42"
    assert event.count_value == 1
    assert event.message == "failure for [EMAIL] on policy [ID]"
    assert event.metadata_json["policy_number"].startswith("policy#")
    assert event.metadata_json["holder_name"].startswith("name#")
    assert event.metadata_json["output_bytes"] == 2048

    session.close()


def test_telemetry_retention_and_summary(tmp_path):
    db_path = tmp_path / "retention.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    telemetry = TelemetryService(session)

    old_event = AppEvent(
        event_name="old_event",
        category="test",
        status="success",
        timestamp=datetime.utcnow() - timedelta(days=120),
    )
    session.add(old_event)
    session.commit()
    telemetry.record_event(
        "new_event",
        category="test",
        status="success",
        count_value=3,
    )

    deleted = telemetry.purge_old_events(retention_days=90)
    summary = telemetry.get_event_summary(days=30)

    assert deleted == 1
    assert session.query(AppEvent).filter_by(event_name="old_event").count() == 0
    assert any(row["event_name"] == "new_event" and row["count_value"] == 3 for row in summary)
    session.close()


def test_telemetry_coi_stats_counts_bulk_generated_files(tmp_path):
    db_path = tmp_path / "coi_counts.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    telemetry = TelemetryService(session)

    telemetry.record_event(
        "coi_generated_single",
        category="coi",
        status="success",
        count_value=1,
    )
    telemetry.record_event(
        "coi_generated_bulk",
        category="coi",
        status="success",
        count_value=1,
        metadata={"generated_count": 20, "requested_count": 20},
    )

    stats = coi_stats(session, build_window("Last 30 days"))

    assert stats["single"] == 1
    assert stats["bulk"] == 20
    assert stats["total"] == 21
    session.close()


def test_persist_event_writes_matching_app_event(tmp_path):
    db_path = tmp_path / "persist.db"
    engine = init_db(str(db_path))
    session = get_session(engine)

    persist_event(
        session,
        "extraction_completed",
        category="extraction",
        correlation_id="extract_abc",
        status="success",
        duration_ms=250,
        metadata={"file_hash": "abc123", "source": "api"},
    )

    event = session.query(AppEvent).one()
    assert event.event_name == "extraction_completed"
    assert event.category == "extraction"
    assert event.status == "success"
    assert event.correlation_id == "extract_abc"
    assert event.duration_ms == 250
    assert event.metadata_json == {"file_hash": "abc123", "source": "api"}
    session.close()


def test_extraction_stats_counts_persisted_events(tmp_path):
    db_path = tmp_path / "extraction_stats.db"
    engine = init_db(str(db_path))
    session = get_session(engine)

    persist_event(
        session,
        "extraction_started",
        category="extraction",
        status="started",
        correlation_id="extract_1",
        metadata={"file_hash": "hash1"},
    )
    persist_event(
        session,
        "extraction_completed",
        category="extraction",
        status="success",
        correlation_id="extract_1",
        duration_ms=100,
        metadata={"file_hash": "hash1", "source": "api"},
    )
    persist_event(
        session,
        "extraction_failed",
        category="extraction",
        status="exception",
        correlation_id="extract_2",
        metadata={"file_hash": "hash2"},
    )
    persist_event(
        session,
        "extraction_completed",
        category="extraction",
        status="protection_blocked",
        correlation_id="extract_3",
        metadata={"file_hash": "hash3", "reason_code": "PROTECTION_NO_TEXT_LAYER"},
    )

    stats = extraction_stats(session, build_window("Last 30 days"))

    assert stats["started"] == 1
    assert stats["completed_success"] == 1
    assert stats["completed_protection_blocked"] == 1
    assert stats["completed_total"] == 2
    assert stats["failed"] == 1
    assert stats["total"] >= 2
    session.close()


def test_usage_service_records_failed_usage(tmp_path):
    db_path = tmp_path / "usage.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    usage = UsageService(session)

    row = usage.log_usage(
        model_name="gemini-3.1-flash-lite",
        input_tokens=0,
        output_tokens=0,
        request_type="classification",
        cached_input_tokens=0,
        total_tokens=0,
        status="failure",
        correlation_id="llm_abc",
        error_message="model failed",
        latency_ms=321,
    )

    stored = session.query(ApiUsage).one()
    assert stored.id == row.id
    assert stored.status == "failure"
    assert stored.correlation_id == "llm_abc"
    assert stored.error_message == "model failed"
    assert stored.latency_ms == 321
    assert stored.cached_input_tokens == 0
    assert stored.total_tokens == 0
    assert stored.cost == 0

    session.close()


def test_recent_usage_entries_survive_closed_session(tmp_path):
    db_path = tmp_path / "recent_usage.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    usage = UsageService(session)

    usage.log_usage(
        model_name="gemini-3.1-flash-lite",
        input_tokens=10,
        output_tokens=5,
        request_type="classification",
    )

    recent = usage.get_recent_usage(limit=1)
    session.close()

    assert len(recent) == 1
    assert recent[0].model_name == "gemini-3.1-flash-lite"
    assert recent[0].request_type == "classification"
    assert recent[0].cost > 0


def test_log_event_redacts_identifiers_in_free_text_messages():
    from core.telemetry import log_event

    payload = log_event(
        "extraction_failed",
        message="Lookup failed for CA-12345678 and ada@example.com, VIN 1HGCM82633A004352",
    )
    assert "CA-12345678" not in payload["message"]
    assert "ada@example.com" not in payload["message"]
    assert "1HGCM82633A004352" not in payload["message"]


def test_free_text_redaction_masks_all_numeric_identifiers():
    from core.telemetry import log_event

    assert log_event("x", message="123456789012")["message"] == "[ID]"
    payload = log_event("x", message="Policy 1234567 failed after 3 retries in 1500 ms")
    assert payload["message"] == "Policy [ID] failed after 3 retries in 1500 ms"
    for number in (
        "1234-5678-9012",
        "123 456 789 012",
        "1234/5678/9012",
        "12.345.678",
        "1234 - 5678 - 9012",
        "1234  5678  9012",
        "1234 /5678",
    ):
        assert log_event("x", message=f"Policy {number} failed")["message"] == (
            "Policy [ID] failed"
        )
    # Short identifiers no pattern recognizes keep the generic fallback.
    assert "A1234" not in log_event("x", message="Policy A1234 failed")["message"]
    assert "123456" not in log_event("x", message="Policy 123456 failed")["message"]
    assert log_event("x", message="Retry 2 of 3 after 1.5 s")["message"] == (
        "Retry 2 of 3 after 1.5 s"
    )


def test_error_summary_keeps_only_the_class_and_a_numeric_code():
    from core.telemetry import error_summary

    class ProviderError(Exception):
        code = 429

    assert error_summary(ValueError("policy CA-12345678 for Ada Lovelace")) == "ValueError"
    assert error_summary(ProviderError("quota for ada@example.com")) == "ProviderError 429"
