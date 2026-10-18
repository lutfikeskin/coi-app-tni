from __future__ import annotations

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.presenters.whats_new import (
    MILESTONES,
    PLATFORM,
    RELEASES,
    SECURITY,
    STAFF,
    present_whats_new,
)
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _client_for(monkeypatch, tmp_path, *, role: str):
    db_path = tmp_path / f"whats-new-{role}.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    with UnitOfWork(init_db(str(db_path))) as uow:
        user = AppUser(email=f"{role}@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
    client = TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter()))
    client.cookies.set("coi_session", session.raw_token)
    return client


def test_release_data_is_consistent():
    slugs = [release.slug for release in RELEASES]
    assert len(slugs) == len(set(slugs))
    assert slugs == sorted(slugs, reverse=True), "newest release first"
    for release in RELEASES:
        assert release.sections
        for section in release.sections:
            assert section.topic in {STAFF, SECURITY, PLATFORM}
            for entry in section.entries:
                assert entry.title or entry.text
    assert {milestone.slug for milestone in MILESTONES} <= set(slugs)


def test_topic_filter_keeps_only_matching_sections():
    view = present_whats_new("security")
    assert view.topic == SECURITY
    assert view.releases
    assert all(s.topic == SECURITY for r in view.releases for s in r.sections)
    assert view.milestones == ()
    assert view.not_shipped == ()
    assert [current for *_, current in view.tabs] == [False, False, True, False]


def test_unknown_topic_shows_everything():
    view = present_whats_new("<script>")
    assert view.topic == ""
    assert len(view.releases) == len(RELEASES)
    assert view.milestones and view.not_shipped


def test_operator_sees_whats_new_page_and_nav_link(monkeypatch, tmp_path):
    with _client_for(monkeypatch, tmp_path, role="user") as client:
        response = client.get("/whats-new")

    assert response.status_code == 200
    assert 'href="/whats-new" aria-current="page"' in response.text
    assert "What&#39;s new" in response.text
    assert RELEASES[0].label in response.text
    assert 'id="release-not-shipped"' in response.text


def test_topic_tab_filters_page(monkeypatch, tmp_path):
    with _client_for(monkeypatch, tmp_path, role="admin") as client:
        response = client.get("/whats-new?topic=platform")

    assert response.status_code == 200
    assert 'href="/whats-new?topic=platform" aria-current="page"' in response.text
    assert "wn-topic-staff" not in response.text
    assert "wn-topic-platform" in response.text


def test_anonymous_whats_new_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "whats-new-anon.db"))
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/whats-new")

    assert response.status_code == 401
