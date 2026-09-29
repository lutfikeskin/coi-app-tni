"""Cancel and reinstate from the policy page; the Pending Cancellations tab."""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import core.history_model  # noqa: F401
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
