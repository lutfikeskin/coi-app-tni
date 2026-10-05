"""The notification bell refreshes only in a visible tab, and only when due."""

from __future__ import annotations

import re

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
    expect(bell.locator("button.topbar-bell-link")).to_be_visible()
    page.wait_for_timeout(1_000)
    assert len(requests) == 1
    assert page.evaluate("window.TNINotificationBell.refreshIfDue()") is False
    assert not errors


def test_bell_opens_the_notification_popover(admin_page, base_url):
    page = admin_page
    errors = attach_console_collector(page)
    page.goto(f"{base_url}/dashboard")
    bell = page.locator("#notification-bell button.topbar-bell-link")
    panel = page.locator("#notification-panel")
    expect(panel).to_be_hidden()

    bell.click()
    expect(panel).to_be_visible()
    expect(panel.get_by_text("Policy E2E-NTF canceled")).to_be_visible()
    # The seed's notification is from session start; a run that crosses
    # midnight Eastern sees it under Yesterday.
    expect(panel.locator(".notification-group-label").first).to_have_text(
        re.compile(r"^(Today|Yesterday)$")
    )
    bell_box = bell.bounding_box()
    panel_box = panel.bounding_box()
    assert panel_box["y"] >= bell_box["y"] + bell_box["height"]
    assert abs(panel_box["x"] - bell_box["x"]) < 40

    # Esc closes it; the filters load inside it without closing it.
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    bell.click()
    panel.get_by_role("link", name="Unread").click()
    expect(panel.get_by_role("link", name="Unread")).to_have_attribute("aria-current", "true")
    expect(panel.get_by_text("Policy E2E-NTF canceled")).to_be_visible()

    # A click outside closes it.
    page.mouse.click(700, 500)
    expect(panel).to_be_hidden()

    # Opening a notification goes to its policy.
    bell.click()
    panel.get_by_text("Policy E2E-NTF canceled").click()
    page.wait_for_url("**/database/policies/**")
    expect(page.locator("#notification-panel")).to_be_hidden()
    assert not errors


def test_notification_popover_is_full_screen_on_a_phone(admin_page, base_url):
    page = admin_page
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(f"{base_url}/dashboard")
    page.locator("#notification-bell button.topbar-bell-link").click()
    panel = page.locator("#notification-panel")
    expect(panel).to_be_visible()
    box = panel.bounding_box()
    assert box["width"] >= 370 and box["height"] >= 800
    # Full screen leaves nothing outside to tap: the close button closes it.
    panel.get_by_role("button", name="Close notifications").click()
    expect(panel).to_be_hidden()


def test_notification_popover_loads_without_the_popover_api(admin_page, base_url):
    """Browsers without the Popover API use app.js's fallback; the list still loads."""
    page = admin_page
    errors = attach_console_collector(page)
    page.goto(f"{base_url}/dashboard")
    page.evaluate("""() => {
      delete HTMLElement.prototype.showPopover;
      delete HTMLElement.prototype.togglePopover;
      delete HTMLElement.prototype.hidePopover;
    }""")
    panel = page.locator("#notification-panel")
    page.locator("#notification-bell button.topbar-bell-link").click()
    expect(panel).to_be_visible()
    expect(panel.get_by_text("Policy E2E-NTF canceled")).to_be_visible()
    expect(panel.get_by_text("Loading notifications")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    assert not errors
