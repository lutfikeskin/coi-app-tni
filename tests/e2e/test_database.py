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
