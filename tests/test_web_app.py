from __future__ import annotations

import os

from fastapi import Request
from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import AppUser, init_db
from core.extraction_contract import get_extraction_config
from core.platform.unit_of_work import UnitOfWork
from web.app import _build_runtime, create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _use_local_runtime_for_presentation_test(monkeypatch):
    """Header tests isolate middleware; production startup has dedicated tests."""
    from core.platform.runtime import AppRuntime

    monkeypatch.setattr("web.app._build_runtime", lambda settings: AppRuntime())


def test_health_endpoints_report_live_and_ready(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-health.db"))

    with TestClient(create_app()) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        ready = client.get("/health/ready")

    assert ready.status_code == 200
    assert ready.json() == {"status": "ok"}


def test_api_documentation_is_not_public(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-docs.db"))

    with TestClient(create_app()) as client:
        docs = client.get("/docs")
        redoc = client.get("/redoc")

    assert docs.status_code == 404
    assert docs.json()["error_code"] == "http.404"
    assert redoc.status_code == 404


def test_openapi_document_is_not_public(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-openapi.db"))

    with TestClient(create_app()) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 404
    assert "paths" not in response.text


def test_anonymous_responses_do_not_get_the_no_store_header(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-anon-cache.db"))

    with TestClient(create_app()) as client:
        response = client.get("/health/live")

    assert "Cache-Control" not in response.headers


def test_security_headers_and_request_metadata_are_added(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-security.db"))
    supplied_request_id = "b650b40e-e1b8-4a96-bc3d-e5df09f12c57"

    with TestClient(create_app()) as client:
        response = client.get("/health/live", headers={"X-Request-ID": supplied_request_id})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == supplied_request_id
    assert response.headers["X-Correlation-ID"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "same-origin"
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "sha256-" not in csp
    assert "'unsafe-inline'" not in csp
    # Gmail connect redirects a form POST to Google; Chromium enforces
    # form-action on that redirect.
    assert "form-action 'self' https://accounts.google.com" in csp
    assert "Strict-Transport-Security" not in response.headers


def test_responses_include_application_and_database_server_timing(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-timing.db"))

    with TestClient(create_app()) as client:
        response = client.get("/health/ready")

    timing = response.headers["Server-Timing"]
    assert "app;dur=" in timing
    assert "db;dur=" in timing
    assert 'desc="1 queries"' in timing


def test_invalid_request_identifier_is_replaced(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-request-id.db"))

    with TestClient(create_app()) as client:
        response = client.get("/health/live", headers={"X-Request-ID": "not-a-uuid"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] != "not-a-uuid"


def test_untrusted_host_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-host.db"))
    _use_local_runtime_for_presentation_test(monkeypatch)
    settings = WebSettings(
        environment="production",
        public_origin="https://coi.example.com",
        allowed_hosts=("coi.example.com",),
    )

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/health/live", headers={"Host": "attacker.example"})

    assert response.status_code == 400


def test_production_responses_include_hsts(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-hsts.db"))
    _use_local_runtime_for_presentation_test(monkeypatch)
    settings = WebSettings(
        environment="production",
        public_origin="https://coi.example.com",
        allowed_hosts=("testserver",),
    )

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.headers["Strict-Transport-Security"].startswith("max-age=31536000")


def test_persistent_session_resolves_context_and_enforces_csrf(monkeypatch, tmp_path):
    db_path = tmp_path / "web-session-middleware.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="operator", status="approved")
        uow.session.add(user)
        uow.session.flush()
        user_id = int(user.id)
        created = WebSessionService(uow.session).create(user_id)
        uow.commit()

    app = create_app()

    @app.post("/test/mutation")
    def mutation(request: Request):
        return {"user_id": request.state.context.user_id}

    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        missing = client.post("/test/mutation")
        cross_origin = client.post(
            "/test/mutation",
            headers={
                "X-CSRF-Token": created.csrf_token,
                "Origin": "https://attacker.example",
            },
        )
        accepted = client.post(
            "/test/mutation",
            headers={"X-CSRF-Token": created.csrf_token},
        )

    assert missing.status_code == 403
    assert missing.json()["error_code"] == "csrf.invalid"
    assert cross_origin.status_code == 403
    assert cross_origin.json()["error_code"] == "csrf.invalid_origin"
    assert accepted.status_code == 200
    assert accepted.json() == {"user_id": user_id}


def test_development_accepts_localhost_and_loopback_origin_aliases(monkeypatch, tmp_path):
    db_path = tmp_path / "web-dev-origin.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="operator", status="approved")
        uow.session.add(user)
        uow.session.flush()
        user_id = int(user.id)
        created = WebSessionService(uow.session).create(user_id)
        uow.commit()

    settings = WebSettings(
        environment="development",
        public_origin="http://127.0.0.1:8081",
        allowed_hosts=("testserver", "localhost", "127.0.0.1"),
    )
    app = create_app(settings, rate_limiter=MemoryRateLimiter())

    @app.post("/test/mutation")
    def mutation(request: Request):
        return {"user_id": request.state.context.user_id}

    with TestClient(app, base_url="http://localhost:8081") as client:
        client.cookies.set("coi_session", created.raw_token)
        loopback_origin = client.post(
            "/test/mutation",
            headers={
                "X-CSRF-Token": created.csrf_token,
                "Origin": "http://127.0.0.1:8081",
            },
        )
        localhost_origin = client.post(
            "/test/mutation",
            headers={
                "X-CSRF-Token": created.csrf_token,
                "Origin": "http://localhost:8081",
            },
        )

    assert loopback_origin.status_code == 200
    assert loopback_origin.json() == {"user_id": user_id}
    assert localhost_origin.status_code == 200
    assert localhost_origin.json() == {"user_id": user_id}


def test_literal_null_origin_header_is_rejected(monkeypatch, tmp_path):
    """Browsers may send Origin: null; that must not bypass CSRF origin checks."""
    db_path = tmp_path / "web-null-origin.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="operator", status="approved")
        uow.session.add(user)
        uow.session.flush()
        user_id = int(user.id)
        created = WebSessionService(uow.session).create(user_id)
        uow.commit()

    app = create_app()

    @app.post("/test/mutation")
    def mutation(request: Request):
        return {"user_id": request.state.context.user_id}

    with TestClient(app) as client:
        client.cookies.set("coi_session", created.raw_token)
        response = client.post(
            "/test/mutation",
            headers={
                "X-CSRF-Token": created.csrf_token,
                "Origin": "null",
            },
        )

    assert response.status_code == 403
    assert response.json()["error_code"] == "csrf.invalid_origin"


def test_invalid_session_cookie_is_cleared(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-invalid-session.db"))

    with TestClient(create_app()) as client:
        client.cookies.set("coi_session", "invalid-session-token")
        response = client.get("/health/live")

    assert response.status_code == 200
    assert "coi_session=" in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]


def test_static_assets_skip_session_lookup_and_keep_cookie(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-static-session.db"))

    with TestClient(create_app()) as client:
        client.cookies.set("coi_session", "invalid-session-token")
        response = client.get("/static/css/tokens.css")

    assert response.status_code == 200
    assert "set-cookie" not in response.headers


def test_static_css_cache_control_depends_on_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-static-cache.db"))

    with TestClient(create_app()) as client:
        development = client.get("/static/css/tokens.css")
    assert development.status_code == 200
    assert development.headers["Cache-Control"] == "no-cache"

    _use_local_runtime_for_presentation_test(monkeypatch)

    production_settings = WebSettings(
        environment="production",
        public_origin="https://coi.example.com",
        allowed_hosts=("testserver",),
    )
    with TestClient(create_app(production_settings, rate_limiter=MemoryRateLimiter())) as client:
        production = client.get("/static/css/tokens.css")
    assert production.status_code == 200
    assert production.headers["Cache-Control"] == "public, max-age=300"


def test_build_runtime_bridges_web_gemini_key_into_extraction_executor(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-runtime-key.db"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("WEB_REPORT_JOBS_DISPATCH", "")
    settings = WebSettings(
        environment="development",
        public_origin="http://127.0.0.1:8080",
        allowed_hosts=("127.0.0.1", "localhost", "testserver"),
        extraction_jobs_inline_enabled=True,
        gemini_api_key="sentinel-web-gemini-key",
        extraction_config=get_extraction_config({"EXTRACTION_PROVIDER": "gemini"}),
    )

    runtime = _build_runtime(settings)
    try:
        assert runtime.settings.gemini_api_key == "sentinel-web-gemini-key"
        executor = runtime.extraction_job_executor()
        assert executor.api_key == "sentinel-web-gemini-key"
        assert "GEMINI_API_KEY" not in os.environ
    finally:
        runtime.engine.dispose()


def test_build_runtime_default_branch_uses_web_gemini_key(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-runtime-key-default.db"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    settings = WebSettings(
        environment="development",
        public_origin="http://127.0.0.1:8080",
        allowed_hosts=("127.0.0.1", "localhost", "testserver"),
        gemini_api_key="sentinel-web-gemini-key",
        extraction_config=get_extraction_config({"EXTRACTION_PROVIDER": "gemini"}),
    )

    runtime = _build_runtime(settings)
    try:
        assert runtime.settings.gemini_api_key == "sentinel-web-gemini-key"
        assert runtime.extraction_job_executor().api_key == "sentinel-web-gemini-key"
        assert "GEMINI_API_KEY" not in os.environ
    finally:
        runtime.engine.dispose()


def test_production_origin_must_use_https():
    try:
        WebSettings.from_env(
            {
                "APP_ENV": "production",
                "WEB_PUBLIC_ORIGIN": "http://coi.example.com",
            }
        )
    except ValueError as exc:
        assert "HTTPS" in str(exc)
    else:
        raise AssertionError("Production HTTP origin was accepted")


def test_request_body_cap_rejects_declared_oversize_before_session_lookup(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-body-declared.db"))
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        max_request_bytes=1024,
    )
    app = create_app(settings, rate_limiter=MemoryRateLimiter())
    seen: list[str] = []

    @app.post("/test/body")
    async def body(request: Request):
        seen.append(request.url.path)
        return {"ok": True}

    with TestClient(app) as client:
        response = client.post(
            "/test/body",
            content=b"x",
            headers={"Content-Length": str(1024 * 1024), "Content-Type": "text/plain"},
        )

    assert response.status_code == 413
    assert response.json()["error_code"] == "payload.too_large"
    assert response.json()["field_errors"] == []
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert seen == []


def test_request_body_cap_cuts_off_chunked_body_without_content_length(monkeypatch, tmp_path):
    """A streamed body with no Content-Length is refused once its bytes pass the cap."""
    import asyncio

    from web.middleware.security import BodyLimitMiddleware

    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        max_request_bytes=100,
    )
    consumed: list[int] = []

    async def inner(scope, receive, send):
        total = 0
        while True:
            message = await receive()
            total += len(message.get("body", b""))
            consumed.append(total)
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = BodyLimitMiddleware(inner, settings=settings, path_max_bytes={"/big": 10_000})
    chunks = [b"a" * 60, b"b" * 60, b"c" * 60]
    sent: list[dict] = []

    async def run(path: str):
        pending = list(chunks)

        async def receive():
            body = pending.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(pending)}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "path": path, "headers": []}
        await middleware(scope, receive, send)

    asyncio.run(run("/small"))
    start = sent[0]
    assert start["type"] == "http.response.start"
    assert start["status"] == 413
    # The second chunk crossed the cap; the third was never read.
    assert consumed == [60]
    assert not any(message.get("body") == b"ok" for message in sent)

    sent.clear()
    consumed.clear()
    asyncio.run(run("/big"))
    assert sent[0]["status"] == 200
    assert consumed[-1] == 180


def test_request_body_cap_is_read_from_environment():
    settings = WebSettings.from_env(
        {"WEB_MAX_REQUEST_BYTES": "2048", "WEB_PUBLIC_ORIGIN": "http://127.0.0.1:8080"}
    )
    assert settings.max_request_bytes == 2048
    assert WebSettings.from_env(
        {"WEB_PUBLIC_ORIGIN": "http://127.0.0.1:8080"}
    ).max_request_bytes == (1024 * 1024)


def test_access_log_query_filter_is_installed_without_a_log_config(monkeypatch, tmp_path):
    import logging

    from core.platform.log_streams import StripAccessQueryFilter

    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-access-filter.db"))
    access = logging.getLogger("uvicorn.access")
    for item in list(access.filters):
        if isinstance(item, StripAccessQueryFilter):
            access.removeFilter(item)

    create_app()
    create_app()

    installed = [item for item in access.filters if isinstance(item, StripAccessQueryFilter)]
    assert len(installed) == 1
