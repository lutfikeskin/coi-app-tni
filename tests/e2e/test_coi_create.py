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
    # Selection surfaces as real text (chip), never as placeholder content.
    expect(admin_page.locator(".coi-selected-value")).to_contain_text(POLICY_NUMBER)
    expect(admin_page.locator("#create-coi-query")).to_have_attribute(
        "placeholder", re.compile(r"^Type a policy number")
    )
    expect(admin_page.locator(".coi-clear-policy")).to_be_visible()


def _select_first_holder(admin_page) -> None:
    """Pick the first holder through the searchable holder combobox."""
    holder_input = admin_page.locator("#coi-holder-query")
    expect(holder_input).to_be_visible(timeout=10000)
    holder_input.click()
    options = admin_page.locator("#coi-holder-options .coi-combobox-option")
    expect(options.first).to_be_visible()
    selected_name = options.first.locator("strong").inner_text().strip()
    options.first.click()
    expect(holder_input).to_have_attribute("placeholder", re.compile(r"^Type a holder name"))
    expect(holder_input).to_have_value("")
    expect(admin_page.locator("#coi-selected-holder")).to_contain_text(selected_name)


def test_create_coi_page_loads(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    expect(admin_page.get_by_role("heading", name="Create Certificate of Insurance")).to_be_visible()
    expect(admin_page.locator("#create-coi-query")).to_be_visible()
    expect(admin_page.locator("#create-coi-preview-panel")).to_be_visible()
    expect(admin_page.get_by_role("heading", name="Choose a policy")).to_be_visible()
    expect(admin_page.get_by_text("Step 1 of 3", exact=True)).to_be_visible()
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
    expect(admin_page.locator(".coi-clear-policy")).to_be_visible()
    expect(admin_page.get_by_role("heading", name="Certificate Holder Details")).to_be_visible()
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


def test_add_holder_uses_modal_popover(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)

    popover = admin_page.locator("#add-holder-popover")
    expect(popover).not_to_be_visible()
    admin_page.get_by_role("button", name="Add new holder", exact=True).click()
    expect(popover).to_be_visible()
    expect(popover.get_by_role("heading", name="Add new holder")).to_be_visible()
    expect(popover.locator("#new-holder-name")).to_be_focused()
    popover.get_by_role("button", name="Cancel", exact=True).click()
    expect(popover).not_to_be_visible()


def test_streamlit_like_editor_order_and_narrow_reflow(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    _select_first_holder(admin_page)

    sections = admin_page.locator(
        ".coi-holder-section, .coi-holder-fields-block, .coi-insured-section, "
        "#create-coi-operations-section, #create-coi-coverage-section"
    )
    boxes = sections.evaluate_all(
        "nodes => nodes.map(node => ({name: node.className, id: node.id, top: node.getBoundingClientRect().top}))"
    )
    by_hook = {
        item["id"] or next(
            hook
            for hook in (
                "coi-holder-section",
                "coi-holder-fields-block",
                "coi-insured-section",
            )
            if hook in item["name"]
        ): item["top"]
        for item in boxes
    }
    assert (
        by_hook["coi-holder-section"]
        < by_hook["coi-holder-fields-block"]
        < by_hook["coi-insured-section"]
        < by_hook["create-coi-operations-section"]
        < by_hook["create-coi-coverage-section"]
    )

    fieldset_borders = admin_page.locator(".insured-overlay, .holder-overlay").evaluate_all(
        "nodes => nodes.map(node => getComputedStyle(node).borderTopWidth)"
    )
    assert fieldset_borders == ["0px", "0px"]

    admin_page.set_viewport_size({"width": 375, "height": 812})
    expect(admin_page.locator(".create-coi-split-preview")).to_be_visible()
    overflow = admin_page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 1


def test_holder_search_is_keyboard_operable(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    holder_input = admin_page.locator("#coi-holder-query")
    with admin_page.expect_response(lambda response: "/coi/create/holder-search" in response.url):
        holder_input.click()
    options = admin_page.locator("#coi-holder-options .coi-combobox-option")
    expect(options.first).to_be_visible(timeout=10000)
    # APG pattern: DOM focus stays in the input; arrows move a virtual cursor.
    holder_input.press("ArrowDown")
    expect(holder_input).to_be_focused()
    expect(holder_input).to_have_attribute("aria-activedescendant", re.compile(r".+"))
    active_id = holder_input.get_attribute("aria-activedescendant")
    assert active_id
    expect(admin_page.locator(f"#{active_id}")).to_be_visible()
    holder_input.press("Enter")
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible(timeout=10000)


def test_policy_combobox_keeps_focus_and_announces_active(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    box = admin_page.locator("#create-coi-query")
    box.fill(POLICY_NUMBER)
    results = admin_page.locator("#create-coi-search-results")
    expect(results).to_contain_text(POLICY_NUMBER, timeout=10000)
    box.press("ArrowDown")
    expect(box).to_be_focused()
    expect(box).to_have_attribute("aria-expanded", "true")
    active_id = box.get_attribute("aria-activedescendant")
    assert active_id, "ArrowDown must expose an active option"
    active_number = admin_page.locator(f"#{active_id} strong").inner_text().strip()
    assert active_number
    box.press("Enter")
    expect(admin_page.locator(".coi-selected-value")).to_contain_text(active_number)
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_preview_generates_after_policy_and_holder_selected(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    _select_first_holder(admin_page)
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible()

    preview = admin_page.locator("#create-coi-preview-panel")
    expect(preview).to_be_visible()
    # The seeded policy has Auto Liability selected without a limit. Supply the
    # required value and let the same reactive preview path regenerate.
    admin_page.fill("#liability-limit", "1000000")
    native_viewer = preview.locator('iframe[title="Draft certificate preview"]')
    expect(native_viewer).to_be_visible(timeout=20000)
    expect(preview.locator(".coi-pdf-toolbar")).to_have_count(0)
    assert_no_csrf_json_error(admin_page)
    assert "csrf.invalid_origin" not in preview.inner_text()


def test_selected_policy_controls_reflow_without_clipping(admin_page, base_url):
    admin_page.set_viewport_size({"width": 768, "height": 759})
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)

    search_row = admin_page.locator(".coi-policy-search .coi-policy-search-row")
    query = admin_page.locator("#create-coi-query")
    clear = admin_page.locator(".coi-clear-policy")
    expect(search_row).to_be_visible()
    expect(query).to_be_visible()
    expect(clear).to_be_visible()

    def control_metrics():
        return search_row.evaluate(
            """row => {
              const rowBox = row.getBoundingClientRect();
              const queryBox = row.querySelector('#create-coi-query').getBoundingClientRect();
              const clearBox = row.querySelector('.coi-clear-policy').getBoundingClientRect();
              return {
                rowLeft: rowBox.left,
                rowRight: rowBox.right,
                queryLeft: queryBox.left,
                queryRight: queryBox.right,
                clearLeft: clearBox.left,
                clearRight: clearBox.right,
                documentOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
              };
            }"""
        )

    metrics = control_metrics()
    assert metrics["queryLeft"] >= metrics["rowLeft"] - 1
    assert metrics["queryRight"] <= metrics["rowRight"] + 1
    assert metrics["clearLeft"] >= metrics["rowLeft"] - 1
    assert metrics["clearRight"] <= metrics["rowRight"] + 1
    assert metrics["documentOverflow"] <= 1

    admin_page.evaluate("document.documentElement.style.zoom = '2'")
    zoomed = control_metrics()
    assert zoomed["queryLeft"] >= zoomed["rowLeft"] - 1
    assert zoomed["queryRight"] <= zoomed["rowRight"] + 1
    assert zoomed["clearLeft"] >= zoomed["rowLeft"] - 1
    assert zoomed["clearRight"] <= zoomed["rowRight"] + 1
    assert zoomed["documentOverflow"] <= 1
