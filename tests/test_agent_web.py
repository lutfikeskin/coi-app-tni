"""HTTP contract for the in-app assistant: access, CSRF, streaming and safety."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from core import business_time
from core.agent_models import AgentBudget
from core.application.web_sessions import WebSessionService
from core.database import AppUser, init_db
from core.platform.unit_of_work import UnitOfWork
from integrations.agent.pydantic_runtime import PydanticAIRuntime
from tests.agent_support import seed_policies
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _returned(messages):
    return any(part.part_kind == "tool-return" for part in messages[-1].parts)


async def _answer(messages, info):
    if _returned(messages):
        yield "Found **9300217157**. <img src=x onerror=alert(1)> [link](javascript:alert(1))"
        return
    yield {0: DeltaToolCall(name="policy_search", json_args='{"query": "9300217157"}')}


def _user(engine, role: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"{role}@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


@pytest.fixture
def app_env(monkeypatch, tmp_path):
    db_path = tmp_path / "agent-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake-model")
    engine = init_db(str(db_path))
    ids = seed_policies(engine)
    return engine, ids


def _client(stream=_answer):
    client = TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter()))
    client.__enter__()
    client.app.state.runtime.agent.runtime_factory = lambda settings: PydanticAIRuntime(
        FunctionModel(stream_function=stream)
    )
    return client


def _headers(session):
    return {"X-CSRF-Token": session.csrf_token, "Origin": "http://testserver"}


def _events(text: str) -> list[dict]:
    frames = [frame for frame in text.split("\n\n") if frame.strip()]
    events = []
    for frame in frames:
        data = [line[5:].strip() for line in frame.splitlines() if line.startswith("data:")]
        events.append(json.loads("\n".join(data)))
    return events


def test_shell_shows_the_panel_only_to_admins_when_enabled(app_env, monkeypatch):
    engine, _ = app_env
    admin = _user(engine, "admin")
    operator = _user(engine, "operator")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        assert 'id="agent-panel"' in client.get("/dashboard").text
        client.cookies.set("coi_session", operator.raw_token)
        assert 'id="agent-panel"' not in client.get("/dashboard").text
        assert client.get("/agent/sessions").status_code == 403
    finally:
        client.__exit__(None, None, None)
    monkeypatch.setenv("AGENT_ENABLED", "false")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        assert 'id="agent-panel"' not in client.get("/dashboard").text
        response = client.get("/agent/sessions")
        assert response.status_code == 403
        assert response.json()["error_code"] == "agent.disabled"
    finally:
        client.__exit__(None, None, None)


def test_anonymous_and_missing_csrf_requests_are_refused(app_env):
    engine, _ = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        assert client.get("/agent/sessions").status_code in {401, 303}
        client.cookies.set("coi_session", admin.raw_token)
        assert client.post("/agent/sessions", json={}).status_code == 403
    finally:
        client.__exit__(None, None, None)


_SOME_ID = "00000000-0000-0000-0000-000000000000"
# Every state-changing /agent route, with a body it would otherwise accept.
UNSAFE_AGENT_ROUTES = [
    ("POST", "/agent/sessions", {}),
    ("POST", "/agent/sessions/{session_id}/title", {"title": "Renamed"}),
    ("DELETE", "/agent/sessions/{session_id}", None),
    (
        "POST",
        "/agent/sessions/{session_id}/turns",
        {"message": "hi", "expected_version": 1, "idempotency_key": "a" * 24},
    ),
    ("POST", "/agent/sessions/{session_id}/runs/{run_id}/cancel", {}),
    ("POST", "/agent/sessions/{session_id}/runs/{run_id}/feedback", {"rating": "up"}),
    (
        "POST",
        "/agent/sessions/{session_id}/actions/{action_id}/confirm",
        {"idempotency_key": "b" * 24},
    ),
]
CSRF_ATTACKS = {
    "no_token": (lambda session: {"Origin": "http://testserver"}, "csrf.invalid"),
    "wrong_token": (
        lambda session: {"X-CSRF-Token": "not-the-token", "Origin": "http://testserver"},
        "csrf.invalid",
    ),
    "foreign_origin": (
        lambda session: {"X-CSRF-Token": session.csrf_token, "Origin": "https://evil.example"},
        "csrf.invalid_origin",
    ),
    "cross_site": (
        lambda session: {**_headers(session), "Sec-Fetch-Site": "cross-site"},
        "csrf.cross_site",
    ),
}


def test_the_csrf_cases_cover_every_unsafe_agent_route():
    from web.routes.agent import router

    unsafe = {
        (method, route.path)
        for route in router.routes
        for method in route.methods - {"GET", "HEAD", "OPTIONS"}
    }
    assert unsafe == {(method, path) for method, path, _ in UNSAFE_AGENT_ROUTES}


@pytest.mark.parametrize("attack", sorted(CSRF_ATTACKS))
@pytest.mark.parametrize(("method", "path", "body"), UNSAFE_AGENT_ROUTES)
def test_every_unsafe_agent_route_refuses_requests_without_csrf_proof(
    app_env, method, path, body, attack
):
    """I10: CSRF token, Origin allow-list and Sec-Fetch-Site, route by route."""

    from core.agent_models import AgentRun, AgentSession

    engine, _ = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        session_id = client.post("/agent/sessions", json={}, headers=_headers(admin)).json()["id"]
        url = path.format(session_id=session_id, run_id=_SOME_ID, action_id=_SOME_ID)
        headers, code = CSRF_ATTACKS[attack]
        response = client.request(method, url, json=body, headers=headers(admin))
        assert response.status_code == 403
        assert response.json()["error_code"] == code
    finally:
        client.__exit__(None, None, None)
    with UnitOfWork(engine) as uow:
        sessions = uow.session.query(AgentSession).all()
        assert [(row.id, row.title) for row in sessions] == [(session_id, None)]
        assert uow.session.query(AgentRun).count() == 0


def test_full_turn_streams_safe_html_and_reloads(app_env):
    engine, ids = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        created = client.post("/agent/sessions", json={}, headers=_headers(admin))
        assert created.status_code == 201
        session_id = created.json()["id"]
        body = {
            "message": "Find 9300217157",
            "expected_version": 1,
            "idempotency_key": "a" * 24,
            "page_context": {"resource_type": "policy", "resource_id": ids["auto"]},
        }
        response = client.post(
            f"/agent/sessions/{session_id}/turns", json=body, headers=_headers(admin)
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        events = _events(response.text)
        assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
        assert events[0]["type"] == "run.started"
        assert events[0]["data"]["page"]["resource_id"] == ids["auto"]
        final = events[-1]
        assert final["type"] == "run.completed"
        html = final["data"]["html"]
        assert "<strong>9300217157</strong>" in html
        assert "<img" not in html and "<a" not in html
        assert "&lt;img" in html
        assert all(source["href"].startswith("/database/") for source in final["data"]["sources"])

        duplicate = client.post(
            f"/agent/sessions/{session_id}/turns", json=body, headers=_headers(admin)
        )
        assert duplicate.json()["duplicate"] is True

        run_id = events[0]["run_id"]
        feedback_url = f"/agent/sessions/{session_id}/runs/{run_id}/feedback"
        rated = client.post(
            feedback_url,
            json={"rating": "down", "comment": "Missed CG-7713"},
            headers=_headers(admin),
        )
        assert rated.status_code == 200 and rated.json()["feedback"] == "down"
        assert (
            client.post(feedback_url, json={"rating": "meh"}, headers=_headers(admin)).status_code
            == 400
        )
        page = client.get("/admin/assistant")
        assert "Reply time" in page.text
        quality = client.get("/admin/assistant?tab=quality")
        assert "Missed CG-7713" in quality.text

        view = client.get(f"/agent/sessions/{session_id}").json()
        assert view["runs"][0]["feedback"] == "down"
        assert [message["role"] for message in view["messages"]] == ["user", "assistant"]
        assert "&lt;img" in view["messages"][1]["html"]
    finally:
        client.__exit__(None, None, None)


def test_web_preserves_anthropic_transcript_and_only_sends_new_chat_to_luna(app_env, monkeypatch):
    from core.agent_models import AgentRun
    from tests.agent_responses import mark_anthropic_history, mock_responses

    engine, _ = app_env
    admin = _user(engine, "admin")
    monkeypatch.delenv("AGENT_MODEL")
    monkeypatch.delenv("AGENT_PROVIDER", raising=False)
    settings = WebSettings.from_env(
        {"WEB_PUBLIC_ORIGIN": "http://testserver", "OPENAI_API_KEY": "offline"}
    )
    sent = mock_responses(monkeypatch, "Fresh **answer**.")
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        client.headers.update(_headers(admin))
        host = client.app.state.runtime.agent
        host.runtime_factory = lambda _: PydanticAIRuntime(FunctionModel(stream_function=_answer))
        old = client.post("/agent/sessions", json={}).json()["id"]
        body = {"message": "Old turn", "expected_version": 1, "idempotency_key": "a" * 24}
        old_run = _events(client.post(f"/agent/sessions/{old}/turns", json=body).text)[0]["run_id"]
        with UnitOfWork(engine) as uow:
            mark_anthropic_history(uow.session, uow.session.get(AgentRun, old_run))
            uow.commit()
        host.runtime_factory = None
        body.update(message="New turn", expected_version=2, idempotency_key="b" * 24)
        refused = client.post(f"/agent/sessions/{old}/turns", json=body)
        assert refused.status_code == 409 and refused.json()["error_code"] == "agent.config_changed"
        assert not sent
        assert client.get(f"/agent/sessions/{old}").json()["messages"][0]["text"] == "Old turn"
        fresh = client.post("/agent/sessions", json={}).json()["id"]
        response = client.post(
            f"/agent/sessions/{fresh}/turns", json=dict(body, expected_version=1)
        )
        events = _events(response.text)
        assert events[-1]["type"] == "run.completed"
        assert "<strong>answer</strong>" in events[-1]["data"]["html"]
        assert all("legacy prompt" not in json.dumps(body["input"]) for _, body in sent)
        assert sent[-1][1]["model"] == "gpt-6-luna"
        with UnitOfWork(engine) as uow:
            run = uow.session.get(AgentRun, events[0]["run_id"])
            assert run.charged_tokens == 2100
            assert run.manifest["usage"] == {
                "cache_read_tokens": 1000,
                "cache_write_tokens": 400,
                "estimated_cost_usd": pytest.approx(0.00017),
            }


def test_invalid_and_oversized_bodies_are_rejected(app_env):
    engine, _ = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        session_id = client.post("/agent/sessions", json={}, headers=_headers(admin)).json()["id"]
        url = f"/agent/sessions/{session_id}/turns"
        extra = {
            "message": "hi",
            "expected_version": 1,
            "idempotency_key": "b" * 20,
            "tenant_id": 2,
        }
        assert client.post(url, json=extra, headers=_headers(admin)).status_code == 400
        huge = {"message": "x" * 20_000, "expected_version": 1, "idempotency_key": "c" * 20}
        assert client.post(url, json=huge, headers=_headers(admin)).status_code == 413
        assert client.get("/agent/sessions/not-a-real-id").status_code == 400
    finally:
        client.__exit__(None, None, None)


def test_oversized_bodies_are_refused_before_they_are_buffered(app_env):
    engine, _ = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        session_id = client.post("/agent/sessions", json={}, headers=_headers(admin)).json()["id"]
        url = f"/agent/sessions/{session_id}/turns"
        headers = {**_headers(admin), "Content-Type": "application/json"}

        # A declared length above the cap is refused without reading the stream.
        consumed: list[int] = []

        def _never_read():
            consumed.append(1)
            yield b"{}"

        declared = client.post(
            url, content=_never_read(), headers={**headers, "Content-Length": "999999"}
        )
        assert declared.status_code == 413
        assert consumed == []

        # A chunked body with no length is refused once it crosses the cap.
        def _endless():
            for _ in range(200):
                yield b"x" * 1024

        streamed = client.post(url, content=_endless(), headers=headers)
        assert streamed.status_code == 413

        malformed = client.post(url, content=b"{}", headers={**headers, "Content-Length": "abc"})
        assert malformed.status_code == 400
    finally:
        client.__exit__(None, None, None)


@pytest.mark.anyio
async def test_body_reader_stops_pulling_chunks_once_the_cap_is_crossed():
    from starlette.requests import Request

    from core.application.errors import PayloadTooLargeError
    from web.routes.agent import MAX_BODY_BYTES, _bounded_body

    pulled: list[int] = []

    async def receive():
        pulled.append(1)
        return {"type": "http.request", "body": b"x" * 1024, "more_body": True}

    scope = {"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""}
    with pytest.raises(PayloadTooLargeError):
        await _bounded_body(Request(scope, receive))
    assert len(pulled) <= MAX_BODY_BYTES // 1024 + 1


def test_one_admin_cannot_read_another_admins_conversation(app_env):
    engine, _ = app_env
    first = _user(engine, "admin")
    with UnitOfWork(engine) as uow:
        user = AppUser(email="second@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        second = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
    client = _client()
    try:
        client.cookies.set("coi_session", first.raw_token)
        session_id = client.post("/agent/sessions", json={}, headers=_headers(first)).json()["id"]
        client.cookies.set("coi_session", second.raw_token)
        assert client.get(f"/agent/sessions/{session_id}").status_code == 404
        assert client.get("/agent/sessions").json() == {"sessions": []}
        response = client.delete(f"/agent/sessions/{session_id}", headers=_headers(second))
        assert response.status_code == 404
    finally:
        client.__exit__(None, None, None)


def test_assistant_admin_page_manages_skills(app_env, monkeypatch):
    monkeypatch.delenv("AGENT_PROVIDER", raising=False)
    engine, _ = app_env
    admin = _user(engine, "admin")
    operator = _user(engine, "operator")
    client = _client()
    try:
        client.cookies.set("coi_session", operator.raw_token)
        assert client.get("/admin/assistant").status_code == 403
        client.cookies.set("coi_session", admin.raw_token)
        with UnitOfWork(engine) as uow:
            uow.session.add(
                AgentBudget(tenant_id=1, day=business_time.today(), charged_tokens=1234, version=1)
            )
            uow.commit()
        page = client.get("/admin/assistant")
        assert page.status_code == 200
        assert "<dt>Provider</dt><dd>OpenAI</dd>" in page.text
        assert "Tokens charged" in page.text
        assert "<dt>Tokens charged</dt><dd>1,234</dd>" in page.text
        assert "daily limit" in page.text
        assert 'id="agent-panel"' in page.text
        skills_page = client.get("/admin/assistant?tab=skills")
        assert "coi-request-email" in skills_page.text
        # Built-in skills are read-only.
        assert "Built-in skills ship with the app" in skills_page.text
        form = {
            "_csrf": admin.csrf_token,
            "title": "Cargo certificate check",
            "description": "Use when a holder asks for cargo limits on a certificate.",
            "kind": "workflow",
            "body": "1. Find the cargo policy.\n2. Read coverages.\n3. Prepare the COI.",
        }
        created = client.post("/admin/assistant/skills", data=form, follow_redirects=False)
        assert created.status_code == 303
        # Back on the Skills tab with the new skill open.
        assert created.headers["location"] == (
            "/admin/assistant?tab=skills&skill=cargo-certificate-check"
        )
        opened = client.get(created.headers["location"]).text
        assert '<h2 id="assistant-skill-heading">Cargo certificate check</h2>' in opened
        with UnitOfWork(engine) as uow:
            from core.agent_models import AgentSkill

            skill_id = uow.session.query(AgentSkill.id).scalar()
        # Delete asks first; the page cannot restore a deleted skill.
        assert f'action="/admin/assistant/skills/{skill_id}/delete"' in opened
        assert 'data-confirm="Delete the skill “Cargo certificate check”?' in opened
        edit_form = client.get(
            "/admin/assistant?tab=skills&skill=cargo-certificate-check&edit=1"
        ).text
        assert f'action="/admin/assistant/skills/{skill_id}/edit"' in edit_form
        edited = client.post(
            f"/admin/assistant/skills/{skill_id}/edit",
            data={**form, "body": form["body"] + "\n4. Offer a Gmail draft."},
            follow_redirects=False,
        )
        assert edited.status_code == 303
        page = client.get(edited.headers["location"]).text
        assert "4. Offer a Gmail draft." in page and "v2" in page
        bad = client.post("/admin/assistant/skills", data={**form, "body": "short"})
        assert bad.status_code == 422 and "Check the skill fields." in bad.text
        # The add form opens again with what was typed.
        assert 'value="Cargo certificate check"' in bad.text
        bad_edit = client.post(
            f"/admin/assistant/skills/{skill_id}/edit",
            data={**form, "key": "cargo-certificate-check", "body": "too short"},
        )
        assert bad_edit.status_code == 422
        assert ">too short</textarea>" in bad_edit.text
        disabled = client.post(
            f"/admin/assistant/skills/{skill_id}/status",
            data={"_csrf": admin.csrf_token, "status": "disabled"},
            follow_redirects=False,
        )
        assert disabled.headers["location"].endswith("skill=cargo-certificate-check")
        filtered = client.get("/admin/assistant?tab=skills&filter=disabled").text
        assert "Disabled · 1" in filtered and "coi-request-email" not in filtered
        deleted = client.post(
            f"/admin/assistant/skills/{skill_id}/delete",
            data={"_csrf": admin.csrf_token},
            follow_redirects=False,
        )
        assert deleted.headers["location"] == "/admin/assistant?tab=skills"
    finally:
        client.__exit__(None, None, None)


def test_admin_usage_counts_only_this_tenants_replies(app_env):
    from core.agent_models import AgentRun, AgentSession

    engine, _ = app_env
    admin = _user(engine, "admin")
    with UnitOfWork(engine) as uow:
        user_id = uow.session.query(AppUser.id).filter_by(email="admin@example.com").scalar()
        # Another tenant's reply today (SQLite does not enforce the owner FK).
        uow.session.add(
            AgentSession(id="s-other", tenant_id=2, user_id=user_id, model="m", codec="c")
        )
        uow.session.add(
            AgentRun(
                tenant_id=2,
                user_id=user_id,
                session_id="s-other",
                turn_number=1,
                idempotency_key="k",
                status="completed",
                lease_expires_at=datetime.utcnow(),
                created_at=datetime.utcnow(),
            )
        )
        uow.commit()
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/assistant").text
    finally:
        client.__exit__(None, None, None)
    assert "<dt>Replies</dt><dd>0</dd>" in page


def test_skill_changes_need_a_recent_sign_in(app_env):
    from core.agent_models import AgentSkill
    from core.database import WebSession

    engine, _ = app_env
    admin = _user(engine, "admin")
    with UnitOfWork(engine) as uow:
        uow.session.get(WebSession, admin.id).recently_authenticated_at = (
            datetime.utcnow() - timedelta(minutes=16)
        )
        uow.commit()
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        assert client.get("/admin/assistant").status_code == 200  # reading is fine
        form = {
            "_csrf": admin.csrf_token,
            "title": "Cargo certificate check",
            "description": "Use when a holder asks for cargo limits on a certificate.",
            "kind": "workflow",
            "body": "1. Find the cargo policy.\n2. Read coverages.\n3. Prepare the COI.",
        }
        created = client.post(
            "/admin/assistant/skills",
            data=form,
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )
        assert created.status_code == 303
        assert created.headers["location"].startswith("/?next=")
        toggled = client.post(
            "/admin/assistant/skills/any-id/status",
            data={"_csrf": admin.csrf_token, "status": "active"},
            headers={"Accept": "application/json"},
        )
        assert toggled.status_code == 403
        assert toggled.json()["error_code"] == "auth.reauthentication_required"
        with UnitOfWork(engine) as uow:
            assert uow.session.query(AgentSkill).count() == 0
    finally:
        client.__exit__(None, None, None)


def test_crm_deal_links_redirect_to_the_configured_portal(app_env, monkeypatch):
    engine, _ = app_env
    admin = _user(engine, "admin")
    operator = _user(engine, "operator")
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", "https://tni.bitrix24.com/rest/7/secret-token/")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        response = client.get("/agent/crm/deals/102250", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "https://tni.bitrix24.com/crm/deal/details/102250/"
        client.cookies.set("coi_session", operator.raw_token)
        assert client.get("/agent/crm/deals/102250", follow_redirects=False).status_code == 403
    finally:
        client.__exit__(None, None, None)
    # The links come from assistant answers; they stop with the assistant (audit I4).
    monkeypatch.setenv("AGENT_ENABLED", "false")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        response = client.get("/agent/crm/deals/102250", follow_redirects=False)
        assert response.status_code == 403
        assert response.json()["error_code"] == "agent.disabled"
    finally:
        client.__exit__(None, None, None)


def test_page_hints_route_requires_access_and_returns_hints(app_env):
    engine, ids = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        hints = client.get(f"/agent/hints/policy/{ids['auto']}").json()["hints"]
        assert hints and "question" in hints[0]
        assert client.get("/agent/hints/policy/999999").json() == {"hints": []}
        assert client.get("/agent/hints/vehicle/1").status_code == 422
    finally:
        client.__exit__(None, None, None)


def test_agent_routes_build_service_off_the_event_loop(app_env):
    """A1-01: AgentHost.service() runs a DB lookup and must not block the event loop."""

    import asyncio

    from core.application.authorization import Capability

    engine, _ = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        agent_host = client.app.state.runtime.agent
        original = agent_host.service
        seen: list[tuple[bool, bool]] = []

        def spy(context, **kwargs):
            try:
                asyncio.get_running_loop()
                on_event_loop = True
            except RuntimeError:
                on_event_loop = False
            service = original(context, **kwargs)
            has_summary = Capability.DAILY_SUMMARY_READ in service.context.capabilities
            seen.append((on_event_loop, has_summary))
            return service

        agent_host.service = spy
        client.cookies.set("coi_session", admin.raw_token)
        assert client.get("/agent/sessions").status_code == 200
        created = client.post("/agent/sessions", json={}, headers=_headers(admin))
        assert created.status_code == 201
        session_id = created.json()["id"]
        turn = client.post(
            f"/agent/sessions/{session_id}/turns",
            json={"message": "Find 9300217157", "expected_version": 1, "idempotency_key": "z" * 24},
            headers=_headers(admin),
        )
        assert turn.status_code == 200
        assert len(seen) == 3
        assert all(not on_loop for on_loop, _ in seen)
        assert all(has_summary for _, has_summary in seen)
    finally:
        client.__exit__(None, None, None)


def test_web_panel_expires_staged_cards_on_failed_turn_and_shows_truncated_note(app_env):
    """F07 & F05: web SSE and reload keep staged cards expired on failed turns and preserve truncated text."""
    from pathlib import Path

    from pydantic_ai.exceptions import UsageLimitExceeded

    from core.application.agent.contracts import AgentUsage
    from core.application.agent.service import OUTPUT_TRUNCATED_NOTE
    from integrations.agent.pydantic_runtime import CODEC

    js = Path("web/static/js/agent.js").read_text(encoding="utf-8")
    assert "'agent.output_truncated'" in js
    assert "expirePendingCards(turn)" in js

    engine, _ = app_env
    admin = _user(engine, "admin")
    step = [0]

    async def stage_then_fail(messages, info):
        step[0] += 1
        if step[0] == 1:
            yield {
                0: DeltaToolCall(
                    name="report_prepare",
                    json_args=json.dumps({"kind": "expiring_policies", "days": 30}),
                )
            }
            return
        raise UsageLimitExceeded("budget")

    client = _client(stream=stage_then_fail)
    try:
        client.cookies.set("coi_session", admin.raw_token)
        session_id = client.post("/agent/sessions", json={}, headers=_headers(admin)).json()["id"]
        resp = client.post(
            f"/agent/sessions/{session_id}/turns",
            json={"message": "Prepare report", "expected_version": 1, "idempotency_key": "f" * 24},
            headers=_headers(admin),
        )
        events = _events(resp.text)
        assert any(e["type"] == "action.proposed" for e in events)
        assert events[-1]["type"] == "run.failed"
        assert events[-1]["data"]["code"] == "agent.budget_exceeded"
        reloaded = client.get(f"/agent/sessions/{session_id}").json()
        assert reloaded["runs"][0]["actions"][0]["status"] == "expired"

        class _TruncatedRuntime:
            codec = CODEC

            async def run(self, *, outcome, **kwargs):
                outcome.text = "Partial list item 1"
                outcome.truncated = True
                outcome.usage = AgentUsage(input_tokens=50, output_tokens=2048, requests=1)
                yield {"type": "assistant.delta", "text": outcome.text}

        client.app.state.runtime.agent.runtime_factory = lambda settings: _TruncatedRuntime()
        resp2 = client.post(
            f"/agent/sessions/{session_id}/turns",
            json={
                "message": "List policies",
                "expected_version": reloaded["version"],
                "idempotency_key": "g" * 24,
            },
            headers=_headers(admin),
        )
        events2 = _events(resp2.text)
        assert events2[-1]["type"] == "run.completed"
        assert "Partial list item 1" in events2[-1]["data"]["text"]
        assert OUTPUT_TRUNCATED_NOTE in events2[-1]["data"]["html"]
    finally:
        client.__exit__(None, None, None)


def test_assistant_admin_overview_shows_bitrix_bot_status(app_env):
    """Bitrix bot M5: /admin/assistant Overview shows last poll time and pending inbox count."""
    from core.bitrix_bot_models import BitrixBotInbox, BitrixBotState

    engine, _ = app_env
    admin = _user(engine, "admin")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        initial = client.get("/admin/assistant")
        assert initial.status_code == 200
        assert "<dt>Bitrix bot</dt>" in initial.text
        assert "No poll recorded" in initial.text
        assert "0 pending" in initial.text

        poll_utc = datetime(2026, 10, 26, 14, 30, 0)
        with UnitOfWork(engine) as uow:
            uow.session.add(BitrixBotState(tenant_id=1, bot_id=676, last_poll_at=poll_utc))
            for idx, (tenant_id, status) in enumerate(
                [
                    (1, "pending"),
                    (1, "pending"),
                    (1, "answered"),
                    (1, "processing"),
                    (2, "pending"),
                ],
                start=1,
            ):
                uow.session.add(
                    BitrixBotInbox(
                        tenant_id=tenant_id,
                        bitrix_event_id=f"ev-{idx}",
                        kind="message",
                        dialog_id="100",
                        bitrix_user_id="42",
                        is_private=True,
                        status=status,
                    )
                )
            uow.commit()

        updated = client.get("/admin/assistant")
        assert updated.status_code == 200
        expected_label = business_time.to_eastern(poll_utc).strftime("%b %d · %I:%M %p")
        assert f"Last poll {expected_label} ET" in updated.text
        assert "2 pending" in updated.text
    finally:
        client.__exit__(None, None, None)


def test_agent_routes_reject_oversized_int4_ids_and_non_hex_uuids(app_env, monkeypatch):
    """Audit L2 + I2: int4 upper bounds prevent PG 500s and _ID regex rejects non-UUID 36-char ids."""
    engine, _ = app_env
    admin = _user(engine, "admin")
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", "https://tni.bitrix24.com/rest/7/secret-token/")
    client = _client()
    try:
        client.cookies.set("coi_session", admin.raw_token)
        session_id = client.post("/agent/sessions", json={}, headers=_headers(admin)).json()["id"]

        # L2: integers past PostgreSQL int4 max (2_147_483_647) fail validation instead of 500.
        assert client.get("/agent/hints/policy/2147483648").status_code == 422
        assert client.get("/agent/hints/policy/0").status_code == 422
        assert client.get("/agent/crm/deals/2147483648", follow_redirects=False).status_code == 422
        assert client.get("/agent/crm/deals/0", follow_redirects=False).status_code == 422

        oversized_context = {
            "message": "hi",
            "expected_version": 1,
            "idempotency_key": "d" * 20,
            "page_context": {"resource_type": "policy", "resource_id": 2_147_483_648},
        }
        assert (
            client.post(
                f"/agent/sessions/{session_id}/turns",
                json=oversized_context,
                headers=_headers(admin),
            ).status_code
            == 400
        )
        oversized_version = {
            "message": "hi",
            "expected_version": 2_147_483_648,
            "idempotency_key": "e" * 20,
        }
        assert (
            client.post(
                f"/agent/sessions/{session_id}/turns",
                json=oversized_version,
                headers=_headers(admin),
            ).status_code
            == 400
        )

        # I2 + L4: non-UUID identifiers (including 36-char hex/hyphen garbage) are rejected.
        for bad_id in (
            "z" * 36,
            "00000000-0000-0000-0000-00000000000Z",
            "not-a-uuid-at-all-but-36-chars-long!",
            "-" * 36,
            "a" * 36,
            "0000-0000-0000-0000-0000-0000-000000",
            "00000000000000000000000000000000",
            "{00000000-0000-0000-0000-000000000000}",
        ):
            bad_resp = client.get(f"/agent/sessions/{bad_id}")
            assert bad_resp.status_code == 400
            assert bad_resp.json()["error_code"] == "agent.invalid_id"
        # A valid canonical UUID that does not exist passes validation and returns 404.
        assert client.get(f"/agent/sessions/{_SOME_ID}").status_code == 404
    finally:
        client.__exit__(None, None, None)


def test_agent_js_blocks_backslash_host_links_via_same_origin_url_check():
    """Audit L3: browser link filter validates origin and assigns canonical resolved.href."""
    from pathlib import Path

    js = Path("web/static/js/agent.js").read_text(encoding="utf-8")
    assert "new URL(source.href, location.origin)" in js
    assert "resolved.origin !== location.origin" in js
    assert "link.href = resolved.href;" in js
    assert "resolved.pathname + resolved.search + resolved.hash" not in js


def test_turn_stream_disconnect_closes_stream_and_finalizes_run(app_env):
    """Audit L9: ASGI disconnect while streaming closes the generator and cancels the run."""
    import asyncio
    from types import SimpleNamespace

    from core.agent_models import AgentRun
    from core.application.agent import service as service_module
    from core.application.authorization import UserRole, capabilities_for_role
    from core.application.context import RequestContext
    from core.audit import AuditActor
    from integrations.agent.pydantic_runtime import CODEC
    from web.routes.agent import create_turn

    engine, _ = app_env
    admin = _user(engine, "admin")
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())

    async def scenario():
        async with app.router.lifespan_context(app):
            with app.state.runtime.unit_of_work() as uow:
                user = uow.session.query(AppUser).filter_by(email="admin@example.com").one()
                ctx = RequestContext(
                    actor=AuditActor(user_id=user.id, email=user.email, role=user.role),
                    capabilities=capabilities_for_role(UserRole.ADMIN),
                    tenant_id=1,
                )

            started = asyncio.Event()
            first_chunk_sent = asyncio.Event()

            class _SlowRuntime:
                codec = CODEC

                async def run(self, *, outcome, **kwargs):
                    started.set()
                    await asyncio.sleep(60)
                    yield {"type": "assistant.delta", "text": "never"}

            app.state.runtime.agent.runtime_factory = lambda settings: _SlowRuntime()
            service = app.state.runtime.agent.service(ctx, web_session_id=admin.id)
            session = await service.create_session()
            payload = json.dumps(
                {"message": "hello", "expected_version": 1, "idempotency_key": "k" * 24}
            ).encode()

            async def req_receive():
                return {"type": "http.request", "body": payload, "more_body": False}

            from starlette.requests import Request as StarletteRequest

            req_scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "method": "POST",
                "path": f"/agent/sessions/{session['id']}/turns",
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
                "app": app,
            }
            request = StarletteRequest(req_scope, req_receive)
            request.state.web_session = SimpleNamespace(id=admin.id)
            response = await create_turn(session["id"], request, ctx)

            sent_chunks: list[bytes] = []

            async def send(message):
                if message["type"] == "http.response.body" and message.get("body"):
                    sent_chunks.append(message["body"])
                    first_chunk_sent.set()

            async def disconnect_receive():
                await first_chunk_sent.wait()
                await started.wait()
                return {"type": "http.disconnect"}

            await response(req_scope, disconnect_receive, send)
            if service_module._BACKGROUND_TASKS:
                await asyncio.gather(*list(service_module._BACKGROUND_TASKS))
            return session["id"], sent_chunks

    session_id, sent_chunks = asyncio.run(scenario())
    assert sent_chunks and b"run.started" in sent_chunks[0]
    assert not service_module._BACKGROUND_TASKS
    with UnitOfWork(engine) as uow:
        run = uow.session.query(AgentRun).filter_by(session_id=session_id).one()
        assert run.status == "cancelled"
        assert run.error_code == "agent.cancelled"


def test_turn_stream_immediate_disconnect_after_run_started_finalizes_run(app_env):
    """M3: ASGI disconnect right after the run.started chunk finalizes before runtime starts."""
    import asyncio
    from types import SimpleNamespace

    from starlette.requests import Request as StarletteRequest

    from core.agent_models import AgentRun
    from core.application.agent import service as service_module
    from core.application.authorization import UserRole, capabilities_for_role
    from core.application.context import RequestContext
    from core.audit import AuditActor
    from integrations.agent.pydantic_runtime import CODEC
    from web.routes.agent import create_turn

    engine, _ = app_env
    admin = _user(engine, "admin")
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    runtime_entered: list[bool] = []

    async def scenario():
        async with app.router.lifespan_context(app):
            with app.state.runtime.unit_of_work() as uow:
                user = uow.session.query(AppUser).filter_by(email="admin@example.com").one()
                ctx = RequestContext(
                    actor=AuditActor(user_id=user.id, email=user.email, role=user.role),
                    capabilities=capabilities_for_role(UserRole.ADMIN),
                    tenant_id=1,
                )

            first_chunk_sent = asyncio.Event()

            class _SlowRuntime:
                codec = CODEC

                async def run(self, *, outcome, **kwargs):
                    runtime_entered.append(True)
                    await asyncio.sleep(60)
                    yield {"type": "assistant.delta", "text": "never"}

            app.state.runtime.agent.runtime_factory = lambda settings: _SlowRuntime()
            service = app.state.runtime.agent.service(ctx, web_session_id=admin.id)
            session = await service.create_session()
            payload = json.dumps(
                {"message": "immediate close", "expected_version": 1, "idempotency_key": "m" * 24}
            ).encode()

            async def req_receive():
                return {"type": "http.request", "body": payload, "more_body": False}

            req_scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "method": "POST",
                "path": f"/agent/sessions/{session['id']}/turns",
                "headers": [(b"content-type", b"application/json")],
                "query_string": b"",
                "app": app,
            }
            request = StarletteRequest(req_scope, req_receive)
            request.state.web_session = SimpleNamespace(id=admin.id)
            response = await create_turn(session["id"], request, ctx)

            sent_chunks: list[bytes] = []

            async def send(message):
                if message["type"] == "http.response.body" and message.get("body"):
                    sent_chunks.append(message["body"])
                    first_chunk_sent.set()

            async def disconnect_immediately():
                await first_chunk_sent.wait()
                return {"type": "http.disconnect"}

            await response(req_scope, disconnect_immediately, send)
            await service_module.drain_background_tasks(timeout=2.0)
            return session["id"], sent_chunks

    session_id, sent_chunks = asyncio.run(scenario())
    assert sent_chunks and b"run.started" in sent_chunks[0]
    assert not service_module._BACKGROUND_TASKS
    with UnitOfWork(engine) as uow:
        run = uow.session.query(AgentRun).filter_by(session_id=session_id).one()
        assert run.status == "cancelled"
        assert run.error_code == "agent.cancelled"


def test_app_lifespan_shutdown_drains_agent_background_tasks(app_env):
    """M3: FastAPI lifespan shutdown drains detached agent finalization tasks."""
    import asyncio

    from core.application.agent import service as service_module

    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    completed: list[bool] = []

    async def scenario():
        async with app.router.lifespan_context(app):
            gate = asyncio.Event()

            async def pending_finalizer():
                await gate.wait()
                completed.append(True)

            service_module._track_background_task(pending_finalizer())
            assert len(service_module._BACKGROUND_TASKS) == 1
            asyncio.get_running_loop().call_later(0.05, gate.set)
        assert completed == [True]
        assert not service_module._BACKGROUND_TASKS

    asyncio.run(scenario())
