"""PC-06–08 and PC-13 admin surfaces and operator denial."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect
from support.assertions import assert_no_csrf_json_error, attach_console_collector

pytestmark = pytest.mark.e2e


def test_admin_can_open_bitrix_telemetry_audit(admin_page, base_url):
    errors = attach_console_collector(admin_page)

    admin_page.goto(f"{base_url}/admin/bitrix-premiums")
    expect(admin_page.get_by_role("heading", name="Bitrix Premiums", exact=True)).to_be_visible()
    assert_no_csrf_json_error(admin_page)

    admin_page.get_by_role("link", name="Bitrix Contacts").first.click()
    expect(admin_page.get_by_role("heading", name="Bitrix Contacts", exact=True)).to_be_visible()
    expect(admin_page.get_by_role("button", name="Preview from Bitrix")).to_be_visible()
    assert_no_csrf_json_error(admin_page)

    admin_page.get_by_role("link", name="Bitrix Cancellations").first.click()
    expect(
        admin_page.get_by_role("heading", name="Bitrix Cancellations", exact=True)
    ).to_be_visible()
    assert_no_csrf_json_error(admin_page)

    admin_page.goto(f"{base_url}/admin/telemetry")
    expect(admin_page.get_by_role("heading", name="Telemetry", exact=True)).to_be_visible()
    assert_no_csrf_json_error(admin_page)

    admin_page.goto(f"{base_url}/admin/evaluation-corpus")
    expect(admin_page.get_by_role("heading", name="Evaluation Corpus", exact=True)).to_be_visible()
    assert_no_csrf_json_error(admin_page)

    admin_page.goto(f"{base_url}/admin/audit-log")
    expect(admin_page.get_by_role("heading", name="Audit Log", exact=True)).to_be_visible()
    assert_no_csrf_json_error(admin_page)
    assert not errors


def test_operator_cannot_open_admin_pages(operator_page, base_url):
    # Prefer the shared cookie jar over full navigations so a slow admin
    # dependency cannot leave the browser waiting on "load".
    for path in (
        "/admin/bitrix-premiums",
        "/admin/bitrix-contacts",
        "/admin/bitrix-cancellations",
        "/admin/telemetry",
        "/admin/evaluation-corpus",
        "/admin/audit-log",
    ):
        response = operator_page.request.get(f"{base_url}{path}")
        assert response.status == 403
        assert "missing_capability" in response.text()
