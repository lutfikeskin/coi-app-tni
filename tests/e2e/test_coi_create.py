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
        ".coi-insured-section, .coi-holder-fields-section, "
        ".coi-options-section, .coi-coverages-section, .coi-operations-section"
    )
    boxes = sections.evaluate_all(
        "nodes => nodes.map(node => ({name: node.className, top: node.getBoundingClientRect().top}))"
    )
    by_name = {item["name"]: item["top"] for item in boxes}
    insured = next(top for name, top in by_name.items() if "coi-insured-section" in name)
    holder = next(top for name, top in by_name.items() if "coi-holder-fields-section" in name)
    options = next(top for name, top in by_name.items() if "coi-options-section" in name)
    coverages = next(top for name, top in by_name.items() if "coi-coverages-section" in name)
    operations = next(top for name, top in by_name.items() if "coi-operations-section" in name)
    assert options < insured < holder < operations < coverages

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
    holder_input.click()
    holder_input.press("ArrowDown")
    focused = admin_page.locator("#coi-holder-options .coi-combobox-option:focus")
    expect(focused).to_be_visible(timeout=10000)
    focused.press("Enter")
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible(timeout=10000)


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


def test_selected_policy_card_reflows_without_clipping(admin_page, base_url):
    admin_page.set_viewport_size({"width": 768, "height": 759})
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)

    card = admin_page.locator(".coi-selected-policy")
    expect(card).to_be_visible()
    metrics = card.evaluate(
        """card => {
          const cardBox = card.getBoundingClientRect();
          const headingBox = card.querySelector('.coi-card-heading h3').getBoundingClientRect();
          const summaryBox = card.querySelector('.coi-selected-policy-summary').getBoundingClientRect();
          return {
            cardLeft: cardBox.left,
            cardRight: cardBox.right,
            headingLeft: headingBox.left,
            headingRight: headingBox.right,
            summaryLeft: summaryBox.left,
            summaryRight: summaryBox.right,
            documentOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          };
        }"""
    )
    assert metrics["headingLeft"] >= metrics["cardLeft"] + 12
    assert metrics["summaryLeft"] >= metrics["cardLeft"] + 12
    assert metrics["headingRight"] <= metrics["cardRight"] + 1
    assert metrics["summaryRight"] <= metrics["cardRight"] + 1
    assert metrics["documentOverflow"] <= 1

    admin_page.evaluate("document.documentElement.style.zoom = '2'")
    zoomed = card.evaluate(
        """card => {
          const cardBox = card.getBoundingClientRect();
          const summaryBox = card.querySelector('.coi-selected-policy-summary').getBoundingClientRect();
          return {
            cardLeft: cardBox.left,
            cardRight: cardBox.right,
            summaryLeft: summaryBox.left,
            summaryRight: summaryBox.right,
          };
        }"""
    )
    assert zoomed["summaryLeft"] >= zoomed["cardLeft"] + 12
    assert zoomed["summaryRight"] <= zoomed["cardRight"] + 1
