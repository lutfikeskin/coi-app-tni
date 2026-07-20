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


@pytest.mark.parametrize("width,height", [(1440, 900), (375, 812)])
def test_streamlit_visual_shell_reflows_without_page_overflow(
    admin_page, base_url, width, height
):
    admin_page.set_viewport_size({"width": width, "height": height})
    admin_page.goto(f"{base_url}/dashboard")

    metrics = admin_page.evaluate(
        """() => {
          const root = getComputedStyle(document.documentElement);
          const rail = getComputedStyle(document.querySelector('.rail'));
          return {
            brand: root.getPropertyValue('--brand').trim(),
            canvas: root.getPropertyValue('--canvas').trim(),
            railBackground: rail.backgroundColor,
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          };
        }"""
    )

    assert metrics["brand"] == "#005aa9"
    assert metrics["canvas"] == "#f8f9fa"
    assert metrics["railBackground"] == "rgb(255, 255, 255)"
    assert metrics["overflow"] <= 1
