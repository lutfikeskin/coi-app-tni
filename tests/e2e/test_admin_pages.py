"""PC-06–08 and PC-13 admin surfaces and operator denial."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect
from support.assertions import assert_no_csrf_json_error, attach_console_collector

pytestmark = pytest.mark.e2e


def test_admin_can_open_bitrix_telemetry_audit(admin_page, base_url):
    errors = attach_console_collector(admin_page)

    # One Bitrix area: the sidebar entry stays current on every tab, and the
    # sync status sits above every tab.
    admin_page.goto(f"{base_url}/admin/bitrix")
    expect(admin_page).to_have_url(f"{base_url}/admin/bitrix-premiums")
    expect(admin_page.get_by_role("heading", name="Bitrix", exact=True)).to_be_visible()
    tabs = admin_page.get_by_role("navigation", name="Bitrix areas")
    sidebar_bitrix = admin_page.locator("nav.primary-nav").get_by_role(
        "link", name="Bitrix", exact=True
    )
    for tab, button in (
        ("Sync & premiums", "Fetch from Bitrix"),
        ("Contacts", "Preview from Bitrix"),
        ("Cancellations", "Preview from Bitrix"),
    ):
        tabs.get_by_role("link", name=tab, exact=True).click()
        expect(tabs.get_by_role("link", name=tab, exact=True)).to_have_attribute(
            "aria-current", "page"
        )
        expect(admin_page.get_by_role("button", name="Sync now")).to_be_visible()
        expect(admin_page.get_by_role("button", name=button)).to_be_visible()
        expect(sidebar_bitrix).to_have_attribute("aria-current", "page")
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


def test_audit_export_downloads_the_csv(admin_page, base_url):
    """The export is a download, not a boosted navigation that rejects the CSV."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/admin/audit-log")
    with admin_page.expect_download() as download:
        admin_page.get_by_role("link", name="Export sanitized CSV").click()
    assert download.value.suggested_filename.startswith("audit-log-")
    assert download.value.suggested_filename.endswith(".csv")
    with open(download.value.path(), encoding="utf-8") as handle:
        assert handle.readline().startswith("event_uuid,timestamp,actor_email")
    expect(admin_page).to_have_url(f"{base_url}/admin/audit-log")
    expect(admin_page.get_by_text("The request could not be completed")).to_have_count(0)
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
