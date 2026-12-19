"""PC-01 application shell and navigation browser coverage."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect
from support.assertions import assert_no_csrf_json_error, attach_console_collector

pytestmark = pytest.mark.e2e

OPERATOR_LABELS = ("Dashboard", "Process Policies", "Database", "Create COI")
ADMIN_LABELS = ("Bitrix", "Telemetry", "Evaluation Corpus", "Audit Log")


def _expand_create_documents(nav):
    group = nav.locator("details.nav-group")
    if group.get_attribute("open") is None:
        group.locator("summary").first.click()


def test_admin_shell_shows_operator_and_admin_nav(admin_page):
    errors = attach_console_collector(admin_page)
    nav = admin_page.locator("nav.primary-nav")
    _expand_create_documents(nav)
    for label in OPERATOR_LABELS + ADMIN_LABELS:
        expect(nav.get_by_role("link", name=label, exact=True)).to_be_visible()
    assert_no_csrf_json_error(admin_page)
    assert not errors


def _nav_item_type_and_shape(locator):
    return locator.evaluate(
        """element => {
          const style = getComputedStyle(element);
          return {
            fontWeight: style.fontWeight,
            fontSize: style.fontSize,
            fontFamily: style.fontFamily,
            borderRadius: style.borderRadius,
            minHeight: style.minHeight,
            padding: style.padding,
          };
        }"""
    )


def test_create_documents_dropdown_matches_peer_nav_item_styles(admin_page):
    nav = admin_page.locator("nav.primary-nav")
    dashboard = nav.get_by_role("link", name="Dashboard", exact=True)
    summary = nav.locator("details.nav-group > summary")
    assert _nav_item_type_and_shape(summary) == _nav_item_type_and_shape(dashboard)

    dashboard.hover()
    dashboard_hover_radius = dashboard.evaluate("element => getComputedStyle(element).borderRadius")
    summary.hover()
    summary_hover_radius = summary.evaluate("element => getComputedStyle(element).borderRadius")
    assert summary_hover_radius == dashboard_hover_radius


def test_operator_shell_hides_admin_nav(operator_page):
    nav = operator_page.locator("nav.primary-nav")
    _expand_create_documents(nav)
    for label in OPERATOR_LABELS:
        expect(nav.get_by_role("link", name=label, exact=True)).to_be_visible()
    for label in ADMIN_LABELS:
        expect(nav.get_by_role("link", name=label, exact=True)).to_have_count(0)


def test_desktop_navigation_collapses_to_persistent_icon_rail(admin_page, base_url):
    admin_page.set_viewport_size({"width": 1440, "height": 900})
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("localStorage.removeItem('tni.nav.collapsed')")
    admin_page.reload()

    collapse = admin_page.get_by_role("button", name="Collapse navigation")
    expect(collapse).to_have_attribute("aria-expanded", "true")
    expanded_width = admin_page.locator(".rail").evaluate(
        "element => getComputedStyle(element).width"
    )
    collapse.click()
    admin_page.wait_for_timeout(250)

    expect(admin_page.get_by_role("button", name="Open Sidebar")).to_have_attribute(
        "aria-expanded", "false"
    )
    expect(admin_page.locator(".rail")).to_be_visible()
    expect(admin_page.get_by_role("link", name="Dashboard", exact=True)).to_be_visible()
    assert (
        admin_page.locator(".nav-link-label").first.evaluate(
            "element => getComputedStyle(element).visibility"
        )
        == "hidden"
    )
    collapsed_width = admin_page.locator(".rail").evaluate(
        "element => getComputedStyle(element).width"
    )
    assert collapsed_width != expanded_width
    assert (
        admin_page.locator(".shell").evaluate(
            "element => getComputedStyle(element).transitionDuration"
        )
        == "0s"
    )

    admin_page.reload()
    expect(admin_page.locator(".rail-brand-toggle")).to_be_visible()
    expect(admin_page.get_by_role("button", name="Expand navigation")).to_have_count(0)
    expect(admin_page.locator(".nav-link-label").first).to_be_hidden()

    dashboard = admin_page.get_by_role("link", name="Dashboard", exact=True)
    assert dashboard.locator(".nav-icon").evaluate(
        "element => ({width: element.getBoundingClientRect().width, height: element.getBoundingClientRect().height})"
    ) == {"width": 20, "height": 20}
    assert dashboard.get_attribute("title") is None
    assert dashboard.evaluate("element => getComputedStyle(element, '::before').display") == "none"
    dashboard.hover()
    expect(dashboard.locator(".rail-popover")).to_be_visible()
    dashboard.focus()
    expect(dashboard.locator(".rail-popover")).to_be_visible()

    brand_toggle = admin_page.locator(".rail-brand-toggle")
    brand_toggle.hover()
    expect(brand_toggle.locator(".rail-popover")).to_have_text("Open Sidebar")
    expect(brand_toggle.locator(".rail-popover")).to_be_visible()
    brand_toggle.click()
    expect(admin_page.get_by_role("button", name="Collapse navigation")).to_have_attribute(
        "aria-expanded", "true"
    )
    expect(admin_page.locator(".nav-link-label").first).to_be_visible()


def test_mobile_navigation_keeps_off_canvas_drawer_behavior(admin_page, base_url):
    admin_page.set_viewport_size({"width": 375, "height": 812})
    admin_page.goto(f"{base_url}/dashboard")
    expect(admin_page.locator(".rail-collapse-toggle")).to_be_hidden()

    admin_page.get_by_role("button", name="Open navigation").click()
    expect(admin_page.locator("body")).to_have_class("nav-open")
    expect(admin_page.get_by_role("button", name="Close navigation")).to_be_visible()

    admin_page.get_by_role("button", name="Close navigation").click()
    expect(admin_page.locator("body")).not_to_have_class("nav-open")


def test_collapsed_navigation_stays_collapsed_across_route_navigation(admin_page, base_url):
    admin_page.set_viewport_size({"width": 1440, "height": 900})
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("localStorage.removeItem('tni.nav.collapsed')")
    admin_page.reload()
    admin_page.get_by_role("button", name="Collapse navigation").click()
    admin_page.wait_for_timeout(250)

    admin_page.get_by_role("link", name="Database", exact=True).click()
    admin_page.wait_for_url("**/database**")
    expect(admin_page.locator("body")).to_have_class("nav-collapsed")
    expect(admin_page.locator(".rail-brand-toggle")).to_be_visible()
    assert (
        admin_page.locator(".rail").evaluate("element => getComputedStyle(element).width") == "68px"
    )


def test_operator_direct_admin_route_is_forbidden(operator_page, base_url):
    response = operator_page.request.get(f"{base_url}/admin/telemetry")
    assert response.status == 403
    body = response.text()
    assert "auth.missing_capability" in body or "missing_capability" in body


@pytest.mark.parametrize("width,height", [(1440, 900), (375, 812)])
def test_streamlit_visual_shell_reflows_without_page_overflow(admin_page, base_url, width, height):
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
            pageOverflowY: document.documentElement.scrollHeight - document.documentElement.clientHeight,
          };
        }"""
    )

    assert metrics["brand"] == "#005aa9"
    assert metrics["canvas"] == "#f8f9fa"
    assert metrics["railBackground"] == "rgb(255, 255, 255)"
    assert metrics["overflow"] <= 1
    if width >= 821:
        assert metrics["pageOverflowY"] <= 1


def test_collapsed_rail_flyouts_and_geometry_stay_within_rail(admin_page, base_url):
    admin_page.set_viewport_size({"width": 1280, "height": 640})
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("localStorage.removeItem('tni.nav.collapsed')")
    admin_page.reload()

    # Ctrl+B toggles collapsed icon rail cleanly.
    admin_page.keyboard.press("Control+b")
    expect(admin_page.locator("body")).to_have_class("nav-collapsed")
    expect(admin_page.locator(".rail-brand-toggle")).to_be_focused()

    # Settings & Log out stay inside the 68px rail width and 640px viewport height.
    bounds = admin_page.evaluate(
        """() => {
          const rail = document.querySelector('#shell-nav').getBoundingClientRect();
          const actions = [...document.querySelectorAll('.identity-actions a, .identity-actions button')]
            .map(el => el.getBoundingClientRect());
          return {
            railRight: rail.right,
            viewportHeight: window.innerHeight,
            maxRight: Math.max(...actions.map(r => r.right)),
            maxBottom: Math.max(...actions.map(r => r.bottom)),
          };
        }"""
    )
    assert bounds["maxRight"] <= bounds["railRight"] + 1
    assert bounds["maxBottom"] <= bounds["viewportHeight"]

    # Clicking Create Documents while collapsed opens the floating flyout with reachable links.
    summary = admin_page.locator(".nav-group > summary")
    summary.click()
    coi_link = admin_page.locator('.nav-group-children a[href="/coi/create"]')
    expect(coi_link).to_be_visible()

    # Escape closes the flyout and returns focus to the Create Documents trigger.
    admin_page.keyboard.press("Escape")
    expect(coi_link).to_be_hidden()
    expect(summary).to_be_focused()

    # Clicking a flyout destination navigates and closes the flyout.
    summary.click()
    expect(coi_link).to_be_visible()
    coi_link.click()
    admin_page.wait_for_url("**/coi/create")
    expect(coi_link).to_be_hidden()

    # Hovering Open Sidebar renders crisp white tooltip text (not muted gray).
    brand = admin_page.locator(".rail-brand-toggle")
    brand.hover()
    tip_color = brand.locator(".rail-popover").evaluate("el => getComputedStyle(el).color")
    assert tip_color == "rgb(255, 255, 255)"
