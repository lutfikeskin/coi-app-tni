"""PC-01 application shell and navigation browser coverage."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from support.assertions import assert_no_csrf_json_error, attach_console_collector

pytestmark = pytest.mark.e2e

OPERATOR_LABELS = ("Dashboard", "Process Policies", "Database", "Create COI")
ADMIN_LABELS = ("Bitrix Premiums", "Telemetry", "Audit Log")


def test_admin_shell_shows_operator_and_admin_nav(admin_page):
    errors = attach_console_collector(admin_page)
    nav = admin_page.locator("nav.primary-nav")
    for label in OPERATOR_LABELS + ADMIN_LABELS:
        expect(nav.get_by_role("link", name=label, exact=True)).to_be_visible()
    assert_no_csrf_json_error(admin_page)
    assert not errors


def test_operator_shell_hides_admin_nav(operator_page):
    nav = operator_page.locator("nav.primary-nav")
    for label in OPERATOR_LABELS:
        expect(nav.get_by_role("link", name=label, exact=True)).to_be_visible()
    for label in ADMIN_LABELS:
        expect(nav.get_by_role("link", name=label, exact=True)).to_have_count(0)


def test_operator_direct_admin_route_is_forbidden(operator_page, base_url):
    response = operator_page.request.get(f"{base_url}/admin/telemetry")
    assert response.status == 403
    body = response.text()
    assert "auth.missing_capability" in body or "missing_capability" in body
