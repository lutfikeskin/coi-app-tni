"""PC-04 database browser coverage."""

from __future__ import annotations

from datetime import timedelta

import pytest
from playwright.sync_api import expect
from sqlalchemy import create_engine
from support.assertions import (
    assert_no_console_errors,
    assert_no_csrf_json_error,
    assert_no_forbidden_markers,
    attach_console_collector,
)
from support.seed import POLICY_NUMBER

from core import business_time
from core.database import Policy, Vehicle
from core.platform.unit_of_work import UnitOfWork
from tests.baseline_fixtures import seed_policy_master_term_and_baseline

pytestmark = pytest.mark.e2e


def test_policies_list_shows_seeded_policy(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/policies")
    expect(admin_page.get_by_role("link", name=POLICY_NUMBER, exact=True)).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_policy_detail_opens_seeded_policy(admin_page, base_url, e2e_seed, e2e_env, tmp_path):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/policies/{e2e_seed.policy_id}")
    expect(admin_page.get_by_role("heading", name=POLICY_NUMBER)).to_be_visible()
    expect(admin_page.get_by_text("Ada Lovelace").first).to_be_visible()
    expect(admin_page.locator("#database-tabs a[aria-current='page']")).to_have_text("Policies")
    assert_no_csrf_json_error(admin_page)
    # Sections read by default: no editor fields until Edit is chosen.
    expect(admin_page.locator('[name="vehicles.0.vin"]')).to_have_count(0)
    vehicles = admin_page.locator("#policy-vehicles")
    coverages = admin_page.locator("#policy-coverages")
    for width in (1365, 1024, 540):
        admin_page.set_viewport_size({"width": width, "height": 900})
        close_nav = admin_page.get_by_role("button", name="Close", exact=True)
        if width == 540 and close_nav.is_visible():
            close_nav.click()
        vehicles.get_by_role("link", name="Edit vehicles").click()
        vin = vehicles.locator('[name="vehicles.0.vin"]')
        expect(vehicles.locator('[name="vehicles.0.year"]')).to_be_focused()
        vin.fill("WD4PF1CD7KP100001")
        expect(vehicles.locator("[data-section-changes]")).to_have_text("1 change")
        # One section at a time: the other Edit links are inert while this one is open.
        expect(coverages.locator("[data-section-edit]")).to_have_attribute("aria-disabled", "true")
        measurement = vin.evaluate("""element => {
            const style = getComputedStyle(element);
            const context = document.createElement('canvas').getContext('2d');
            context.font = style.font;
            return {text: context.measureText(element.value).width,
                    available: element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)};
        }""")
        assert measurement["text"] <= measurement["available"], (width, measurement)
        admin_page.screenshot(path=str(tmp_path / f"vehicle-editor-{width}.png"), caret="initial")
        vehicles.get_by_role("link", name="Cancel", exact=True).click()
        admin_page.locator("#app-confirm-dialog").get_by_role("button", name="Discard").click()
        expect(vehicles.locator("[data-section-edit]")).to_be_focused()
        expect(vin).to_have_count(0)

        coverages.get_by_role("link", name="Edit coverages").click()
        # The seeded policy carries its own coverage rows; count relative to them.
        expect(coverages.get_by_role("button", name="Add coverage", exact=True)).to_be_visible()
        existing = coverages.locator("[data-coverage-row]").count()
        coverages.get_by_role("button", name="Add coverage", exact=True).click()
        row = coverages.locator("[data-coverage-row]").last
        row.get_by_role("combobox", name="New coverage type").select_option("COMP")
        # The Limit cell takes the chosen type's shape: comprehensive is a descriptor.
        expect(row.get_by_role("textbox", name="New coverage Descriptor")).to_be_visible()
        row.get_by_role("textbox", name="New coverage Deductible", exact=True).fill("0")
        # Fields without a column open under the row from More.
        expect(row.get_by_role("combobox", name="New coverage VIN")).to_be_hidden()
        row.get_by_role("button", name="More").click()
        expect(row.get_by_role("combobox", name="New coverage VIN")).to_be_visible()
        expect(
            row.get_by_role("textbox", name="New coverage Deductible", exact=True)
        ).to_have_value("0")
        field = row.get_by_role("textbox", name="New coverage Deductible", exact=True)
        field.scroll_into_view_if_needed()
        field.blur()
        before = field.bounding_box()
        field.focus()
        assert field.bounding_box() == before
        assert admin_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        coverages.scroll_into_view_if_needed()
        admin_page.screenshot(path=str(tmp_path / f"coverage-editor-{width}.png"), caret="initial")
        row.get_by_role("button", name="Remove coverage", exact=True).click()
        expect(coverages.locator("[data-coverage-row]")).to_have_count(existing)
        coverages.get_by_role("button", name="Add coverage", exact=True).click()
        expect(coverages.locator("[data-coverage-row]")).to_have_count(existing + 1)
        # Declining the discard prompt keeps the editor and its rows.
        coverages.get_by_role("link", name="Cancel", exact=True).click()
        admin_page.locator("#app-confirm-dialog").get_by_role("button", name="Keep editing").click()
        expect(coverages.locator("[data-coverage-row]")).to_have_count(existing + 1)
        coverages.get_by_role("link", name="Cancel", exact=True).click()
        admin_page.locator("#app-confirm-dialog").get_by_role("button", name="Discard").click()
        expect(coverages.get_by_role("link", name="Edit coverages")).to_be_visible()
        expect(coverages.locator("[data-coverage-row]")).to_have_count(0)
    # Use a revision-backed fixture for writes; the list fixture is legacy history.
    engine = create_engine(e2e_env["database_url"])
    with UnitOfWork(engine) as uow:
        policy = Policy(
            policy_number="E2E-INLINE-EDIT",
            customer_id=e2e_seed.customer_id,
            insured_name="Inline Edit",
            premium="$1,000.00",
            policy_type="commercial_auto",
            carrier_name="Example Mutual",
            status="Active",
            policy_status="active",
            effective_date=business_time.today(),
            expiration_date=business_time.today() + timedelta(days=365),
        )
        policy.vehicles.append(Vehicle(year=2024, make="Volvo", model="VNL", vin="2" * 17))
        uow.session.add(policy)
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        policy_id = policy.id
        uow.commit()
    engine.dispose()
    admin_page.set_viewport_size({"width": 1365, "height": 900})
    admin_page.goto(f"{base_url}/database/policies/{policy_id}")
    details = admin_page.locator("#policy-details")
    details.get_by_role("link", name="Edit policy details").click()
    details.locator('[name="premium"]').fill("$1,234.00")
    expect(details.locator("[data-section-changes]")).to_have_text("1 change")
    with admin_page.expect_response(
        lambda response: (
            response.request.method == "POST"
            and response.url.endswith(f"/database/policies/{policy_id}")
        )
    ) as saved:
        details.get_by_role("button", name="Save details").click()
    assert saved.value.status == 200, saved.value.text()
    expect(details.locator(".policy-section-saved")).to_be_visible()
    expect(details).to_contain_text("$1,234.00")
    # The hero repeats the premium; the save refreshes it out of band.
    expect(admin_page.locator("#policy-hero")).to_contain_text("$1,234.00")
    # The next editor opens at the version that save produced, so it saves cleanly.
    vehicles = admin_page.locator("#policy-vehicles")
    vehicles.get_by_role("link", name="Edit vehicles").click()
    with admin_page.expect_response(
        lambda response: response.request.method == "POST" and response.url.endswith("/vehicles")
    ) as saved:
        vehicles.get_by_role("button", name="Save vehicles").click()
    assert saved.value.status == 200, saved.value.text()
    expect(vehicles).to_contain_text("VOLVO VNL")
    assert_no_console_errors(errors)


def test_policy_history_timeline_swaps_selected_diff(admin_page, base_url, e2e_seed):
    admin_page.goto(f"{base_url}/database/policies/{e2e_seed.policy_id}/history")
    expect(admin_page.locator(".history-timeline")).to_be_visible()
    expect(admin_page.locator(".history-timeline-item.is-selected")).to_have_count(1)
    expect(admin_page.locator("#policy-history-detail")).to_contain_text("Premium")

    older_event = admin_page.locator(".history-timeline-item a").nth(1)
    older_href = older_event.get_attribute("href")
    assert older_href is not None
    older_event.click()

    expect(admin_page).to_have_url(f"{base_url}{older_href}")
    expect(admin_page.locator("#policy-history-detail")).to_contain_text("Carrier")
    expect(admin_page.locator("#policy-history-detail")).not_to_contain_text(
        "Premium data synchronized successfully."
    )
    expect(admin_page.locator(".history-timeline-item.is-selected")).to_have_count(1)
    expect(admin_page.locator(".history-timeline-item.is-selected a")).to_have_attribute(
        "aria-current", "true"
    )
    expect(admin_page.locator(".history-timeline-item.is-selected")).to_contain_text(
        "History version 1"
    )
    expect(admin_page.locator("h1", has_text="Policy history")).to_be_visible()


def test_policy_history_timeline_stacks_on_mobile(admin_page, base_url, e2e_seed):
    admin_page.set_viewport_size({"width": 540, "height": 900})
    admin_page.goto(f"{base_url}/database/policies/{e2e_seed.policy_id}/history")
    expect(admin_page.locator(".history-workspace")).to_be_visible()
    assert (
        admin_page.locator(".history-workspace").evaluate(
            "element => getComputedStyle(element).gridTemplateColumns.split(' ').length"
        )
        == 1
    )


def test_database_tabs_swap_content_without_reloading_shell(admin_page, base_url):
    admin_page.goto(f"{base_url}/database/policies")
    expect(admin_page.get_by_role("heading", name="Database")).to_be_visible()
    expect(admin_page.locator("#policy-results")).to_be_visible()

    admin_page.get_by_role("link", name="Customers", exact=True).click()

    expect(admin_page).to_have_url(f"{base_url}/database/customers")
    expect(admin_page.get_by_role("heading", name="Database")).to_be_visible()
    expect(admin_page.locator("#customer-results")).to_be_visible()
    expect(admin_page.locator("#policy-results")).to_have_count(0)
    expect(admin_page.locator('#database-tabs a[aria-current="page"]')).to_have_text("Customers")


def test_policy_ledger_preview_density_and_selection(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/policies")
    ledger = admin_page.locator("#policy-results")
    row = ledger.locator("[data-ledger-row]").filter(has_text=POLICY_NUMBER).first
    toggle = row.locator("[data-ledger-toggle]")
    preview = row.locator("[data-ledger-preview]")

    row.locator(".ledger-insured").click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(preview).to_be_visible()
    expect(preview.get_by_role("link", name="Open full record")).to_be_visible()
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(preview).to_be_hidden()

    admin_page.get_by_role("button", name="Comfortable", exact=True).click()
    expect(ledger).to_have_attribute("data-density", "comfortable")
    admin_page.reload()
    expect(admin_page.locator("#policy-results")).to_have_attribute("data-density", "comfortable")
    admin_page.get_by_role("button", name="Compact", exact=True).click()

    row = admin_page.locator("[data-ledger-row]").filter(has_text=POLICY_NUMBER).first
    row.locator("[data-ledger-check]").check()
    selection = admin_page.locator("[data-ledger-selection]")
    expect(selection).to_be_visible()
    expect(selection).to_contain_text("1 selected")
    expect(admin_page.locator("[data-ledger-controls]")).to_be_hidden()
    selection.get_by_role("button", name="Clear", exact=True).click()
    expect(selection).to_be_hidden()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_reports_builder_switches_report_and_updates_preview(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/reports")
    expect(admin_page.locator("#report-results")).to_contain_text("Expiring policies")

    admin_page.get_by_role("link", name="Search results").click()
    expect(admin_page).to_have_url(f"{base_url}/database/reports?report=search")
    admin_page.get_by_label("Search term").fill(POLICY_NUMBER)
    expect(admin_page.locator("#report-results")).to_contain_text(POLICY_NUMBER)
    expect(admin_page.locator("#report-summary")).to_contain_text("1 rows")
    expect(admin_page.get_by_label("Search term")).to_be_focused()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_reports_background_job_appears_in_recent_exports(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/reports?report=customers")
    admin_page.get_by_role("button", name="Start export job").click()
    recent = admin_page.locator("#recent-exports")
    expect(recent.get_by_role("link", name="Download").first).to_be_visible()
    expect(recent).to_contain_text("Customer directory")
    expect(admin_page).to_have_url(f"{base_url}/database/reports?report=customers")
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_customer_ledger_preview_and_remembered_sort(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/database/customers")
    ledger = admin_page.locator("#customer-results")
    row = ledger.locator("[data-ledger-row]").first
    row.locator(".ledger-count").click()
    expect(row.locator("[data-ledger-preview]")).to_be_visible()
    expect(row.get_by_role("link", name="Open customer")).to_be_visible()

    ledger.get_by_role("link", name="Sort by Policies").click()
    expect(admin_page).to_have_url(f"{base_url}/database/customers?sort=policies_asc")
    admin_page.get_by_role("link", name="Policies", exact=True).click()
    expect(admin_page.locator("#policy-results")).to_be_visible()
    admin_page.get_by_role("link", name="Customers", exact=True).click()
    expect(
        admin_page.locator("#customer-results").get_by_role(
            "link", name="Sort by Policies, currently ascending"
        )
    ).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
