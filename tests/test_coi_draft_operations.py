from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

import core.coi_draft_operations as operations_module
from core.coi_draft_operations import COIDraftOperationService, validate_recipients
from core.database import AppUser, Base, Policy, init_db
from core.gmail_service import GmailDraftAmbiguousError, GmailDraftError


def _enqueue(service, **overrides):
    values = {
        "sender_email": "agent@example.com",
        "recipient_text": "holder@example.com",
        "subject": "COI",
        "body_text": "Attached",
        "attachment_bytes": b"%PDF-1.4 test",
        "attachment_filename": "coi.pdf",
        "holder_name": "Holder",
    }
    values.update(overrides)
    return service.enqueue(**values)


def test_init_db_creates_coi_email_operation_schema(tmp_path):
    engine = init_db(str(tmp_path / "coi_operations.db"))
    inspector = inspect(engine)
    assert "coi_email_operations" in inspector.get_table_names()
    indexes = {index["name"] for index in inspector.get_indexes("coi_email_operations")}
    assert "ix_coi_email_operations_actor_status" in indexes
    assert "ix_coi_email_operations_policy_created" in indexes


def test_coi_email_operation_migration_upgrade_and_downgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    parent_tables = [
        table for table in Base.metadata.sorted_tables if table.name != "coi_email_operations"
    ]
    Base.metadata.create_all(engine, tables=parent_tables)
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "f8b2c4d6e9a1_add_coi_email_operations.py"
    )
    spec = spec_from_file_location("coi_email_operations_migration", migration_path)
    migration = module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(migration)
    with engine.begin() as connection:
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        assert "coi_email_operations" in inspect(connection).get_table_names()
        migration.downgrade()
        assert "coi_email_operations" not in inspect(connection).get_table_names()


def test_recipient_validation_handles_newlines_delimiters_dedup_and_idn():
    result = validate_recipients(
        "One@Example.com\ntwo@example.com / ONE@example.com; user@bücher.de"
    )

    assert result.invalid_tokens == ()
    assert result.addresses == (
        "One@example.com",
        "two@example.com",
        "user@xn--bcher-kva.de",
    )
    assert result.normalized == "One@example.com,two@example.com,user@xn--bcher-kva.de"


@pytest.mark.parametrize("value", ["bad", "a@localhost", "a@-example.com", "a@@example.com"])
def test_recipient_validation_rejects_invalid_values(value):
    assert validate_recipients(value).invalid_tokens == (value,)


def test_blank_recipient_requires_explicit_override(mock_db_session):
    service = COIDraftOperationService(mock_db_session)
    with pytest.raises(ValueError, match="valid recipient"):
        _enqueue(service, recipient_text="")

    operation = _enqueue(service, recipient_text="", allow_blank_recipient=True)
    assert operation.recipients_json == []
    assert operation.allow_blank_recipient is True


def test_atomic_claim_only_succeeds_once(mock_db_session):
    service = COIDraftOperationService(mock_db_session)
    operation = _enqueue(service)

    first = service.claim(operation.operation_uuid)
    second = service.claim(operation.operation_uuid)

    assert first.status == "processing"
    assert first.attempt_count == 1
    assert second is None


def test_ambiguous_create_is_not_retried(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    operation = _enqueue(service)
    calls = []

    def ambiguous(**kwargs):
        calls.append(kwargs)
        raise GmailDraftAmbiguousError("response interrupted")

    monkeypatch.setattr(operations_module, "create_gmail_draft", ambiguous)
    result = service.process(
        operation.operation_uuid,
        credentials_info={"token": "token"},
        account_email="agent@example.com",
        gmail_service=object(),
    )

    assert result.status == "ambiguous"
    assert result.attempt_count == 1
    assert len(calls) == 1
    assert service.claim(operation.operation_uuid) is None


def test_reconcile_marks_existing_draft_succeeded(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    operation = _enqueue(service)
    operation.status = "ambiguous"
    mock_db_session.commit()
    monkeypatch.setattr(
        operations_module,
        "find_gmail_draft_by_message_id",
        lambda gmail_service, message_id: {
            "id": "draft-1",
            "message": {"id": "message-1"},
        },
    )

    result = service.reconcile(
        operation.operation_uuid,
        credentials_info={"token": "token"},
        account_email="agent@example.com",
        gmail_service=object(),
    )

    assert result.status == "succeeded"
    assert result.provider_draft_id == "draft-1"
    assert result.provider_url.endswith("#inbox?compose=message-1")


def test_batch_reuses_one_gmail_client(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    operations = [_enqueue(service, holder_name=f"Holder {idx}") for idx in range(3)]
    client = object()
    builds = []
    seen_clients = []
    monkeypatch.setattr(operations_module, "ensure_gmail_credentials", lambda value: value)
    monkeypatch.setattr(
        operations_module,
        "build_gmail_service",
        lambda credentials: builds.append(credentials) or client,
    )

    def created(**kwargs):
        seen_clients.append(kwargs["service"])
        idx = len(seen_clients)
        return {"id": f"draft-{idx}", "message": {"id": f"message-{idx}"}}

    monkeypatch.setattr(operations_module, "create_gmail_draft", created)
    results = service.process_batch(
        [operation.operation_uuid for operation in operations],
        credentials_info={"token": "token"},
        account_email="agent@example.com",
    )
    mock_db_session.close()

    assert [result.status for result in results] == ["succeeded"] * 3
    assert [result.holder_name for result in results] == [
        "Holder 0",
        "Holder 1",
        "Holder 2",
    ]
    assert [result.provider_url for result in results] == [
        "https://mail.google.com/mail/?authuser=agent@example.com#inbox?compose=message-1",
        "https://mail.google.com/mail/?authuser=agent@example.com#inbox?compose=message-2",
        "https://mail.google.com/mail/?authuser=agent@example.com#inbox?compose=message-3",
    ]
    assert builds == [{"token": "token"}]
    assert seen_clients == [client, client, client]


def test_prepared_batch_requires_matching_confirmation(mock_db_session):
    user = AppUser(email="agent@example.com", role="user", status="approved")
    policy = Policy(policy_number="P-BULK", insured_name="Bulk Insured")
    mock_db_session.add_all([user, policy])
    mock_db_session.commit()
    service = COIDraftOperationService(mock_db_session)
    operation = service.prepare(
        sender_email=user.email,
        recipient_text="holder@example.com",
        subject="COI",
        body_text="Attached",
        attachment_bytes=b"%PDF-1.4 prepared",
        attachment_filename="coi.pdf",
        holder_name="Prepared Holder",
        policy_id=policy.id,
        actor_user_id=user.id,
        batch_uuid="batch-1",
    )

    assert operation.status == "prepared"
    assert service.claim(operation.operation_uuid) is None
    assert (
        service.queue_prepared_batch(
            batch_uuid="batch-1", policy_id=policy.id, actor_user_id=user.id + 1
        )
        == 0
    )
    assert (
        service.queue_prepared_batch(
            batch_uuid="batch-1", policy_id=policy.id, actor_user_id=user.id
        )
        == 1
    )
    assert service.claim(operation.operation_uuid).status == "processing"


def test_discard_removes_only_unconfirmed_batch_operations(mock_db_session):
    policy = Policy(policy_number="P-DISCARD", insured_name="Discard Insured")
    mock_db_session.add(policy)
    mock_db_session.commit()
    service = COIDraftOperationService(mock_db_session)
    prepared = service.prepare(
        sender_email="agent@example.com",
        recipient_text="prepared@example.com",
        subject="COI",
        body_text="Attached",
        attachment_bytes=b"%PDF-1.4 prepared",
        attachment_filename="prepared.pdf",
        policy_id=policy.id,
        batch_uuid="batch-discard",
    )
    queued = _enqueue(
        service,
        recipient_text="queued@example.com",
        policy_id=policy.id,
        batch_uuid="batch-discard",
    )
    prepared_uuid = prepared.operation_uuid
    queued_uuid = queued.operation_uuid

    assert (
        service.discard_prepared_batch(
            batch_uuid="batch-discard", policy_id=policy.id, actor_user_id=None
        )
        == 1
    )
    assert service.get(prepared_uuid) is None
    assert service.get(queued_uuid).status == "queued"


def test_batch_preserves_partial_results(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    operations = [_enqueue(service, holder_name=f"Holder {idx}") for idx in range(2)]
    monkeypatch.setattr(operations_module, "ensure_gmail_credentials", lambda value: value)
    monkeypatch.setattr(operations_module, "build_gmail_service", lambda credentials: object())
    calls = 0

    def create_or_fail(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise GmailDraftError("definite failure")
        return {"id": "draft-1", "message": {"id": "message-1"}}

    monkeypatch.setattr(operations_module, "create_gmail_draft", create_or_fail)
    results = service.process_batch(
        [operation.operation_uuid for operation in operations],
        credentials_info={"token": "token"},
        account_email="agent@example.com",
    )
    mock_db_session.close()

    assert [result.status for result in results] == ["succeeded", "failed"]
    assert results[1].error_message == "definite failure"


def test_retention_clears_pdf_then_deletes_old_metadata(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    expired_pdf = _enqueue(service, holder_name="Expired PDF")
    expired_pdf.attachment_expires_at = datetime.utcnow() - timedelta(days=1)
    old_operation = _enqueue(service, holder_name="Old")
    old_operation.created_at = datetime.utcnow() - timedelta(
        days=operations_module.OPERATION_RETENTION_DAYS + 1
    )
    mock_db_session.commit()

    attachments, operations = service.purge_expired()

    assert attachments >= 1
    assert operations == 1
    assert service.get(expired_pdf.operation_uuid).attachment_pdf is None


def test_enqueue_rejects_invalid_cc(mock_db_session):
    service = COIDraftOperationService(mock_db_session)
    with pytest.raises(ValueError, match="Invalid CC"):
        _enqueue(service, cc_text="not-an-email")

    operation = _enqueue(service, cc_text="customer@example.com")
    assert operation.cc_recipients_json == ["customer@example.com"]
    assert operation.recipients_json == ["holder@example.com"]


def test_listing_queries_leave_attachment_pdf_deferred(mock_db_session):
    service = COIDraftOperationService(mock_db_session)
    policy = Policy(policy_number="P-DEFER", insured_name="Deferred Insured")
    mock_db_session.add(policy)
    mock_db_session.commit()
    operation = _enqueue(service, policy_id=policy.id, holder_name="Holder")

    listed = service.list_operations(policy_id=policy.id)
    assert "attachment_pdf" in inspect(listed[0]).unloaded

    singles = service.find_single_operations(
        policy_id=policy.id,
        actor_user_id=None,
        holder_name="Holder",
        attachment_sha256=operation.attachment_sha256,
    )
    assert [row.operation_uuid for row in singles] == [operation.operation_uuid]
    assert "attachment_pdf" in inspect(singles[0]).unloaded

    # Blank holder names match only rows whose holder_name is NULL.
    anonymous = _enqueue(
        service, policy_id=policy.id, holder_name="", attachment_bytes=b"%PDF-1.4 other"
    )
    assert [
        row.operation_uuid
        for row in service.find_single_operations(
            policy_id=policy.id,
            actor_user_id=None,
            holder_name="",
            attachment_sha256=anonymous.attachment_sha256,
        )
    ] == [anonymous.operation_uuid]
    assert (
        service.find_single_operations(
            policy_id=policy.id,
            actor_user_id=None,
            holder_name="",
            attachment_sha256=operation.attachment_sha256,
        )
        == []
    )


def test_process_skips_lookup_on_first_attempt_and_checks_on_retry(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    operation = _enqueue(service, cc_text="customer@example.com")
    calls = []

    def create(**kwargs):
        assert not mock_db_session.in_transaction()
        calls.append(kwargs)
        if len(calls) == 1:
            raise GmailDraftError("temporary failure")
        return {"id": "draft-1", "message": {"id": "message-1"}}

    monkeypatch.setattr(operations_module, "create_gmail_draft", create)
    first = service.process(
        operation.operation_uuid,
        credentials_info={"token": "token"},
        account_email="agent@example.com",
        gmail_service=object(),
    )

    assert first.status == "failed"
    assert calls[0]["check_existing"] is False
    assert calls[0]["cc"] == "customer@example.com"

    service.retry_failed(operation.operation_uuid)
    second = service.process(
        operation.operation_uuid,
        credentials_info={"token": "token"},
        account_email="agent@example.com",
        gmail_service=object(),
    )

    assert second.status == "succeeded"
    assert calls[1]["check_existing"] is True


def test_reconcile_runs_gmail_lookup_outside_an_open_transaction(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    operation = _enqueue(service)
    operation.status = "ambiguous"
    mock_db_session.commit()
    seen = []

    def find(gmail_service, message_id):
        seen.append(not mock_db_session.in_transaction())
        return {"id": "draft-1", "message": {"id": "message-1"}}

    monkeypatch.setattr(operations_module, "find_gmail_draft_by_message_id", find)
    result = service.reconcile(
        operation.operation_uuid,
        credentials_info={"token": "token"},
        account_email="agent@example.com",
        gmail_service=object(),
    )

    assert result.status == "succeeded"
    assert seen == [True]


def test_get_for_actor_requires_matching_actor_and_policy(mock_db_session):
    service = COIDraftOperationService(mock_db_session)
    owned = _enqueue(service, actor_user_id=7, policy_id=3)
    anonymous = _enqueue(service, holder_name="Other", actor_user_id=None, policy_id=3)

    assert service.get_for_actor(owned.operation_uuid, actor_user_id=7, policy_id=3) is owned
    assert service.get_for_actor(owned.operation_uuid, actor_user_id=8, policy_id=3) is None
    assert service.get_for_actor(owned.operation_uuid, actor_user_id=None, policy_id=3) is None
    assert service.get_for_actor(owned.operation_uuid, actor_user_id=7, policy_id=4) is None
    assert (
        service.get_for_actor(anonymous.operation_uuid, actor_user_id=None, policy_id=3)
        is anonymous
    )
    assert service.get_for_actor(anonymous.operation_uuid, actor_user_id=7, policy_id=3) is None


def test_reconcile_rejects_operations_that_are_not_ambiguous_or_failed(
    mock_db_session, monkeypatch
):
    service = COIDraftOperationService(mock_db_session)
    operation = _enqueue(service)
    calls = []
    monkeypatch.setattr(
        operations_module,
        "find_gmail_draft_by_message_id",
        lambda gmail_service, message_id: calls.append(message_id),
    )

    with pytest.raises(ValueError, match="ambiguous or failed"):
        service.reconcile(
            operation.operation_uuid,
            credentials_info={"token": "token"},
            account_email="agent@example.com",
            gmail_service=object(),
        )

    assert calls == []
    assert service.get(operation.operation_uuid).status == "queued"


def test_failed_reconcile_stores_a_fixed_message_not_provider_text(mock_db_session, monkeypatch):
    service = COIDraftOperationService(mock_db_session)
    operation = _enqueue(service)
    operation.status = "ambiguous"
    mock_db_session.commit()

    def failing_lookup(gmail_service, message_id):
        raise RuntimeError("HttpError 500 for subject 'COI for Ada Lovelace' to ada@example.com")

    monkeypatch.setattr(operations_module, "find_gmail_draft_by_message_id", failing_lookup)
    result = service.reconcile(
        operation.operation_uuid,
        credentials_info={"token": "token"},
        account_email="agent@example.com",
        gmail_service=object(),
    )

    assert result.error_code == "reconciliation_failed"
    assert result.error_message == "Gmail could not be checked for this draft. Try Reconcile again."
    assert "Ada" not in result.error_message
