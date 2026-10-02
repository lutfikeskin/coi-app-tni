"""Document delivery: frozen recipients, attachments, draft links and safe retries."""

import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import core.coi_draft_operations as operations_module
from core.application.web_sessions import WebSessionService
from core.coi_draft_operations import COIDraftOperationService
from core.database import AppUser, COIEmailOperation, Customer, DocumentIssuance
from core.gmail_service import GmailDraftAmbiguousError, GmailDraftError
from core.platform.unit_of_work import UnitOfWork
from tests.test_web_coi_gmail import (
    _add_customer,
    _connect_gmail,
    _draft_form,
    _generate_single_coi_job,
    _patch_gmail_transport,
    _settings,
    _setup,
)
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter


@pytest.mark.parametrize(
    ("holder_email", "customer_email", "expected_to", "expected_cc"),
    [
        (
            "holder@example.com",
            "customer@example.com",
            ["holder@example.com"],
            ["customer@example.com"],
        ),
        ("holder@example.com", "", ["holder@example.com"], []),
        ("", "customer@example.com", [], ["customer@example.com"]),
        ("", "", [], []),
        (
            "Same@example.com; next@example.com",
            "same@example.com",
            ["Same@example.com", "next@example.com"],
            [],
        ),
    ],
)
def test_single_opens_completed_draft_with_available_recipients(
    monkeypatch, tmp_path, holder_email, customer_email, expected_to, expected_cc
):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "delivery.db")
    holders_path = tmp_path / "holders.json"
    holders = json.loads(holders_path.read_text())
    holders[0]["email"] = holder_email
    holders_path.write_text(json.dumps(holders))
    _add_customer(engine, policy_id, customer_email)
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return {"id": "draft-1", "message": {"id": "message-1"}}

    monkeypatch.setattr(operations_module, "create_gmail_draft", create)
    headers = {"HX-Request": "true", "HX-Target": "div#create-coi-gmail-results"}
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        for _ in range(2):
            response = client.post(
                "/coi/create/generate",
                data=_draft_form(session, policy_id),
                headers=headers,
            )
            assert response.status_code == 200
            assert "<html" not in response.text
            assert (
                'data-gmail-draft-url="https://mail.google.com/mail/'
                '?authuser=operator@example.com#inbox?compose=message-1"'
            ) in response.text
            assert "gmail-draft-open.js" not in response.text
            assert "form-action 'self'" in response.headers["Content-Security-Policy"]

    assert len(calls) == 1
    call = calls[0]
    assert call["to"] == ",".join(expected_to)
    assert call["cc"] == ",".join(expected_cc)
    assert call["attachment_bytes"].startswith(b"%PDF-")
    assert call["attachment_filename"].endswith(".pdf")
    assert "Ada Lovelace" in call["subject"]
    assert "Please see the COI for Ada Lovelace." in call["body_text"]
    with UnitOfWork(engine) as uow:
        operation = uow.session.query(COIEmailOperation).one()
        assert operation.recipients_json == expected_to
        assert operation.cc_recipients_json == expected_cc


def test_job_recipients_preserve_generation_snapshot(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "snapshot.db")
    _add_customer(engine, policy_id, "original@example.com")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)
        with UnitOfWork(engine) as uow:
            uow.session.query(Customer).one().primary_email = "changed@example.com"
            uow.commit()
        response = client.post(
            f"{job_url}/gmail-draft",
            data={"_csrf": session.csrf_token},
            headers={"HX-Request": "true", "HX-Target": "div#create-coi-gmail-results"},
        )
        assert response.status_code == 200
        assert "<html" not in response.text
        assert "data-gmail-draft-url" in response.text
    with UnitOfWork(engine) as uow:
        op = uow.session.query(COIEmailOperation).one()
        assert op.recipients_json == ["coi@acme.example"]
        assert op.cc_recipients_json == ["original@example.com"]


def test_inline_gmail_results_preserve_full_page_and_history_responses(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "fragments.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)
        headers = {"HX-Request": "true", "HX-Target": "div#create-coi-gmail-results"}
        fragment = client.get(job_url, headers=headers)
        assert "<html" not in fragment.text
        assert 'id="create-coi-gmail-results"' in fragment.text
        assert "HX-Target" in fragment.headers["Vary"]
        for extra in (
            {"HX-Request": "false"},
            {"HX-Request-Type": "full"},
            {"HX-History-Restore-Request": "true"},
        ):
            full = client.get(job_url, headers={**headers, **extra})
            assert "<html" in full.text


@pytest.mark.parametrize(
    "failure",
    [GmailDraftError("Gmail unavailable"), GmailDraftAmbiguousError("Check draft status")],
)
def test_single_provider_problems_stay_on_recoverable_job_page(monkeypatch, tmp_path, failure):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "failure.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)

    def fail(**kwargs):
        raise failure

    monkeypatch.setattr(operations_module, "create_gmail_draft", fail)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post("/coi/create/generate", data=_draft_form(session, policy_id))
        assert response.status_code == 200
        assert "gmail-draft-open.js" not in response.text
        assert "data-gmail-draft-url" not in response.text
        assert str(failure) in response.text
        assert "Back to Create COI" in response.text


def test_invalid_recipient_does_not_call_gmail(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "invalid.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        form = _draft_form(session, policy_id)
        form["holder_email"] = "invalid-address"
        response = client.post("/coi/create/generate", data=form)
        assert response.status_code == 200
        assert "Correct the recipient email addresses" in response.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(COIEmailOperation).count() == 0


def test_clearing_holder_email_moves_customer_email_to_cc(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "cleared.db")
    _add_customer(engine, policy_id, "customer@example.com")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        form = _draft_form(session, policy_id)
        form.update(holder_email="", holder_email_present="1")
        response = client.post("/coi/create/generate", data=form)
        assert response.status_code == 200
        assert "data-gmail-draft-url" in response.text
    with UnitOfWork(engine) as uow:
        operation = uow.session.query(COIEmailOperation).one()
        assert operation.recipients_json == []
        assert operation.cc_recipients_json == ["customer@example.com"]


def test_changed_recipients_do_not_reopen_an_older_draft(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "changed.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)
        for recipient in ("first@example.com", "second@example.com"):
            response = client.post(
                f"{job_url}/gmail-draft", data={"_csrf": session.csrf_token, "recipient": recipient}
            )
            assert response.status_code == 200
    with UnitOfWork(engine) as uow:
        assert [
            op.recipients_json
            for op in uow.session.query(COIEmailOperation).order_by(COIEmailOperation.id)
        ] == [["first@example.com"], ["second@example.com"]]


@pytest.mark.parametrize("customer_email", ["customer@example.com", ""])
def test_bulk_review_creates_per_holder_links_and_resumes_without_duplicates(
    monkeypatch, tmp_path, customer_email
):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "bulk.db")
    holders_path = tmp_path / "holders.json"
    holders = json.loads(holders_path.read_text())
    holders.append({**holders[0], "name": "Second Holder", "email": ""})
    holders_path.write_text(json.dumps(holders))
    _add_customer(engine, policy_id, customer_email)
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if customer_email and len(calls) == 1:
            raise GmailDraftError("Temporary draft failure")
        return {"id": f"draft-{len(calls)}", "message": {"id": f"message-{len(calls)}"}}

    monkeypatch.setattr(operations_module, "create_gmail_draft", create)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        form = _draft_form(
            session, policy_id, mode="bulk", holders=["Acme Logistics", "Second Holder"]
        )
        prepared = client.post("/coi/create/generate", data=form)
        assert prepared.status_code == 200
        assert "Create Gmail drafts" in prepared.text
        assert not calls
        parsed = urlparse(str(prepared.url))
        batch_uuid = parse_qs(parsed.query)["batch_uuid"][0]
        if customer_email:

            def offline(info):
                raise GmailDraftError("Transport setup failed")

            monkeypatch.setattr(operations_module, "build_gmail_service", offline)
            interrupted = client.post(
                f"{parsed.path}/gmail-drafts/confirm",
                data={"_csrf": session.csrf_token, "batch_uuid": batch_uuid},
            )
            assert interrupted.status_code == 200
            assert "Gmail could not be reached" in interrupted.text
            assert not calls
            monkeypatch.setattr(operations_module, "build_gmail_service", lambda info: object())
            partial = client.post(
                f"{parsed.path}/gmail-drafts/confirm",
                data={"_csrf": session.csrf_token, "batch_uuid": batch_uuid},
            )
            assert "Temporary draft failure" in partial.text
            reopened = client.post("/coi/create/generate", data=form)
            assert "Resume creating drafts" in reopened.text
        for _ in range(2):
            completed = client.post(
                f"{parsed.path}/gmail-drafts/confirm",
                data={"_csrf": session.csrf_token, "batch_uuid": batch_uuid},
            )
            assert completed.status_code == 200
        reopened = client.post("/coi/create/generate", data=form)
        assert parse_qs(urlparse(str(reopened.url)).query)["batch_uuid"] == [batch_uuid]
        # Second Holder has no holder email: it is skipped whether or not the
        # customer email is available; customer email only lands on CC.
        count = 1
        assert reopened.text.count(">Open in Gmail</a>") == count
        assert "Skipped (no valid saved recipient)" in reopened.text
        assert (
            'target="_blank" rel="noopener" aria-label="Open Gmail draft for Acme Logistics"'
            in reopened.text
        )
    assert len(calls) == count + bool(customer_email)
    with UnitOfWork(engine) as uow:
        assert uow.session.query(COIEmailOperation).count() == count
        assert (
            uow.session.query(DocumentIssuance)
            .filter_by(delivery_channel="bulk_gmail_draft")
            .count()
            == count
        )
    assert all(call["attachment_filename"].endswith(".pdf") for call in calls)
    assert all(call["attachment_bytes"].startswith(b"%PDF-") for call in calls)
    assert all(call["to"] == "coi@acme.example" for call in calls)
    expected_cc = "customer@example.com" if customer_email else ""
    assert all(call["cc"] == expected_cc for call in calls)


def _spy_artifact_fetches(client, monkeypatch):
    store = client.app.state.runtime.artifact_store()
    fetches = []
    original_get = store.get

    def spy(key):
        fetches.append(key)
        return original_get(key)

    monkeypatch.setattr(store, "get", spy)
    return fetches


def test_single_draft_click_fetches_artifact_bytes_exactly_once(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "fetch.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)
        fetches = _spy_artifact_fetches(client, monkeypatch)
        headers = {"HX-Request": "true", "HX-Target": "div#create-coi-gmail-results"}

        panel = client.get(job_url, headers=headers)
        assert panel.status_code == 200
        assert not fetches

        response = client.post(
            f"{job_url}/gmail-draft",
            data={"_csrf": session.csrf_token},
            headers=headers,
        )
        assert response.status_code == 200
        assert len(fetches) == 1

    # The issuance fingerprints the exact attachment without a second fetch.
    _assert_issuances_fingerprint_attachments(engine, "gmail_draft")


def _assert_issuances_fingerprint_attachments(engine, delivery_channel):
    with UnitOfWork(engine) as uow:
        attachments = {
            op.holder_name: hashlib.sha256(op.attachment_pdf).hexdigest()
            for op in uow.session.query(COIEmailOperation).filter_by(status="succeeded")
        }
        issuances = uow.session.query(DocumentIssuance).filter_by(delivery_channel=delivery_channel)
        recorded = {row.holder_name: row.content_sha256 for row in issuances}
    assert recorded
    assert recorded == attachments


def test_bulk_confirm_does_not_fetch_artifact_bytes(monkeypatch, tmp_path):
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "bulkfetch.db")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        form = _draft_form(session, policy_id, mode="bulk", holders=["Acme Logistics"])
        prepared = client.post("/coi/create/generate", data=form)
        assert prepared.status_code == 200
        assert "Create Gmail drafts" in prepared.text
        parsed = urlparse(str(prepared.url))
        batch_uuid = parse_qs(parsed.query)["batch_uuid"][0]
        fetches = _spy_artifact_fetches(client, monkeypatch)

        confirmed = client.post(
            f"{parsed.path}/gmail-drafts/confirm",
            data={"_csrf": session.csrf_token, "batch_uuid": batch_uuid},
        )
        assert confirmed.status_code == 200
        assert fetches == []

    _assert_issuances_fingerprint_attachments(engine, "bulk_gmail_draft")


def _second_operator(engine, *, email: str = "other@example.com"):
    with UnitOfWork(engine) as uow:
        user = AppUser(
            email=email,
            role="user",
            status="approved",
            google_subject="google-subject-2",
            google_issuer="https://accounts.google.com",
        )
        uow.session.add(user)
        uow.session.flush()
        user_id = int(user.id)
        created = WebSessionService(uow.session).create(user_id)
        uow.commit()
        return user_id, created


def _ambiguous_operation(engine, *, actor_user_id: int, policy_id: int) -> str:
    with UnitOfWork(engine) as uow:
        operation = COIDraftOperationService(uow.session).enqueue(
            sender_email="operator@example.com",
            recipient_text="holder@example.com",
            subject="COI",
            body_text="Attached",
            attachment_bytes=b"%PDF-1.4 test",
            attachment_filename="coi.pdf",
            holder_name="Acme Logistics",
            policy_id=policy_id,
            actor_user_id=actor_user_id,
        )
        operation.status = "ambiguous"
        uow.commit()
        return operation.operation_uuid


def test_operator_cannot_reconcile_another_operators_draft(monkeypatch, tmp_path):
    engine, owner_id, _owner_session, policy_id = _setup(monkeypatch, tmp_path, "reconcile.db")
    other_id, other_session = _second_operator(engine)
    _connect_gmail(engine, other_id, email="other@example.com", google_subject="google-subject-2")
    _patch_gmail_transport(monkeypatch)
    lookups = []
    monkeypatch.setattr(
        operations_module,
        "find_gmail_draft_by_message_id",
        lambda gmail_service, message_id: (
            lookups.append(message_id) or {"id": "draft-9", "message": {"id": "msg-9"}}
        ),
    )
    foreign_uuid = _ambiguous_operation(engine, actor_user_id=owner_id, policy_id=policy_id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", other_session.raw_token)
        job_url = _generate_single_coi_job(client, other_session, policy_id)
        response = client.post(
            f"{job_url}/gmail-draft/reconcile",
            data={"_csrf": other_session.csrf_token, "operation_uuid": foreign_uuid},
            headers={"X-CSRF-Token": other_session.csrf_token},
        )

    assert response.status_code == 200
    assert "Gmail draft operation was not found." in response.text
    assert lookups == []
    with UnitOfWork(engine) as uow:
        row = uow.session.query(COIEmailOperation).filter_by(operation_uuid=foreign_uuid).one()
        assert row.status == "ambiguous"
        assert row.actor_user_id == owner_id


def test_owner_can_reconcile_own_ambiguous_draft(monkeypatch, tmp_path):
    engine, owner_id, session, policy_id = _setup(monkeypatch, tmp_path, "reconcile-own.db")
    _connect_gmail(engine, owner_id)
    _patch_gmail_transport(monkeypatch)
    monkeypatch.setattr(
        operations_module,
        "find_gmail_draft_by_message_id",
        lambda gmail_service, message_id: {"id": "draft-9", "message": {"id": "msg-9"}},
    )
    own_uuid = _ambiguous_operation(engine, actor_user_id=owner_id, policy_id=policy_id)
    # Reconciled after the attachment bytes' retention ran: only the hash remains.
    with UnitOfWork(engine) as uow:
        uow.session.query(COIEmailOperation).filter_by(operation_uuid=own_uuid).update(
            {"attachment_pdf": None}
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        job_url = _generate_single_coi_job(client, session, policy_id)
        response = client.post(
            f"{job_url}/gmail-draft/reconcile",
            data={"_csrf": session.csrf_token, "operation_uuid": own_uuid},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        # Reconciling an already-confirmed draft must not record it twice.
        again = client.post(
            f"{job_url}/gmail-draft/reconcile",
            data={"_csrf": session.csrf_token, "operation_uuid": own_uuid},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert again.status_code == 200
    assert "Gmail draft operation was not found." not in response.text
    with UnitOfWork(engine) as uow:
        row = uow.session.query(COIEmailOperation).filter_by(operation_uuid=own_uuid).one()
        assert row.status == "succeeded"
        assert row.provider_draft_id == "draft-9"
        # The confirmed draft counts as a delivery of its exact attachment.
        deliveries = uow.session.query(DocumentIssuance).filter_by(delivery_channel="gmail_draft")
        assert [d.content_sha256 for d in deliveries] == [row.attachment_sha256]
