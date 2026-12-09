"""Cancel and reinstate from the policy page; the Pending Cancellations tab."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import core.history_model  # noqa: F401
from core import business_time
from core.application.policy_lifecycle import resolve_policy_status
from core.application.web_sessions import WebSessionService
from core.database import AppUser, DocumentIssuance, Policy, PolicyCancellationEvent, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.policy_app import PolicyService
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

HTMX = {"HX-Request": "true"}


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


@pytest.fixture
def app_env(monkeypatch, tmp_path):
    db_path = tmp_path / "cancellations-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        ids = {}
        for number in ("CXL-1", "CXL-2"):
            ok, message = PolicyService(uow.session).save_policy_from_extraction(
                {
                    "classification": {"policy_type": "commercial_auto"},
                    "policy": {
                        "policy_number": number,
                        "carrier_name": "GEICO",
                        "insured_name": f"{number} Trucking LLC",
                        "effective_date": "2026-03-04",
                        "expiration_date": "2027-03-04",
                    },
                    "vehicles": [],
                    "drivers": [],
                    "coverages": [],
                }
            )
            assert ok, message
            ids[number] = int(uow.session.query(Policy).filter_by(policy_number=number).one().id)
        uow.commit()
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", web_session.raw_token)
        yield client, web_session, engine, ids


def _post(client, session, path, data, *, htmx=True):
    headers = {"X-CSRF-Token": session.csrf_token, **(HTMX if htmx else {})}
    return client.post(
        path,
        data={"_csrf": session.csrf_token, **data},
        headers=headers,
        follow_redirects=False,
    )


def _version(engine, policy_id):
    with UnitOfWork(engine) as uow:
        return int(uow.session.get(Policy, policy_id).version)


def test_cancel_validates_then_cancels_and_reinstates(app_env):
    client, session, engine, ids = app_env
    policy_id = ids["CXL-1"]

    page = client.get(f"/database/policies/{policy_id}")
    assert page.status_code == 200
    assert 'id="policy-cancellation"' in page.text
    # Cancelling is red; leaving the form is not.
    assert 'class="secondary-button is-danger">Cancel policy</summary>' in page.text
    assert 'class="primary-button is-danger">Cancel policy</button>' in page.text
    assert "Canceled by the insured" in page.text
    assert "Canceled by the carrier" in page.text

    missing_comment = _post(
        client,
        session,
        f"/database/policies/{policy_id}/cancel",
        {
            "version": str(_version(engine, policy_id)),
            "idempotency_key": "cxl-web-1",
            "reason_code": "non_payment",
            "effective_date": "2026-09-01",
            "comment": "  ",
        },
    )
    assert missing_comment.status_code == 422
    assert "<html" not in missing_comment.text.lower()
    assert "A comment is required." in missing_comment.text
    assert 'value="non_payment" selected' in missing_comment.text
    assert 'value="2026-09-01"' in missing_comment.text

    stale = _post(
        client,
        session,
        f"/database/policies/{policy_id}/cancel",
        {
            "version": "999",
            "idempotency_key": "cxl-web-2",
            "reason_code": "non_payment",
            "effective_date": "2026-09-01",
            "comment": "Carrier notice.",
        },
    )
    assert stale.status_code == 409
    assert "changed after you opened it" in stale.text
    assert "Carrier notice." in stale.text

    done = _post(
        client,
        session,
        f"/database/policies/{policy_id}/cancel",
        {
            "version": str(_version(engine, policy_id)),
            "idempotency_key": "cxl-web-3",
            "reason_code": "non_payment",
            "effective_date": "2026-09-01",
            "comment": "Carrier notice: unpaid installment.",
        },
    )
    assert done.status_code == 204
    assert done.headers["HX-Redirect"] == f"/database/policies/{policy_id}?cancellation=canceled"

    canceled_page = client.get(done.headers["HX-Redirect"])
    assert "Policy canceled." in canceled_page.text
    assert "Non-payment" in canceled_page.text
    assert "Carrier notice: unpaid installment." in canceled_page.text
    assert "Reinstate policy" in canceled_page.text
    assert 'class="primary-button">Reinstate</button>' in canceled_page.text

    no_comment = _post(
        client,
        session,
        f"/database/policies/{policy_id}/reinstate",
        {
            "version": str(_version(engine, policy_id)),
            "idempotency_key": "rst-web-1",
            "effective_date": "2026-09-05",
            "comment": "",
        },
    )
    assert no_comment.status_code == 422
    assert "A comment is required." in no_comment.text

    reinstated = _post(
        client,
        session,
        f"/database/policies/{policy_id}/reinstate",
        {
            "version": str(_version(engine, policy_id)),
            "idempotency_key": "rst-web-2",
            "effective_date": "2026-09-05",
            "comment": "Paid in full; carrier reinstated.",
        },
        htmx=False,
    )
    assert reinstated.status_code == 303
    with UnitOfWork(engine) as uow:
        assert resolve_policy_status(uow.session.get(Policy, policy_id)) == "active"
        assert uow.session.query(PolicyCancellationEvent).count() == 2


def test_cancel_without_csrf_is_rejected(app_env):
    client, _, _, ids = app_env
    response = client.post(f"/database/policies/{ids['CXL-1']}/cancel", data={})
    assert response.status_code == 403


def test_pending_cancellations_tab_lists_and_dismisses(app_env):
    client, session, engine, ids = app_env
    with UnitOfWork(engine) as uow:
        uow.session.add(
            DocumentIssuance(
                tenant_id=1,
                issued_at=datetime.utcnow(),
                policy_id=ids["CXL-2"],
                holder_name="Carrier",
                holder_name_key="carrier",
                document_kind="cancellation_request",
                delivery_channel="download",
            )
        )
        uow.commit()

    page = client.get("/database/pending-cancellations")
    assert page.status_code == 200
    assert "Pending cancellations" in page.text
    assert "CXL-2" in page.text
    assert 'class="ledger-action is-danger"' in page.text
    assert "CXL-1 Trucking" not in page.text
    assert 'aria-current="page">Pending cancellations' in page.text

    tab = client.get(
        "/database/pending-cancellations",
        headers={"HX-Request": "true", "HX-Target": "database-page-content"},
    )
    assert "<html" not in tab.text.lower()
    assert 'hx-swap-oob="outerHTML"' in tab.text

    rejected = _post(
        client,
        session,
        f"/database/pending-cancellations/{ids['CXL-2']}/dismiss",
        {
            "version": str(_version(engine, ids["CXL-2"])),
            "idempotency_key": "dismiss-1",
            "comment": "",
        },
    )
    assert rejected.status_code == 422
    assert "A comment is required." in rejected.text

    dismissed = _post(
        client,
        session,
        f"/database/pending-cancellations/{ids['CXL-2']}/dismiss",
        {"version": "999", "idempotency_key": "dismiss-stale", "comment": "Kept."},
    )
    assert dismissed.status_code == 409
    assert "changed after you opened it" in dismissed.text

    dismissed = _post(
        client,
        session,
        f"/database/pending-cancellations/{ids['CXL-2']}/dismiss",
        {
            "version": str(_version(engine, ids["CXL-2"])),
            "idempotency_key": "dismiss-2",
            "comment": "Insured decided to keep the policy.",
        },
    )
    assert dismissed.status_code == 204
    after = client.get(dismissed.headers["HX-Redirect"])
    assert "Marked as not canceling" in after.text
    assert "Nothing is waiting on a cancellation" in after.text


def _letter(uow, policy_id, issued_at, actor_email=None):
    uow.session.add(
        DocumentIssuance(
            tenant_id=1,
            issued_at=issued_at,
            policy_id=policy_id,
            holder_name="Carrier",
            holder_name_key="carrier",
            document_kind="cancellation_request",
            delivery_channel="single_pdf",
            actor_email=actor_email,
        )
    )


def test_pending_ledger_searches_filters_by_waiting_time_and_sorts(app_env):
    client, _, engine, ids = app_env
    now = datetime.utcnow()
    overdue_at = now - timedelta(days=45)
    with UnitOfWork(engine) as uow:
        _letter(uow, ids["CXL-1"], overdue_at)
        _letter(uow, ids["CXL-2"], now, actor_email="agent@example.com")
        uow.commit()

    page = client.get("/database/pending-cancellations")
    assert page.status_code == 200
    assert 'id="pending-query"' in page.text
    assert 'All<span class="ledger-segment-count">2</span>' in page.text
    assert 'Last 7 days<span class="ledger-segment-count">1</span>' in page.text
    assert '8–30 days<span class="ledger-segment-count">0</span>' in page.text
    assert 'Over 30 days<span class="ledger-segment-count">1</span>' in page.text
    # Newest letter first by default; the older letter reads as long overdue.
    assert page.text.index("CXL-2 Trucking") < page.text.index("CXL-1 Trucking")
    # Waiting days count Eastern calendar dates, so across a DST change 45 elapsed
    # days can read as 44 (for example at 04:30 UTC in December).
    waited = (business_time.eastern_date(now) - business_time.eastern_date(overdue_at)).days
    assert f"{waited} d ago" in page.text
    assert "ledger-rel-urgent" in page.text
    assert "Generated by agent@example.com" in page.text

    overdue = client.get("/database/pending-cancellations?age=overdue", headers=HTMX)
    assert overdue.status_code == 200
    assert "<html" not in overdue.text.lower()
    assert "CXL-1 Trucking" in overdue.text and "CXL-2 Trucking" not in overdue.text
    assert 'id="pending-ledger-controls"' in overdue.text
    assert '<input type="hidden" name="age" value="overdue">' in overdue.text

    searched = client.get("/database/pending-cancellations?query=cxl-2", headers=HTMX)
    assert "CXL-2 Trucking" in searched.text and "CXL-1 Trucking" not in searched.text

    missed = client.get("/database/pending-cancellations?query=nothing-like-this")
    assert "No pending cancellations match this search" in missed.text

    oldest_first = client.get("/database/pending-cancellations?sort=letter_asc")
    assert oldest_first.text.index("CXL-1 Trucking") < oldest_first.text.index("CXL-2 Trucking")

    unknown = client.get("/database/pending-cancellations?age=someday&sort=bogus&page=x")
    assert unknown.status_code == 200
    assert "CXL-1 Trucking" in unknown.text and "CXL-2 Trucking" in unknown.text


def test_pending_preview_shows_earlier_decisions(app_env):
    client, _, engine, ids = app_env
    now = datetime.utcnow()
    with UnitOfWork(engine) as uow:
        _letter(uow, ids["CXL-2"], now - timedelta(days=20))
        uow.session.add(
            PolicyCancellationEvent(
                tenant_id=1,
                policy_id=ids["CXL-2"],
                event_type="pending_dismissed",
                comment="Insured paid the balance.",
                source="manual",
                idempotency_key="earlier-dismissal",
                created_at=now - timedelta(days=10),
            )
        )
        _letter(uow, ids["CXL-2"], now - timedelta(days=2))
        uow.commit()

    page = client.get("/database/pending-cancellations")
    assert "CXL-2 Trucking" in page.text
    assert "2 letters" in page.text
    assert "Earlier decisions" in page.text
    assert "Not canceling" in page.text
    assert "Insured paid the balance." in page.text
    assert "No servicing contact is assigned." in page.text


def test_failed_dismiss_keeps_the_list_state_and_opens_the_row(app_env):
    client, session, engine, ids = app_env
    with UnitOfWork(engine) as uow:
        _letter(uow, ids["CXL-1"], datetime.utcnow())
        _letter(uow, ids["CXL-2"], datetime.utcnow())
        uow.commit()
    state = {"query": "CXL-2", "age": "recent", "sort": "letter_asc", "page": "1"}

    rejected = client.post(
        f"/database/pending-cancellations/{ids['CXL-2']}/dismiss",
        data={
            "_csrf": session.csrf_token,
            "version": str(_version(engine, ids["CXL-2"])),
            "idempotency_key": "dismiss-state-1",
            "comment": "",
            **state,
        },
        headers={
            "X-CSRF-Token": session.csrf_token,
            **HTMX,
            "HX-Target": "database-page-content",
        },
    )
    assert rejected.status_code == 422
    assert "A comment is required." in rejected.text
    assert 'value="CXL-2"' in rejected.text
    assert "CXL-1 Trucking" not in rejected.text
    assert 'aria-expanded="true"' in rejected.text
    assert f'id="pending-preview-{ids["CXL-2"]}" class="ledger-preview" data-ledger-preview>' in (
        rejected.text
    )

    dismissed = _post(
        client,
        session,
        f"/database/pending-cancellations/{ids['CXL-2']}/dismiss",
        {
            "version": str(_version(engine, ids["CXL-2"])),
            "idempotency_key": "dismiss-state-2",
            "comment": "Insured decided to keep the policy.",
            **state,
        },
    )
    assert dismissed.status_code == 204
    assert dismissed.headers["HX-Redirect"] == (
        "/database/pending-cancellations?query=CXL-2&age=recent&sort=letter_asc&dismissed=1"
    )
