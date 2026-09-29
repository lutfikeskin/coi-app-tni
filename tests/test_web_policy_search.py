"""Every policy search bar shares the Database search and ranks the best match first."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from core import business_time
from core.application.web_sessions import WebSessionService
from core.database import AppUser, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.test_web_database import _settings
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter

SEARCH_BARS = (
    "/coi/create/search",
    "/cancellation/create/search",
    "/no-loss/create/search",
)


def _seed_similar_numbers(engine, count: int = 15):
    """Policies sharing a prefix; the target is the least recently updated."""
    with UnitOfWork(engine) as uow:
        user = AppUser(email="search@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        today = business_time.today()
        for index in range(1, count + 1):
            uow.session.add(
                Policy(
                    policy_number=f"930035-{index:04d}",
                    insured_name=f"Harbor Fleet {index}",
                    carrier_name="GEICO",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=30),
                    expiration_date=today + timedelta(days=335),
                    policy_status="active",
                    status="Active",
                    updated_at=datetime(2026, 1, 1) + timedelta(days=index),
                )
            )
        uow.commit()
        return session


def _first_option(html: str) -> str:
    return html.split('role="option"', 1)[1].split("<strong>", 1)[1].split("</strong>", 1)[0]


@pytest.mark.parametrize("path", SEARCH_BARS)
def test_search_bars_rank_exact_and_separator_free_matches_first(monkeypatch, tmp_path, path):
    db_path = tmp_path / "policy-search-bars.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed_similar_numbers(init_db(str(db_path)))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        exact = client.get(path, params={"query": "930035-0001"}, headers={"HX-Request": "true"})
        compact = client.get(path, params={"query": "9300350001"}, headers={"HX-Request": "true"})
        spaced = client.get(path, params={"query": "930035 0001"}, headers={"HX-Request": "true"})
        prefix = client.get(path, params={"query": "930035"}, headers={"HX-Request": "true"})

    for response in (exact, compact, spaced):
        assert response.status_code == 200
        assert _first_option(response.text) == "930035-0001"
    assert prefix.text.count('role="option"') == 10
    assert "Showing 10 of 15 matches. Keep typing to narrow the list." in prefix.text
    assert "Keep typing" not in exact.text


def test_database_search_ranks_best_match_unless_a_column_sort_is_chosen(monkeypatch, tmp_path):
    db_path = tmp_path / "policy-search-database.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed_similar_numbers(init_db(str(db_path)), count=30)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        searched = client.get("/database/policies", params={"query": "9300350001", "group": "0"})
        column_sort = client.get(
            "/database/policies",
            params={"query": "930035", "sort": "policy_number_desc", "group": "0"},
        )

    assert searched.status_code == 200
    assert "930035-0001" in searched.text
    assert "930035-0010" not in searched.text
    assert '<input type="hidden" name="sort" value="updated_desc">' in searched.text
    assert column_sort.text.index("930035-0030") < column_sort.text.index("930035-0029")


def test_dashboard_lookup_ranks_the_exact_policy_first(monkeypatch, tmp_path):
    db_path = tmp_path / "policy-search-dashboard.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed_similar_numbers(engine, count=15)
    with UnitOfWork(engine) as uow:
        today = business_time.today()
        # Longer numbers containing the exact one, all updated more recently.
        for index in range(1, 13):
            uow.session.add(
                Policy(
                    policy_number=f"930035-0001{index:02d}",
                    insured_name=f"Newer Fleet {index}",
                    carrier_name="GEICO",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=30),
                    expiration_date=today + timedelta(days=335),
                    policy_status="active",
                    status="Active",
                    updated_at=datetime(2026, 6, 1) + timedelta(days=index),
                )
            )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        dashboard = client.get("/dashboard", params={"query": "9300350001"})

    assert dashboard.status_code == 200
    lookup = dashboard.text.split('aria-labelledby="lookup-title"', 1)[1]
    assert ">930035-0001<" in lookup


def test_search_inputs_replace_in_flight_requests():
    from pathlib import Path

    fragments = Path("web/templates/fragments")
    for name in (
        "create_coi_policy_search.html",
        "create_cancellation_policy_search.html",
        "create_no_loss_policy_search.html",
        "database_policies_content.html",
        "database_customers_content.html",
    ):
        assert 'hx-sync="this:replace"' in (fragments / name).read_text(encoding="utf-8"), name
