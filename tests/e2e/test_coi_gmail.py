"""Real browser draft navigation with a local Gmail transport double."""

import json
import os
import re
import socket
import threading
import time
from dataclasses import replace
from pathlib import Path
from urllib.request import urlopen

import pytest
import uvicorn
from playwright.sync_api import expect

import core.application.coi_composition as composition_module
import core.coi_draft_operations as operations_module
from core.gmail_service import GmailDraftError
from tests.test_web_coi_gmail import (
    _add_customer,
    _connect_gmail,
    _patch_gmail_transport,
    _settings,
    _setup,
)
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter

pytestmark = pytest.mark.e2e


def _capture(page, name):
    directory = os.environ.get("GMAIL_QA_SCREENSHOT_DIR")
    if directory:
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        page.locator("#main-content").evaluate("element => { element.scrollTop = 0; }")
        page.screenshot(path=str(path / f"{name}.png"), full_page=True)
        if "bulk" in name:
            page.locator("#create-coi-gmail-results").screenshot(
                path=str(path / f"{name}-panel.png")
            )


def _edit(page, selector, value):
    with page.expect_response(lambda response: response.url.endswith("/coi/create/preview")):
        page.locator(selector).fill(value)
        page.locator(selector).press("Tab")
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()


@pytest.fixture
def gmail_browser_app(monkeypatch, tmp_path, browser):
    generator = composition_module.COIGenerator
    engine, user_id, session, policy_id = _setup(monkeypatch, tmp_path, "gmail-browser.db")
    monkeypatch.setattr(composition_module, "COIGenerator", generator)
    monkeypatch.setenv("WEB_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    holders_path = tmp_path / "holders.json"
    holders = json.loads(holders_path.read_text())
    holders.append({**holders[0], "name": "Second Holder", "email": "second@example.com"})
    holders_path.write_text(json.dumps(holders))
    _add_customer(engine, policy_id, "customer@example.com")
    _connect_gmail(engine, user_id)
    _patch_gmail_transport(monkeypatch)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return {"id": f"draft-{len(calls)}", "message": {"id": f"message-{len(calls)}"}}

    monkeypatch.setattr(operations_module, "create_gmail_draft", create)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    settings = replace(_settings(), public_origin=origin, allowed_hosts=("127.0.0.1",))
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings, rate_limiter=MemoryRateLimiter()),
            host="127.0.0.1",
            port=port,
            log_level="error",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    context = browser.new_context(viewport={"width": 1440, "height": 1100})
    context.add_cookies([{"name": "coi_session", "value": session.raw_token, "url": origin}])
    # Never contact a real Gmail account. The app's real navigation and CSP run;
    # only the destination document and Google API calls are replaced.
    context.route(
        "https://mail.google.com/**",
        lambda route: route.fulfill(
            content_type="text/html",
            body="<title>Gmail test destination</title><h1>Gmail draft opened</h1>",
        ),
    )
    errors = []
    context.on("weberror", lambda error: errors.append(str(error.error)))

    def collect_console(message):
        if message.type != "error":
            return
        errors.append(message.text)

    context.on("console", collect_console)
    try:
        deadline = time.monotonic() + 20
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        with urlopen(f"{origin}/health/live") as response:
            assert response.status == 200
        page = context.new_page()
        yield page, origin, policy_id, calls, errors
    finally:
        context.close()
        server.should_exit = True
        thread.join(timeout=10)
        engine.dispose()


def test_gmail_draft_opens_new_tab_and_keeps_edited_certificate(gmail_browser_app):
    page, origin, policy_id, calls, errors = gmail_browser_app
    page.goto(f"{origin}/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
    expect(page).to_have_title("Create COI · TNI COI Platform")
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()
    _edit(page, "#holder-email-overlay", "edited-holder@example.com")
    _edit(page, "#insured-name", "Edited Certificate Company")
    with page.context.expect_page() as opened:
        page.get_by_role("button", name="Gmail Draft", exact=True).click()
    gmail = opened.value
    expect(gmail).to_have_url(
        "https://mail.google.com/mail/?authuser=operator@example.com#inbox?compose=message-1"
    )
    expect(gmail.get_by_role("heading", name="Gmail draft opened")).to_be_visible()
    expect(page.locator("#insured-name")).to_have_value("Edited Certificate Company")
    assert page.url.startswith(f"{origin}/coi/create?")
    assert calls[0]["to"] == "edited-holder@example.com"
    assert calls[0]["cc"] == "customer@example.com"
    assert calls[0]["attachment_bytes"].startswith(b"%PDF-")
    assert "Edited Certificate Company" in calls[0]["subject"]
    # A completed draft is already available. Reopening it must not submit
    # the original preview for generation after recording the holder.
    generations = []
    page.on(
        "request",
        lambda r: generations.append(r) if r.url.endswith("/coi/create/generate") else None,
    )
    with page.context.expect_page() as reopened:
        page.get_by_role("button", name="Gmail Draft", exact=True).click()
    expect(reopened.value).to_have_url(gmail.url)
    assert len(calls) == 1 and not generations
    _capture(page, "gmail-single-source")

    # Editing the certificate starts a new request with a fresh preview.
    _edit(page, "#insured-name", "Updated Certificate Company")
    with page.context.expect_page() as updated:
        page.get_by_role("button", name="Gmail Draft", exact=True).click()
    expect(updated.value).to_have_url(
        "https://mail.google.com/mail/?authuser=operator@example.com#inbox?compose=message-2"
    )
    assert len(calls) == 2 and len(generations) == 1
    assert "Updated Certificate Company" in calls[1]["subject"]
    assert errors == []


def test_bulk_draft_review_and_links(gmail_browser_app):
    page, origin, policy_id, calls, errors = gmail_browser_app
    page.goto(
        f"{origin}/coi/create?policy_id={policy_id}&holder=Acme%20Logistics&holder=Second%20Holder&mode=bulk"
    )
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()
    source_url = page.url
    page.get_by_role("button", name="Gmail Drafts", exact=True).click()
    review = page
    expect(review.get_by_role("button", name="Create Gmail drafts", exact=True)).to_be_visible()
    assert review.url == source_url
    assert len(page.context.pages) == 1
    assert calls == []
    review.get_by_role("button", name="Create Gmail drafts", exact=True).click()
    links = review.get_by_role("link", name="Open Gmail draft for")
    expect(links).to_have_count(2)
    # Recipient cells render To and a CC line below it.
    expect(
        review.get_by_role("cell", name="coi@acme.example CC: customer@example.com", exact=True)
    ).to_be_visible()
    expect(
        review.get_by_role("cell", name="second@example.com CC: customer@example.com", exact=True)
    ).to_be_visible()
    with page.context.expect_page() as draft:
        links.first.click()
    expect(draft.value.get_by_role("heading", name="Gmail draft opened")).to_be_visible()
    assert len(calls) == 2
    assert review.url == source_url
    expect(review.locator("#create-coi-generate-form")).to_be_visible()
    _capture(review, "gmail-bulk-links")
    review.set_viewport_size({"width": 390, "height": 844})
    expect(review.locator(".rail")).not_to_be_in_viewport()
    expect(links.first).to_be_visible()
    assert review.locator(".coi-job-page").evaluate(
        "element => element.scrollWidth <= element.clientWidth"
    )
    _capture(review, "gmail-bulk-mobile")
    assert errors == []


def test_gmail_failure_preserves_original_form(gmail_browser_app, monkeypatch):
    page, origin, policy_id, _calls, errors = gmail_browser_app

    def fail(**kwargs):
        raise GmailDraftError("Gmail is temporarily unavailable.")

    monkeypatch.setattr(operations_module, "create_gmail_draft", fail)
    page.goto(f"{origin}/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()
    _edit(page, "#insured-name", "Keep this edited name")
    with page.context.expect_page() as opened:
        page.get_by_role("button", name="Gmail Draft", exact=True).click()
    expect(page.get_by_text("Gmail is temporarily unavailable.", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Retry Gmail draft")).to_be_visible()
    assert opened.value.is_closed()
    expect(page.locator("#insured-name")).to_have_value("Keep this edited name")
    assert errors == []


def test_gmail_validation_error_stays_beside_working_form(gmail_browser_app):
    page, origin, policy_id, calls, _errors = gmail_browser_app
    page.goto(f"{origin}/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()
    page.locator("#holder-email-overlay").fill("invalid-address")
    with page.context.expect_page() as opened:
        page.get_by_role("button", name="Gmail Draft", exact=True).click()
    expect(page.locator("#create-coi-gmail-results")).to_contain_text(
        "Correct the recipient email addresses"
    )
    expect(page.locator("#holder-email-overlay")).to_have_value("invalid-address")
    expect(page.locator("#create-coi-workspace")).to_have_count(1)
    assert opened.value.is_closed()
    assert calls == []


def test_stale_gmail_preview_swaps_conflict_into_form(gmail_browser_app):
    page, origin, policy_id, calls, _errors = gmail_browser_app
    page.goto(f"{origin}/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()
    _edit(page, "#insured-name", "Keep this edited name")
    page.locator('[name="preview_fingerprint"]').evaluate("input => input.value = 'stale'")
    with page.expect_response(re.compile(r"/coi/create/generate$")) as generated:
        page.get_by_role("button", name="Gmail Draft", exact=True).click()
    assert generated.value.status == 409
    assert generated.value.headers["content-type"].startswith("text/html")
    expect(page.locator('#create-coi-gmail-results [role="alert"]')).to_contain_text("Reload")
    expect(page.locator("#insured-name")).to_have_value("Keep this edited name")
    assert calls == []


def test_job_page_draft_opens_new_tab_and_updates_panel(gmail_browser_app):
    page, origin, policy_id, calls, errors = gmail_browser_app
    page.goto(f"{origin}/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()
    csrf = page.locator('#create-coi-generate-form input[name="_csrf"]').get_attribute("value")
    idem = page.locator('#create-coi-generate-form input[name="idempotency_key"]').get_attribute(
        "value"
    )
    generated = page.request.post(
        f"{origin}/coi/create/generate",
        form={
            "_csrf": csrf,
            "policy_id": str(policy_id),
            "holder": "Acme Logistics",
            "mode": "single",
            "coi_type": "Certificate Holder",
            "idempotency_key": idem,
        },
        max_redirects=0,
    )
    assert generated.status == 303
    match = re.search(r"[?&]job=([^&]+)", generated.headers["location"])
    assert match is not None
    page.goto(f"{origin}/coi/create/jobs/{match.group(1)}")
    job_url = page.url
    with page.context.expect_page() as opened:
        page.get_by_role("button", name="Create Gmail draft", exact=True).click()
    gmail = opened.value
    expect(gmail).to_have_url(
        "https://mail.google.com/mail/?authuser=operator@example.com#inbox?compose=message-1"
    )
    expect(gmail.get_by_role("heading", name="Gmail draft opened")).to_be_visible()
    link = page.locator("#create-coi-gmail-results").get_by_role(
        "link", name="Open in Gmail", exact=True
    )
    expect(link).to_be_visible()
    assert link.get_attribute("href") == gmail.url
    assert page.url == job_url
    assert len(page.context.pages) == 2
    assert len(calls) == 1
    assert calls[0]["to"] == "coi@acme.example"
    assert calls[0]["cc"] == "customer@example.com"
    _capture(page, "gmail-job-page")
    assert errors == []


def test_popup_blocker_leaves_open_gmail_link_on_create_page(gmail_browser_app):
    page, origin, policy_id, calls, errors = gmail_browser_app
    page.add_init_script("window.open = () => null;")
    page.goto(f"{origin}/coi/create?policy_id={policy_id}&holder=Acme%20Logistics")
    expect(page.locator("#create-coi-preview-panel iframe")).to_be_visible()
    page.get_by_role("button", name="Gmail Draft", exact=True).click()
    link = page.locator("#create-coi-gmail-results").get_by_role(
        "link", name="Open in Gmail", exact=True
    )
    expect(link).to_be_visible()
    assert link.get_attribute("href").startswith("https://mail.google.com/mail/?authuser=")
    assert len(page.context.pages) == 1
    assert len(calls) == 1
    assert errors == []
