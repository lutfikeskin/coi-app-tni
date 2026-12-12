"""WCAG axe scans and APG keyboard/focus invariants on key web pages."""

from __future__ import annotations

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import expect
from support.seed import POLICY_NUMBER

pytestmark = [pytest.mark.e2e]


def _blocking_violations(results) -> list[dict]:
    violations = list((results.response or {}).get("violations") or [])
    blocking = []
    for item in violations:
        impact = (item.get("impact") or "").lower()
        if impact in {"critical", "serious"}:
            blocking.append(
                {
                    "id": item.get("id"),
                    "impact": impact,
                    "description": item.get("description"),
                    "nodes": len(item.get("nodes") or []),
                }
            )
    return blocking


def _scan(page, url: str) -> None:
    page.goto(url)
    axe = Axe()
    results = axe.run(page)
    blocking = _blocking_violations(results)
    assert not blocking, f"Serious/critical a11y issues on {url}: {blocking}"


def test_login_page_has_no_blocking_axe_violations(page, base_url):
    _scan(page, f"{base_url}/")
    heading = page.locator("#sign-in-heading")
    box = heading.bounding_box()
    assert box is not None and box["width"] <= 2 and box["height"] <= 2


@pytest.mark.parametrize(
    "path",
    [
        "/dashboard",
        "/database/policies",
        "/database/customers",
        f"/coi/create?query={POLICY_NUMBER}",
        "/policies/process",
        "/documents/verify",
        "/admin/settings",
        "/admin/telemetry",
    ],
)
def test_authenticated_pages_have_no_blocking_axe_violations(admin_page, base_url, path):
    _scan(admin_page, f"{base_url}{path}")


def test_combobox_apg_highlight_single_tab_stop_and_escape(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    combo = admin_page.locator("#create-coi-query")
    combo.click()
    combo.fill(POLICY_NUMBER)
    listbox = admin_page.locator("#create-coi-search-listbox")
    expect(listbox).to_be_visible()
    assert combo.get_attribute("aria-controls") == "create-coi-search-listbox"
    assert listbox.get_attribute("role") == "listbox"

    options = listbox.locator('[role="option"]')
    expect(options.first).to_be_visible()
    tab_indexes = options.evaluate_all("els => els.map(el => el.tabIndex)")
    assert all(index == -1 for index in tab_indexes)

    combo.press("ArrowDown")
    active_id = combo.get_attribute("aria-activedescendant")
    assert active_id
    highlighted = admin_page.locator(f"#{active_id}")
    expect(highlighted).to_have_attribute("data-highlighted", "true")
    bg = highlighted.evaluate("el => getComputedStyle(el).backgroundColor")
    assert bg != "rgba(0, 0, 0, 0)"

    combo.press("Escape")
    expect(combo).to_be_focused()
    expect(combo).to_have_attribute("aria-expanded", "false")


def test_add_holder_dialog_traps_focus_and_returns_on_escape(admin_page, base_url, e2e_seed):
    admin_page.goto(f"{base_url}/coi/create?policy_id={e2e_seed.policy_id}")
    trigger = admin_page.get_by_role("button", name="Add new holder", exact=True)
    trigger.click()

    dialog = admin_page.locator("#add-holder-popover")
    expect(dialog).to_be_visible()
    assert dialog.evaluate("el => el.matches(':modal')") is True

    seen_ids: set[str] = set()
    for _ in range(12):
        admin_page.keyboard.press("Tab")
        state = admin_page.evaluate(
            """() => {
                const dialog = document.getElementById('add-holder-popover');
                const active = document.activeElement;
                return {
                    inDialog: Boolean(dialog && dialog.contains(active)),
                    isBody: active === document.body,
                    tag: active?.tagName || '',
                    id: active?.id || '',
                    cls: active?.className || '',
                };
            }"""
        )
        # Native <dialog>.showModal() makes background elements inert; Tab cycles
        # between dialog controls and (once per wrap) browser chrome (BODY),
        # never landing on any background control.
        assert state["inDialog"] or state["isBody"], f"Focus escaped modal to {state}"
        if state["inDialog"] and state["id"]:
            seen_ids.add(state["id"])
    assert "new-holder-name" in seen_ids

    admin_page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()


def test_sidebar_collapse_recovers_focus_to_brand_toggle(admin_page, base_url):
    admin_page.set_viewport_size({"width": 1280, "height": 800})
    admin_page.goto(f"{base_url}/dashboard")
    collapse = admin_page.locator(".rail-collapse-toggle")
    brand = admin_page.locator(".rail-brand-toggle")

    collapse.click()
    expect(brand).to_be_visible()
    expect(brand).to_be_focused()

    brand.click()
    expect(collapse).to_be_visible()
    expect(collapse).to_be_focused()


def test_policy_section_edit_aria_disabled_and_confirm_dialog(admin_page, base_url, e2e_seed):
    admin_page.goto(f"{base_url}/database/policies/{e2e_seed.policy_id}")
    admin_page.locator("#policy-details [data-section-edit]").click()
    expect(admin_page.locator("#policy-details form[data-section-form]")).to_be_visible()

    locked_values = admin_page.locator(
        "[data-policy-section]:not(#policy-details) [data-section-edit]"
    ).evaluate_all("els => els.map(el => el.getAttribute('aria-disabled'))")
    assert locked_values and all(val == "true" for val in locked_values)

    insured_input = admin_page.locator('#policy-details input[name="insured_name"]')
    insured_input.fill("Edited In Test")
    admin_page.locator("#policy-details [data-section-cancel]").click()

    confirm_dialog = admin_page.locator("#app-confirm-dialog")
    expect(confirm_dialog).to_be_visible()
    expect(confirm_dialog).to_have_attribute("role", "alertdialog")
    confirm_dialog.get_by_role("button", name="Keep editing").click()
    expect(confirm_dialog).not_to_be_visible()
    expect(insured_input).to_have_value("Edited In Test")

    admin_page.locator("#policy-details [data-section-cancel]").click()
    expect(confirm_dialog).to_be_visible()
    confirm_dialog.get_by_role("button", name="Discard").click()
    expect(admin_page.locator("#policy-details form[data-section-form]")).to_have_count(0)


def test_review_dynamic_vehicle_row_is_labeled_and_survives_tab(admin_page, base_url, e2e_seed):
    admin_page.goto(f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review")
    add_btn = admin_page.locator("[data-add-vehicle]")
    initial_rows = admin_page.locator("[data-vehicle-row]").count()

    add_btn.click()
    rows = admin_page.locator("[data-vehicle-row]")
    expect(rows).to_have_count(initial_rows + 1)
    new_row = rows.last

    label_counts = new_row.locator("input").evaluate_all(
        "els => els.map(el => ({ id: el.id, labels: el.labels ? el.labels.length : 0 }))"
    )
    assert label_counts and all(item["id"] and item["labels"] == 1 for item in label_counts)

    admin_page.keyboard.press("Tab")
    admin_page.wait_for_timeout(400)
    expect(rows).to_have_count(initial_rows + 1)
    focused_in_row = new_row.evaluate("row => row.contains(document.activeElement)")
    assert focused_in_row is True

    new_row.locator("[data-remove-vehicle]").click()
    expect(rows).to_have_count(initial_rows)
    active_tag = admin_page.evaluate("() => document.activeElement?.tagName")
    assert active_tag != "BODY"
