"""PC-05 / FC-04 Create COI browser coverage (includes CSRF origin regression)."""

from __future__ import annotations

import re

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


def _select_policy(admin_page) -> None:
    """Pick the seeded policy through the searchable policy combobox."""
    admin_page.fill("#create-coi-query", POLICY_NUMBER)
    results = admin_page.locator("#create-coi-search-results")
    expect(results).to_contain_text(POLICY_NUMBER, timeout=10000)
    results.locator(".coi-combobox-option", has_text=POLICY_NUMBER).first.click()
    expect(admin_page.locator(".coi-selected-policy-summary")).to_contain_text(POLICY_NUMBER)


def _select_first_holder(admin_page) -> None:
    """Pick the first holder through the searchable holder combobox."""
    holder_input = admin_page.locator("#coi-holder-query")
    expect(holder_input).to_be_visible(timeout=10000)
    holder_input.click()
    options = admin_page.locator("#coi-holder-options .coi-combobox-option")
    expect(options.first).to_be_visible()
    options.first.click()


def test_create_coi_page_loads(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    expect(admin_page.get_by_role("heading", name="Create COI")).to_be_visible()
    expect(admin_page.locator("#create-coi-query")).to_be_visible()
    expect(admin_page.locator("#create-coi-preview-panel")).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_policy_combobox_opens_with_recent_policies(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    admin_page.locator("#create-coi-query").click()
    combobox = admin_page.locator("#create-coi-query").locator(
        "xpath=ancestor::*[@data-combobox]"
    )
    expect(combobox).to_have_class(re.compile(r"is-open"))
    expect(
        admin_page.locator("#create-coi-search-results .coi-combobox-option").first
    ).to_be_visible()


def test_select_policy_post_succeeds_without_csrf_origin_error(admin_page, base_url):
    """Regression: browser Origin must be accepted for Select policy POST."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    expect(admin_page.get_by_role("heading", name="Selected policy")).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)
    assert "csrf.invalid_origin" not in admin_page.content()


def test_select_holder_updates_selection(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    _select_first_holder(admin_page)
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible()
    assert_no_csrf_json_error(admin_page)


def test_preview_generates_after_policy_and_holder_selected(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    _select_first_holder(admin_page)
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible()

    preview = admin_page.locator("#create-coi-preview-panel")
    expect(preview).to_be_visible()
    # The compose form auto-fires a preview on load once policy + holder exist.
    expect(preview.locator(".coi-ready-banner")).to_be_visible(timeout=20000)
    assert_no_csrf_json_error(admin_page)
    assert "csrf.invalid_origin" not in preview.inner_text()
