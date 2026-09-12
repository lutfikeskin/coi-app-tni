"""Risk-focused browser regressions for HTMX 4 shell navigation."""

from __future__ import annotations

import re
import pytest

from playwright.sync_api import expect

from support.assertions import assert_no_console_errors, attach_console_collector

pytestmark = pytest.mark.e2e


def _visible_nav_link(page, label: str):
    links = page.locator(f'a[aria-label="{label}"]:visible')
    expect(links.first).to_be_visible()
    return links.first


def test_boosted_sidebar_navigation_preserves_shell_and_history(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    document_requests: list[str] = []
    admin_page.on(
        "request",
        lambda request: document_requests.append(request.url)
        if request.resource_type == "document"
        else None,
    )

    admin_page.goto(f"{base_url}/dashboard")
    initial_document_count = len(document_requests)
    admin_page.evaluate("window.__htmx4ShellSentinel = { alive: true }")
    shell = admin_page.locator(".shell")
    shell.evaluate("element => { window.__htmx4ShellElement = element }")

    _visible_nav_link(admin_page, "Process Policies").click()
    expect(admin_page).to_have_url(f"{base_url}/policies/process")
    expect(admin_page.get_by_role("heading", name="Process Policies", exact=True)).to_be_visible()
    expect(_visible_nav_link(admin_page, "Process Policies")).to_have_attribute(
        "aria-current", "page"
    )
    assert "Process Policies" in admin_page.title()
    expect(admin_page.locator("[data-upload-dropzone]")).to_be_visible()

    _visible_nav_link(admin_page, "Database").click()
    expect(admin_page).to_have_url(f"{base_url}/database/policies")
    expect(admin_page.get_by_role("heading", name="Database", exact=True)).to_be_visible()
    expect(_visible_nav_link(admin_page, "Database")).to_have_attribute("aria-current", "page")
    assert "Database" in admin_page.title()

    admin_page.go_back()
    expect(admin_page).to_have_url(f"{base_url}/policies/process")
    expect(admin_page.get_by_role("heading", name="Process Policies", exact=True)).to_be_visible()
    admin_page.go_forward()
    expect(admin_page).to_have_url(f"{base_url}/database/policies")
    expect(admin_page.get_by_role("heading", name="Database", exact=True)).to_be_visible()

    assert admin_page.evaluate("window.__htmx4ShellSentinel.alive") is True
    assert admin_page.evaluate(
        "document.querySelector('.shell') === window.__htmx4ShellElement"
    ) is True
    assert len(document_requests) == initial_document_count, document_requests
    assert_no_console_errors(errors)


@pytest.mark.parametrize("status,content_type", [
    (500, "application/json"), (500, "text/html"),
    (422, "application/json"), (409, "text/html"), (200, "application/json"),
])
def test_failed_boosted_navigation_keeps_working_screen_and_url(admin_page, base_url, status, content_type):
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("window.__htmx4FailureSentinel = 'still-here'")
    original_url = admin_page.url
    original_heading = admin_page.get_by_role("heading", name="Portfolio health", exact=True)
    expect(original_heading).to_be_visible()

    admin_page.route(
        re.compile(r".*/policies/process$"),
        lambda route: route.fulfill(
            status=status,
            content_type=content_type,
            body='{"error":"synthetic navigation failure"}',
        ),
    )
    _visible_nav_link(admin_page, "Process Policies").click()
    admin_page.wait_for_timeout(500)

    expect(original_heading).to_be_visible()
    expect(admin_page).to_have_url(original_url)
    assert admin_page.evaluate("window.__htmx4FailureSentinel") == "still-here"
    assert "synthetic navigation failure" not in admin_page.locator("#main-content").inner_text()
    expect(admin_page.locator('.global-errors')).not_to_be_empty()


def test_failed_history_request_restores_working_url(admin_page, base_url):
    admin_page.goto(f"{base_url}/dashboard")
    _visible_nav_link(admin_page, "Process Policies").click()
    expect(admin_page).to_have_url(f"{base_url}/policies/process")
    admin_page.route("**/dashboard", lambda route: route.fulfill(
        status=500, content_type="text/html", body="Synthetic history failure"
    ))
    admin_page.evaluate("history.back()")
    expect(admin_page.locator('.global-errors')).not_to_be_empty()
    expect(admin_page).to_have_url(f"{base_url}/policies/process")
    expect(admin_page.locator('[data-upload-dropzone]')).to_be_visible()


@pytest.mark.parametrize("navigation_api", [True, False])
def test_dirty_review_cancels_boosted_link_and_back_navigation(
    admin_page, base_url, e2e_seed, navigation_api
):
    if not navigation_api:
        admin_page.add_init_script("Object.defineProperty(window, 'navigation', {value: undefined})")
    review_url = f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review"
    admin_page.goto(f"{base_url}/policies/process")
    # Make a same-document entry so the popstate fallback also knows its index.
    admin_page.evaluate("url => htmx.ajax('GET', url, {target: '#main-content', select: '#main-content', swap: 'outerSync', push: url})", review_url)
    expect(admin_page).to_have_url(review_url)
    # Keep the edits unsaved while testing both leave paths. A successful
    # blur-triggered autosave would correctly allow the subsequent Back.
    admin_page.route("**/review/draft", lambda route: route.abort())
    field = admin_page.locator('input[name="insured_name"]')
    expect(field).to_be_visible()
    original = field.input_value()
    edited = f"{original} unsaved"
    field.fill(edited)

    dismissed: list[str] = []

    def dismiss(dialog):
        dismissed.append(dialog.message)
        dialog.dismiss()

    admin_page.on("dialog", dismiss)
    _visible_nav_link(admin_page, "Database").click()
    expect(admin_page).to_have_url(review_url)
    expect(field).to_have_value(edited)

    # Cancellation intentionally produces no load event for go_back to await.
    with admin_page.expect_event("dialog"):
        admin_page.evaluate("history.back()")
    expect(admin_page).to_have_url(review_url)
    expect(field).to_have_value(edited)
    assert len(dismissed) >= 2


def test_history_after_session_expiry_returns_to_sign_in(admin_page, base_url):
    admin_page.goto(f"{base_url}/dashboard")
    _visible_nav_link(admin_page, "Process Policies").click()
    expect(admin_page).to_have_url(f"{base_url}/policies/process")
    admin_page.context.clear_cookies()
    admin_page.evaluate("history.back()")
    expect(admin_page).to_have_url(re.compile(r"/\?.*next="))
    expect(admin_page.locator('#shell-nav')).to_have_count(0)
    expect(admin_page.locator('form[action="/auth/local-login"]')).to_be_visible()


def test_mobile_navigation_closes_drawer_and_focuses_page(admin_page, base_url, tmp_path):
    admin_page.set_viewport_size({"width": 375, "height": 812})
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("window.mobileShellAlive = true")
    admin_page.get_by_role('button', name='Open navigation').click()
    _visible_nav_link(admin_page, 'Process Policies').click()
    expect(admin_page).to_have_url(f"{base_url}/policies/process")
    expect(admin_page.locator('body')).not_to_have_class('nav-open')
    expect(admin_page.locator('#main-content')).to_be_focused()
    assert admin_page.evaluate("window.mobileShellAlive")
    admin_page.screenshot(path=str(tmp_path / 'htmx4-mobile.png'), full_page=True)
