"""PC-04 database browser coverage."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from support.assertions import (
    assert_no_console_errors,
    assert_no_csrf_json_error,
    assert_no_forbidden_markers,
    attach_console_collector,
)
from support.seed import POLICY_NUMBER

pytestmark = pytest.mark.e2e


def test_policies_list_shows_seeded_policy(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/policies")
    expect(admin_page.get_by_role("link", name=POLICY_NUMBER, exact=True)).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_policy_detail_opens_seeded_policy(admin_page, base_url, e2e_seed):
    admin_page.goto(f"{base_url}/database/policies/{e2e_seed.policy_id}")
    expect(admin_page.get_by_role("heading", name=POLICY_NUMBER)).to_be_visible()
    expect(admin_page.get_by_text("Ada Lovelace").first).to_be_visible()
    assert_no_csrf_json_error(admin_page)


def test_policy_history_timeline_swaps_selected_diff(admin_page, base_url, e2e_seed):
    admin_page.goto(f"{base_url}/database/policies/{e2e_seed.policy_id}/history")
    expect(admin_page.locator(".history-timeline")).to_be_visible()
    expect(admin_page.locator(".history-timeline-item.is-selected")).to_have_count(1)
    expect(admin_page.locator("#policy-history-detail")).to_contain_text("Premium")

    older_event = admin_page.locator(".history-timeline-item a").nth(1)
    older_href = older_event.get_attribute("href")
    assert older_href is not None
    older_event.click()

    expect(admin_page).to_have_url(f"{base_url}{older_href}")
    expect(admin_page.locator("#policy-history-detail")).to_contain_text("Carrier")
    expect(admin_page.locator("#policy-history-detail")).not_to_contain_text("Premium data synchronized successfully.")
    expect(admin_page.locator(".history-timeline-item.is-selected")).to_have_count(1)
    expect(admin_page.locator(".history-timeline-item.is-selected a")).to_have_attribute("aria-current", "true")
    expect(admin_page.locator(".history-timeline-item.is-selected")).to_contain_text("History version 1")
    expect(admin_page.locator("h1", has_text="Policy history")).to_be_visible()


def test_policy_history_timeline_stacks_on_mobile(admin_page, base_url, e2e_seed):
    admin_page.set_viewport_size({"width": 540, "height": 900})
    admin_page.goto(f"{base_url}/database/policies/{e2e_seed.policy_id}/history")
    expect(admin_page.locator(".history-workspace")).to_be_visible()
    assert admin_page.locator(".history-workspace").evaluate(
        "element => getComputedStyle(element).gridTemplateColumns.split(' ').length"
    ) == 1


def test_database_tabs_swap_content_without_reloading_shell(admin_page, base_url):
    admin_page.goto(f"{base_url}/database/policies")
    expect(admin_page.get_by_role("heading", name="Database")).to_be_visible()
    expect(admin_page.locator("#policy-results")).to_be_visible()

    admin_page.get_by_role("link", name="Customers", exact=True).click()

    expect(admin_page).to_have_url(f"{base_url}/database/customers")
    expect(admin_page.get_by_role("heading", name="Database")).to_be_visible()
    expect(admin_page.locator("#customer-results")).to_be_visible()
    expect(admin_page.locator("#policy-results")).to_have_count(0)
    expect(admin_page.locator('#database-tabs a[aria-current="page"]')).to_have_text("Customers")


def test_column_chooser_dismisses_on_escape_and_outside_click(admin_page, base_url):
    """Wave 3: the column chooser closes on Escape and outside clicks."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/policies")
    chooser = admin_page.locator("details.policy-columns")
    expect(chooser).to_be_visible()
    summary = chooser.locator("summary")
    summary.click()
    expect(chooser).to_have_attribute("open", "")
    admin_page.keyboard.press("Escape")
    assert chooser.evaluate("element => !element.hasAttribute('open')")
    expect(summary).to_be_focused()
    summary.click()
    expect(chooser).to_have_attribute("open", "")
    admin_page.locator("h1").click()
    assert chooser.evaluate("element => !element.hasAttribute('open')")
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
