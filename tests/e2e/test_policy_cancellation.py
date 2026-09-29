"""Pending Cancellations tab, then cancel and reinstate from the policy page."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect
from support.assertions import assert_no_csrf_json_error, attach_console_collector

pytestmark = pytest.mark.e2e


def test_operator_cancels_from_pending_and_reinstates(operator_page, base_url, e2e_seed):
    page = operator_page
    errors = attach_console_collector(page)
    policy_path = f"/database/policies/{e2e_seed.cancellation_policy_id}"

    page.goto(f"{base_url}/database/policies")
    page.get_by_role("link", name="Pending cancellations").click()
    expect(page.get_by_role("heading", name="Pending cancellations", exact=True)).to_be_visible()
    rows = page.locator("#pending-cancellation-results [data-ledger-row]")
    row = rows.filter(has_text="E2E-CANCEL-1")
    expect(row).to_be_visible()
    row.get_by_role("button", name="Details for E2E-CANCEL-1").click()
    expect(row.get_by_role("heading", name="Cancellation letters")).to_be_visible()
    expect(row.get_by_label("Why is it not being canceled? (required)")).to_be_visible()

    row.locator("[data-ledger-line]").get_by_role("link", name="Cancel policy").click()
    expect(page).to_have_url(f"{base_url}{policy_path}#policy-cancellation")
    card = page.locator("#policy-cancellation")
    card.locator("summary", has_text="Cancel policy").click()
    card.get_by_label("Reason").select_option("insured_request")
    card.get_by_label("Cancellation effective date").fill("2026-09-15")
    card.get_by_label("Comment (required)").fill("Insured sold the business.")
    card.get_by_role("button", name="Cancel policy").click()

    expect(page.get_by_text("Policy canceled.")).to_be_visible()
    card = page.locator("#policy-cancellation")
    expect(card.get_by_text("Canceled by the insured")).to_be_visible()
    expect(card.get_by_text("Insured sold the business.", exact=True)).to_be_visible()
    assert_no_csrf_json_error(page)

    page.goto(f"{base_url}/database/pending-cancellations")
    expect(rows.filter(has_text="E2E-CANCEL-1")).to_have_count(0)

    page.goto(f"{base_url}{policy_path}")
    card = page.locator("#policy-cancellation")
    card.locator("summary", has_text="Reinstate policy").click()
    card.get_by_label("Reinstatement effective date").fill("2026-09-20")
    card.get_by_label("Comment (required)").fill("Insured changed their mind; carrier reinstated.")
    card.get_by_role("button", name="Reinstate").click()

    expect(page.get_by_text("Policy reinstated.")).to_be_visible()
    expect(page.locator("#policy-cancellation").get_by_text("Not canceled.")).to_be_visible()
    assert not errors
