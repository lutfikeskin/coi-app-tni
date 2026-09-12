from starlette.requests import Request
from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.htmx import hx_target_id, is_htmx_request, wants_partial_page
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _request(*, method: str = "GET", **headers: str) -> Request:
    encoded = [(name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()]
    return Request({"type": "http", "method": method, "path": "/", "headers": encoded})


def test_hx_target_id_accepts_legacy_and_htmx_4_values() -> None:
    assert hx_target_id(_request(hx_target="database-page-content")) == "database-page-content"
    assert hx_target_id(_request(hx_target="#database-page-content")) == "database-page-content"
    assert hx_target_id(_request(hx_target="DIV#Database-Page-Content")) == "Database-Page-Content"


def test_partial_page_negotiation_accepts_legacy_and_htmx_4_partial() -> None:
    assert wants_partial_page(_request(hx_request="true"))
    assert wants_partial_page(_request(hx_request="true", hx_request_type="partial"))


def test_full_boosted_and_history_requests_require_full_page() -> None:
    assert not wants_partial_page(_request(hx_request="true", hx_request_type="full"))
    assert not wants_partial_page(_request(hx_request="true", hx_boosted="true"))
    assert not wants_partial_page(
        _request(hx_request="true", hx_history_restore_request="true")
    )


def test_htmx_detection_remains_independent_of_page_selection() -> None:
    request = _request(method="POST", hx_request="true", hx_request_type="full")
    assert is_htmx_request(request)
    assert not wants_partial_page(request)


def test_database_page_negotiates_actual_full_and_partial_responses(
    monkeypatch, tmp_path
) -> None:
    db_path = tmp_path / "htmx-negotiation.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        uow.commit()

    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        partial = client.get(
            "/database/policies",
            headers={
                "HX-Request": "true",
                "HX-Request-Type": "partial",
                "HX-Target": "main#database-page-content",
            },
        )
        boosted = client.get(
            "/database/policies",
            headers={"HX-Request": "true", "HX-Boosted": "true"},
        )
        full = client.get(
            "/database/policies",
            headers={"HX-Request": "true", "HX-Request-Type": "full"},
        )

    assert partial.status_code == 200
    assert "<!doctype html>" not in partial.text.lower()
    assert "database-page-content" in partial.text
    assert "hx-request-type" in partial.headers["Vary"].lower()
    for response in (boosted, full):
        assert response.status_code == 200
        assert "<!doctype html>" in response.text.lower()
        assert "hx-boosted" in response.headers["Vary"].lower()
