"""Smoke coverage for the /database-alt design-preview workspace.

The alt skin must stay read-only, negotiate HTMX fragments like the classic
routes, keep its own link namespace for in-page refreshes, and hand detail
pages a safe back href that returns to the alt list.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, Customer, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _seed(engine, *, count: int = 30):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        today = date.today()
        for index in range(count):
            uow.session.add(
                Policy(
                    policy_number=f"TNI-{index + 1:04d}",
                    insured_name=f"Fleet {index + 1} LLC",
                    carrier_name="Northstar Mutual" if index % 2 == 0 else "Harbor Insurance",
                    underwriter_name="Jordan Lee",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=30),
                    expiration_date=today + timedelta(days=335)
                    if index != 0
                    else today - timedelta(days=1),
                    policy_status="active",
                    status="Active",
                    updated_at=datetime(2026, 1, 1) + timedelta(days=index),
                )
            )
        uow.commit()
        return web_session


def _seed_with_customer(engine):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        customer = Customer(full_name="Alt Preview Customer LLC")
        uow.session.add(customer)
        uow.session.flush()
        today = date.today()
        for index in range(3):
            uow.session.add(
                Policy(
                    policy_number=f"ALT-{index + 1:04d}",
                    insured_name=f"Alt Fleet {index + 1} LLC",
                    carrier_name="Northstar Mutual",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=30),
                    expiration_date=today + timedelta(days=335),
                    policy_status="active",
                    status="Active",
                    customer_id=customer.id if index == 0 else None,
                    updated_at=datetime(2026, 1, 1) + timedelta(days=index),
                )
            )
        uow.commit()
        return web_session


@contextmanager
def _client(tmp_path, monkeypatch, name: str, seed):
    db_path = tmp_path / name
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    web_session = seed(engine)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", web_session.raw_token)
        yield client


def test_database_alt_root_redirects_to_policies(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "alt-root.db", _seed) as client:
        response = client.get("/database-alt", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/database-alt/policies"


def test_database_alt_policies_full_page_and_fragment(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "alt-policies.db", _seed) as client:
        full = client.get("/database-alt/policies?sort=policy_number_asc")
        fragment = client.get(
            "/database-alt/policies?query=Fleet&sort=policy_number_asc",
            headers={"HX-Request": "true"},
        )
        boosted = client.get(
            "/database-alt/policies",
            headers={"HX-Request": "true", "HX-Boosted": "true"},
        )

    assert full.status_code == 200
    assert "<!doctype html>" in full.text.lower()
    assert 'class="db-alt"' in full.text
    assert "db-alt-rail" in full.text
    for href in (
        "/database-alt/policies",
        "/database-alt/customers",
        "/database-alt/needs-customer-assignment",
        "/database-alt/reports",
        "/database/policies",
    ):
        assert f'href="{href}"' in full.text
    assert "TNI-0002" in full.text
    assert "db-ledger" in full.text
    # Sort and pagination affordances stay inside the alt namespace.
    assert "/database-alt/policies?" in full.text

    assert fragment.status_code == 200
    assert "<!doctype html>" not in fragment.text.lower()
    assert 'id="db-alt-policy-results"' in fragment.text
    assert "TNI-0002" in fragment.text
    assert "/database/policies/" in fragment.text  # detail rows stay on classic pages

    assert boosted.status_code == 200
    assert "<!doctype html>" in boosted.text.lower()


def test_database_alt_customers_cards_and_pagination(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "alt-customers.db", _seed_with_customer) as client:
        full = client.get("/database-alt/customers")
        fragment = client.get(
            "/database-alt/customers?query=Alt",
            headers={"HX-Request": "true"},
        )

    assert full.status_code == 200
    assert "Alt Preview Customer LLC" in full.text
    assert "db-card-grid" in full.text

    assert fragment.status_code == 200
    assert 'id="db-alt-customer-results"' in fragment.text
    # Pagination/filter links inside the fragment keep the alt base path.
    assert "/database/customers?page" not in fragment.text


def test_database_alt_assignment_queue(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "alt-assign.db", _seed) as client:
        full = client.get("/database-alt/needs-customer-assignment")
        fragment = client.get(
            "/database-alt/needs-customer-assignment",
            headers={"HX-Request": "true"},
        )

    assert full.status_code == 200
    assert "db-alt" in full.text
    assert "TNI-0002" in full.text and "TNI-0003" in full.text
    assert "TNI-0001" not in full.text  # expired policy is out of the queue

    assert fragment.status_code == 200
    assert 'id="db-alt-assignment-results"' in fragment.text


def test_database_alt_reports_and_estimate_target(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "alt-reports.db", _seed) as client:
        full = client.get("/database-alt/reports")
        estimate = client.get(
            "/database-alt/reports?days=60",
            headers={"HX-Request": "true", "HX-Target": "report-estimate"},
        )
        interest = client.get(
            "/database-alt/reports?interest_name=Bank",
            headers={"HX-Request": "true", "HX-Target": "additional-interest-report-estimate"},
        )

    assert full.status_code == 200
    assert "Expiring policies" in full.text
    assert "Additional Interests" in full.text
    assert 'id="report-estimate"' in full.text

    assert estimate.status_code == 200
    assert 'id="report-estimate"' in estimate.text
    assert "60-day expiring policies" in estimate.text

    assert interest.status_code == 200
    assert 'id="additional-interest-report-estimate"' in interest.text


def test_policy_detail_back_href_accepts_alt_list_url(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, "alt-back.db", _seed) as client:
        listing = client.get("/database-alt/policies")
        assert listing.status_code == 200

        detail = client.get(
            "/database/policies/2",
            params={"back": "/database-alt/policies?query=Fleet"},
        )
        rejected = client.get(
            "/database/policies/2",
            params={"back": "/database-alt/policies?bogus=1"},
        )

    assert detail.status_code == 200
    assert (
        "/database-alt/policies?query=Fleet" in detail.text
        or "/database-alt/policies%3Fquery%3DFleet" in detail.text
    )
    assert rejected.status_code == 200
    assert "/database-alt/policies?bogus=1" not in rejected.text
