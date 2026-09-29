"""The notification bell refreshes only in a visible tab, and only when due."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect
from support.assertions import attach_console_collector

pytestmark = pytest.mark.e2e


def _badge_requests(page) -> list[str]:
    requests: list[str] = []
    page.on(
        "request",
        lambda request: (
            requests.append(request.url) if "/notifications/badge" in request.url else None
        ),
    )
    return requests


def test_bell_refreshes_only_when_due_and_visible(admin_page, base_url):
    page = admin_page
    errors = attach_console_collector(page)
    requests = _badge_requests(page)
    page.goto(f"{base_url}/dashboard")
    bell = page.locator("#notification-bell")
    expect(bell).to_have_attribute("data-poll-seconds", "120")

    # The count comes with the page: nothing is fetched on load or before it is due.
    page.wait_for_timeout(6_000)
    assert requests == []
    assert page.evaluate("window.TNINotificationBell.refreshIfDue()") is False

    # A hidden tab never refreshes, even when a refresh is due.
    page.evaluate(
        "Object.defineProperty(document, 'hidden', {configurable: true, get: () => true})"
    )
    page.evaluate("window.TNINotificationBell.markStale()")
    assert page.evaluate("window.TNINotificationBell.refreshIfDue()") is False
    page.wait_for_timeout(500)
    assert requests == []

    # Back in view with a refresh due: it refreshes at once, and only once.
    page.evaluate(
        "Object.defineProperty(document, 'hidden', {configurable: true, get: () => false})"
    )
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(bell.locator("a.topbar-bell-link")).to_be_visible()
    page.wait_for_timeout(1_000)
    assert len(requests) == 1
    assert page.evaluate("window.TNINotificationBell.refreshIfDue()") is False
    assert not errors
