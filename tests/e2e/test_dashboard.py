"""PC-02 dashboard browser coverage."""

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


def test_dashboard_loads_with_lookup(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/dashboard")
    expect(admin_page.get_by_role("heading", name="Portfolio health")).to_be_visible()
    expect(admin_page.locator("#dashboard-query")).to_be_visible()
    expect(admin_page.get_by_role("button", name="Search")).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_dashboard_lookup_finds_seeded_policy(admin_page, base_url):
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.fill("#dashboard-query", POLICY_NUMBER)
    admin_page.get_by_role("button", name="Search").click()
    expect(admin_page.get_by_role("link", name=POLICY_NUMBER, exact=True)).to_be_visible()
    expect(
        admin_page.get_by_role("link", name=f"Open Create COI for {POLICY_NUMBER}", exact=True)
    ).to_be_visible()
