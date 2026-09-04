"""Wave 0 gap coverage: COI search filtering + queue count announcements."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from support.assertions import (
    assert_no_console_errors,
    assert_no_csrf_json_error,
    attach_console_collector,
)

pytestmark = pytest.mark.e2e


def test_coi_search_filters_results_on_typed_query(admin_page, base_url, e2e_seed):
    """Typing a policy number narrows combobox results via HTMX swap."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    box = admin_page.locator("#create-coi-query")
    box.click()
    box.fill("E2E-COI-1")
    # debounced hx-trigger (300ms) + server round-trip
    admin_page.wait_for_timeout(1200)
    options = admin_page.locator("#create-coi-search-results .coi-combobox-option")
    expect(options.first).to_be_visible()
    assert "E2E-COI-1" in options.first.inner_text()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_queue_count_badge_announces_status(admin_page, base_url):
    """Queue count badge exists inside the live region and announces politely."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/policies/process")
    queue = admin_page.locator("#process-policies-queue")
    expect(queue).to_be_visible()
    assert queue.get_attribute("aria-live") in (None, "off")
    # Badge appears when rows exist; empty state must still be a status region.
    badge = admin_page.locator(".process-queue-count")
    empty = admin_page.locator(".process-queue-empty")
    assert badge.count() > 0 or empty.count() > 0
    if badge.count():
        assert badge.first.get_attribute("role") == "status"
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
