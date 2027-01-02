"""Provider-free CA-15 navigation, save, delivery and error-page regressions."""

import re
from datetime import timedelta
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from core import business_time
from core.application.artifact_storage import InMemoryArtifactStore
from core.database import init_db
from tests.test_extraction_jobs import _execute_with_payload, _saveable_payload, _seed_user_and_job
from tests.test_web_coi import _patch_holders, _seed_policy, _write_holders
from tests.test_web_process_policies import (
    _csrf_and_idempotency,
    _session,
    _settings,
    _state_token_from_html,
)
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    path = str(tmp_path / "ux.db")
    monkeypatch.setenv("SQLITE_DB_PATH", path)
    engine = init_db(path)
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        yield client, session, engine, store


def _href(response, pattern):
    assert response.status_code == 200
    match = re.search(pattern, response.text)
    assert match
    return unescape(match[1])


@pytest.mark.parametrize("search", ["query=Analytical", "q=Analytical&policy_type=commercial_auto"])
def test_filtered_ledger_history_round_trip(workspace, search):
    client, _, engine, _ = workspace
    _seed_policy(engine)
    ledger = f"/database/policies?{search}&status=active&sort=updated_desc&page=1&group=0"
    assert 'value="Analytical"' in client.get(ledger).text
    assert "COI-WEB-1" not in client.get(ledger + "&policy_type=general_liability").text
    detail = client.get(_href(client.get(ledger), r'class="ledger-number" href="([^"]+)"'))
    history = client.get(_href(detail, r'href="([^"]+)">View history'))
    entry_url = _href(history, r'hx-get="([^"]+)"\s+hx-target="#policy-history-detail"')
    assert parse_qs(urlsplit(entry_url).query)["back"] == [ledger]
    fragment = client.get(
        entry_url, headers={"HX-Request": "true", "HX-Target": "policy-history-detail"}
    )
    assert "back=" in fragment.text
    back = r'class="back-link" href="([^"]+)"'
    returned = client.get(_href(client.get(entry_url), back))
    assert _href(returned, back) == ledger


@pytest.mark.parametrize(
    "back",
    ["//evil.example", "https://evil.example/", "//[", "/database/policies?next=//evil.example"],
)
def test_unsafe_return_is_dropped(workspace, back):
    client, _, engine, _ = workspace
    path = f"/database/policies/{_seed_policy(engine)}"
    history = client.get(path + "/history", params={"back": back})
    assert _href(history, r'class="back-link" href="([^"]+)"') == path
    assert (
        _href(client.get(path, params={"back": back}), r'class="back-link" href="([^"]+)"')
        == "/database/policies"
    )


def test_manual_result_links_the_new_policy(workspace):
    client, session, _, _ = workspace
    for expired in (False, True):
        end = business_time.today() + timedelta(days=-1 if expired else 90)
        number = f"MANUAL-{int(expired)}"
        saved = client.post(
            "/policies/process/manual",
            data={
                "_csrf": session.csrf_token,
                "policy_number": number,
                "insured_name": "Fleet LLC",
                "carrier_name": "Test Mutual",
                "effective_date": str(end - timedelta(days=365)),
                "expiration_date": str(end),
                "policy_type": "commercial_auto",
                "classification_confidence": "high",
            },
        )
        path = _href(saved, r'href="(/database/policies/\d+)">Open saved policy')
        assert number in client.get(path).text
        assert (f"/coi/create?policy_id={path.split('/')[-1]}" in saved.text) is not expired


def test_saved_review_links_in_queue_and_job(workspace):
    client, session, engine, store = workspace
    job, _ = _seed_user_and_job(engine, store, idempotency_key="ux-save")
    _execute_with_payload(engine, store, job, _saveable_payload())
    path = f"/policies/process/jobs/{job}"
    review = client.get(path + "/review")
    _, key = _csrf_and_idempotency(review.text)
    saved = client.post(
        path + "/save",
        data={
            "_csrf": session.csrf_token,
            "idempotency_key": key,
            "expected_state_token": _state_token_from_html(review.text),
            "save_mode": "review",
        },
    )
    href = _href(saved, r'href="(/database/policies/\d+)">Open saved policy')
    assert "POL-SAVE-1" in client.get(href).text
    queue = (
        client.get("/policies/process")
        .text.split('class="process-recent-activity"', 1)[1]
        .split("</details>", 1)[0]
    )
    assert f'href="{href}">Open saved policy' in queue
    for url in (path, path + "/review"):
        assert f'href="{href}">Open saved policy' in client.get(url).text


@pytest.mark.parametrize(
    "mode,primary,secondary",
    [("single", "Download PDF", "Gmail Draft"), ("bulk", "Generate ZIP", "Gmail Drafts")],
)
def test_preview_has_one_delivery_bar(workspace, monkeypatch, tmp_path, mode, primary, secondary):
    client, session, engine, _ = workspace
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    _patch_holders(monkeypatch, holders)
    selection = {"policy_id": _seed_policy(engine), "mode": mode, "holder": "Acme Logistics"}
    page = client.get("/coi/create", params=selection)
    assert page.status_code == 200
    assert page.text.count('class="coi-generate-actions"') == 1
    preview = client.post(
        "/coi/create/preview",
        data={**selection, "_csrf": session.csrf_token, "coi_type": "Certificate Holder"},
    )
    assert preview.status_code == 200
    bar = preview.text.split('class="coi-generate-actions"', 1)[1].split("</div>", 1)[0]
    assert bar.index(f">{primary}</button>") < bar.index(f">{secondary}</button>")
    assert 'hx-target="#create-coi-gmail-results"' in bar
    assert bar.count('form="create-coi-generate-form"') == 2


@pytest.mark.parametrize(
    "path,status",
    [("/admin/settings", 403), ("/does-not-exist", 404), ("/database/policies/987654", 404)],
)
def test_browser_errors_and_json_clients(workspace, path, status):
    client, *_ = workspace
    navigation = {"Sec-Fetch-Mode": "navigate"}
    page = client.get(path, headers={**navigation, "Accept": "text/html,application/json;q=0.5"})
    assert page.status_code == status
    assert 'id="shell-nav"' in page.text and 'href="/dashboard">Back to Dashboard' in page.text
    partial = client.get(path, headers={"HX-Request": "true", "Accept": "text/html"})
    assert partial.text.lstrip().startswith("<section")
    assert (
        partial.status_code == status
        and 'role="alert"' in partial.text
        and "<html" not in partial.text
    )
    for accept in (
        "*/*",
        "application/pdf",
        "application/json",
        "application/json,text/html;q=0.2",
        "text/html;q=0",
    ):
        response = client.get(path, headers={**navigation, "Accept": accept})
        assert response.status_code == status
        assert set(response.json()) == {"message", "error_code", "correlation_id", "field_errors"}


def test_public_not_found_and_api(workspace):
    client, *_ = workspace
    client.cookies.clear()
    headers = {"Accept": "text/html"}
    page = client.get("/missing", headers=headers)
    assert page.status_code == 404 and 'href="/">Sign in' in page.text
    api = client.get("/api/missing", headers=headers)
    assert api.status_code == 404 and api.json()["error_code"] == "http.404"
