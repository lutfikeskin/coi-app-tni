"""Bitrix canceled deals become policy cancellations through preview then apply."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date, datetime
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

import core.history_model  # noqa: F401
from core.application.notifications import NotificationService
from core.application.policy_cancellations import PolicyCancellationService
from core.application.policy_lifecycle import resolve_policy_status
from core.application.web_sessions import WebSessionService
from core.database import (
    AppUser,
    Notification,
    Policy,
    PolicyCancellationEvent,
    init_db,
)
from core.platform.unit_of_work import UnitOfWork
from integrations.bitrix.cancellation_import import (
    ALREADY_CANCELED,
    NEEDS_REASON,
    READY,
    REVIEW,
    BitrixCancellationImportService,
    IncompletePreviewError,
)
from integrations.bitrix.client import (
    CANCELED_DATE_FIELD,
    CANCELED_REASON_FIELD,
    CANCELED_REASON_TEXT_FIELD,
    NEW_POLICY_NUMBER_FIELD,
    BitrixClient,
)
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

WEBHOOK = "https://tni.bitrix24.com/rest/7/secret-token/"
STAGES = [
    {
        "ENTITY_ID": "DEAL_STAGE",
        "STATUS_ID": "13",
        "NAME": "Canceled policy",
        "EXTRA": {"SEMANTICS": "apology"},
    },
    {
        "ENTITY_ID": "DEAL_STAGE",
        "STATUS_ID": "LOSE",
        "NAME": "Rejected",
        "EXTRA": {"SEMANTICS": "failure"},
    },
    {
        "ENTITY_ID": "DEAL_STAGE",
        "STATUS_ID": "WON",
        "NAME": "Sold policy",
        "EXTRA": {"SEMANTICS": "success"},
    },
]


class _Response:
    headers: ClassVar[dict] = {}
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=None):
        return iter([json.dumps(self._payload).encode()])

    def close(self):
        return None


class FakeBitrixCancellations:
    def __init__(self, deals, *, on_call=None):
        self.deals = deals
        self.calls: list[str] = []
        self.on_call = on_call

    def post(self, url, json=None, timeout=None, **kwargs):
        method = url.rsplit("/", 1)[-1].removesuffix(".json")
        self.calls.append(method)
        if self.on_call:
            self.on_call(method)
        if method == "crm.status.list":
            return _Response({"result": STAGES})
        if method == "crm.item.list":
            wanted = set((json or {}).get("filter", {}).get("@stageId", []))
            assert wanted == {"13"}
            return _Response({"result": {"items": list(self.deals)}})
        raise AssertionError(method)

    def client(self) -> BitrixClient:
        return BitrixClient(WEBHOOK, http_session=self, sleep=lambda _s: None, min_interval=0)


def _deal(
    deal_id, number, *, reason=None, text="Due to non payment", when="2026-09-10T03:00:00+03:00"
):
    return {
        "id": deal_id,
        "stageId": "13",
        NEW_POLICY_NUMBER_FIELD: number,
        CANCELED_REASON_FIELD: reason,
        CANCELED_REASON_TEXT_FIELD: text,
        CANCELED_DATE_FIELD: when,
        "comments": "",
    }


def _policy(session, number, *, deal_id=None, status="Active"):
    policy = Policy(
        policy_number=number,
        insured_name=f"{number} LLC",
        bitrix_deal_id=deal_id,
        status=status,
        policy_status=status.lower(),
        effective_date=date(2026, 3, 1),
        expiration_date=date(2027, 3, 1),
        updated_at=datetime.utcnow(),
    )
    session.add(policy)
    session.flush()
    return policy


def _service(session):
    # Wired like AppRuntime.bitrix_cancellation_import: cancellations notify.
    cancellations = PolicyCancellationService(
        session, listeners=(NotificationService(session).on_cancellation_event,)
    )
    return BitrixCancellationImportService(session, cancellations)


def _deals():
    return [
        _deal(1, "READY-1", reason="3760", text="Insured asked"),
        _deal(2, "PICK-1"),
        _deal(3, "DONE-1"),
        _deal(4, "DUP-1"),
        _deal(5, "OTHER-1"),
        _deal(6, "NODATE-1", when=""),
        _deal(7, "LATE-1", when="2028-01-01"),
        _deal(8, "NOT-HERE"),
        _deal(9, ""),
    ]


def _seed(session):
    _policy(session, "READY-1")
    _policy(session, "PICK-1")
    _policy(session, "DONE-1", status="Canceled")
    _policy(session, "DUP-1")
    _policy(session, "DUP 1")  # same normalized number
    _policy(session, "OTHER-1", deal_id="555")
    _policy(session, "NODATE-1")
    _policy(session, "LATE-1")
    session.commit()


def test_preview_classifies_matches(mock_db_session):
    _seed(mock_db_session)
    preview = _service(mock_db_session).fetch_preview(
        FakeBitrixCancellations(_deals()).client(), tenant_id=1
    )

    by_number = {row.policy_number: row for row in preview.rows}
    assert preview.canceled_deals == 9
    assert preview.unmatched_deals == 2
    assert (by_number["READY-1"].status, by_number["READY-1"].reason_code) == (
        READY,
        "insured_request",
    )
    assert by_number["READY-1"].cancel_date == date(2026, 9, 10)
    assert (by_number["PICK-1"].status, by_number["PICK-1"].default_comment) == (
        NEEDS_REASON,
        "Due to non payment",
    )
    assert by_number["DONE-1"].status == ALREADY_CANCELED
    reviews = {
        row.policy_number.split()[0]: row.review_reason
        for row in preview.rows
        if row.status == REVIEW
    }
    assert reviews == {
        "DUP-1": "several_local_policies",
        "OTHER-1": "linked_to_other_deal",
        "NODATE-1": "no_cancel_date",
        "LATE-1": "date_outside_term",
    }
    assert preview.counts() == {READY: 1, NEEDS_REASON: 1, ALREADY_CANCELED: 1, REVIEW: 4}


def test_apply_cancels_ready_and_chosen_rows_and_is_idempotent(mock_db_session):
    session = mock_db_session
    admin = AppUser(email="admin@example.com", role="admin", status="approved")
    session.add(admin)
    _seed(session)
    fake = FakeBitrixCancellations(_deals())
    preview = _service(session).fetch_preview(fake.client(), tenant_id=1)
    ids = {row.policy_number: row.policy_id for row in preview.rows}

    result = _service(session).apply(
        preview,
        tenant_id=1,
        choices={"2": ("non_payment", "  ")},  # keyed by deal; blank comment keeps Bitrix text
        actor_user_id=None,
        correlation_id="c-1",
    )

    assert (result.canceled, result.skipped) == (2, [])
    events = {
        e.policy_id: e for e in session.query(PolicyCancellationEvent).filter_by(source="bitrix")
    }
    ready = events[ids["READY-1"]]
    assert (ready.reason_code, ready.canceled_by, ready.bitrix_deal_id) == (
        "insured_request",
        "insured",
        "1",
    )
    assert ready.comment == "Insured asked"
    picked = events[ids["PICK-1"]]
    assert (picked.reason_code, picked.comment, picked.effective_date) == (
        "non_payment",
        "Due to non payment",
        date(2026, 9, 10),
    )
    assert resolve_policy_status(session.get(Policy, ids["PICK-1"])) == "canceled"
    assert session.query(Notification).filter_by(recipient_user_id=admin.id).count() == 2

    again = _service(session).fetch_preview(fake.client(), tenant_id=1)
    assert {row.policy_number: row.status for row in again.rows}["READY-1"] == ALREADY_CANCELED
    assert (
        _service(session)
        .apply(again, tenant_id=1, choices={}, actor_user_id=None, correlation_id="c-2")
        .canceled
        == 0
    )


def test_rows_without_a_reason_are_skipped_and_stale_policies_are_refused(mock_db_session):
    session = mock_db_session
    _seed(session)
    preview = _service(session).fetch_preview(
        FakeBitrixCancellations(_deals()).client(), tenant_id=1
    )
    ids = {row.policy_number: row.policy_id for row in preview.rows}
    session.get(Policy, ids["READY-1"]).version += 1
    session.commit()

    result = _service(session).apply(
        preview, tenant_id=1, choices={}, actor_user_id=None, correlation_id=None
    )

    assert result.canceled == 0
    assert dict(result.skipped) == {
        ids["READY-1"]: "The policy changed after the preview",
        ids["PICK-1"]: "No reason chosen",
    }


def test_no_bitrix_call_happens_inside_an_open_transaction(mock_db_session):
    _seed(mock_db_session)

    def no_transaction(method):
        assert not mock_db_session.in_transaction(), method

    fake = FakeBitrixCancellations(_deals(), on_call=no_transaction)
    _service(mock_db_session).fetch_preview(fake.client(), tenant_id=1)
    assert fake.calls == ["crm.status.list", "crm.status.list", "crm.item.list"]


def _settings() -> WebSettings:
    return WebSettings(
        environment="development", public_origin="http://testserver", allowed_hosts=("testserver",)
    )


@pytest.fixture
def admin_app(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-cancellations.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK)
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        admin = AppUser(email="admin@example.com", role="admin", status="approved")
        operator = AppUser(email="op@example.com", role="user", status="approved")
        uow.session.add_all([admin, operator])
        uow.session.flush()
        sessions = {
            "admin": WebSessionService(uow.session).create(int(admin.id)),
            "operator": WebSessionService(uow.session).create(int(operator.id)),
        }
        _seed(uow.session)
        uow.commit()
    fake = FakeBitrixCancellations(_deals())
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        monkeypatch.setattr(client.app.state.runtime, "bitrix_client", lambda: fake.client())
        yield client, sessions, engine


def _post(client, session, path, data=None):
    return client.post(
        path,
        data={"_csrf": session.csrf_token, **(data or {})},
        headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
    )


def test_admin_page_previews_requires_confirmation_and_applies(admin_app):
    client, sessions, engine = admin_app
    operator = sessions["operator"]
    client.cookies.set("coi_session", operator.raw_token)
    assert client.get("/admin/bitrix-cancellations").status_code == 403

    admin = sessions["admin"]
    client.cookies.set("coi_session", admin.raw_token)
    page = client.get("/admin/bitrix-cancellations")
    assert page.status_code == 200
    assert "Bitrix Cancellations" in page.text
    assert "secret-token" not in page.text

    preview = _post(client, admin, "/admin/bitrix-cancellations/preview")
    assert preview.status_code == 200
    assert "Read 9 canceled deals; 7 match a policy here." in preview.text
    assert "Needs a reason" in preview.text
    # The apply button says what it will cancel, in red: the ready rows only,
    # until a needs-reason row is given a reason.
    stored_preview = client.app.state.bitrix_cancellation_preview_store.get(admin.id).preview
    ready = sum(1 for r in stored_preview.rows if r.status == "ready")
    label = f"Cancel {ready} {'policy' if ready == 1 else 'policies'}</button>"
    assert re.search(
        r'class="admin-button is-danger-solid" data-cancel-count data-ready="\d+"', preview.text
    )
    assert label in preview.text
    stored = client.app.state.bitrix_cancellation_preview_store.get(admin.id)
    pick_id = next(r.policy_id for r in stored.preview.rows if r.policy_number == "PICK-1")
    rows = {
        "row_deal_id": ["1", "2"],
        "row_reason": ["", "left_business"],
        "row_comment": ["Insured asked", "Closed the business."],
    }

    unconfirmed = _post(
        client,
        admin,
        "/admin/bitrix-cancellations/apply",
        {"preview_token": stored.preview_token, **rows},
    )
    assert unconfirmed.status_code == 422
    assert "Check the box to apply." in unconfirmed.text
    assert 'value="left_business" selected' in unconfirmed.text
    assert "Closed the business." in unconfirmed.text

    stale = _post(
        client,
        admin,
        "/admin/bitrix-cancellations/apply",
        {"preview_token": "nope", "confirm": "1", **rows},
    )
    assert stale.status_code == 409

    store = client.app.state.bitrix_cancellation_preview_store
    partial = store.put(admin.id, replace(stored.preview, complete=False))
    refused = _post(
        client,
        admin,
        "/admin/bitrix-cancellations/apply",
        {"preview_token": partial.preview_token, "confirm": "1", **rows},
    )
    assert refused.status_code == 409
    assert "incomplete Bitrix read" in refused.text
    assert (
        'name="confirm" value="1" aria-describedby="bx-cancellations-scope" disabled'
        in refused.text
    )
    stored = store.put(admin.id, stored.preview)

    applied = _post(
        client,
        admin,
        "/admin/bitrix-cancellations/apply",
        {"preview_token": stored.preview_token, "confirm": "1", **rows},
    )
    assert applied.status_code == 200
    assert "Canceled 2 policies." in applied.text
    with UnitOfWork(engine) as uow:
        event = uow.session.query(PolicyCancellationEvent).filter_by(policy_id=pick_id).one()
        assert (event.reason_code, event.comment, event.source) == (
            "left_business",
            "Closed the business.",
            "bitrix",
        )


def test_two_canceled_deals_for_one_policy_go_to_review(mock_db_session):
    _policy(mock_db_session, "TWICE-1")
    mock_db_session.commit()
    deals = [_deal(21, "TWICE-1", reason="3760"), _deal(22, "TWICE-1", text="Found cheaper")]
    preview = _service(mock_db_session).fetch_preview(
        FakeBitrixCancellations(deals).client(), tenant_id=1
    )
    assert [(r.deal_id, r.status, r.review_reason) for r in preview.rows] == [
        ("21", REVIEW, "several_canceled_deals"),
        ("22", REVIEW, "several_canceled_deals"),
    ]
    result = _service(mock_db_session).apply(
        preview,
        tenant_id=1,
        choices={"22": ("found_better_carrier", "Found cheaper")},
        actor_user_id=None,
        correlation_id=None,
    )
    assert result.canceled == 0
    assert mock_db_session.query(PolicyCancellationEvent).count() == 0


def test_an_incomplete_preview_is_never_applied(mock_db_session):
    _seed(mock_db_session)
    preview = _service(mock_db_session).fetch_preview(
        FakeBitrixCancellations(_deals()).client(), tenant_id=1
    )
    partial = replace(preview, complete=False)
    with pytest.raises(IncompletePreviewError):
        _service(mock_db_session).apply(
            partial, tenant_id=1, choices={}, actor_user_id=None, correlation_id=None
        )
    assert mock_db_session.query(PolicyCancellationEvent).count() == 0
