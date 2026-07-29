"""Browser coverage for the Database customer-assignment queue."""

from __future__ import annotations

import re
import pytest
from playwright.sync_api import expect
from sqlalchemy import create_engine, text

from support.assertions import assert_no_csrf_json_error, attach_console_collector


pytestmark = pytest.mark.e2e


def test_operator_resolves_existing_and_new_customer_assignments(
    operator_page,
    base_url,
    e2e_seed,
    e2e_env,
):
    page = operator_page
    errors = attach_console_collector(page)
    queue_url = f"{base_url}/database/needs-customer-assignment"

    page.goto(queue_url)
    expect(page.get_by_role("heading", name="Needs customer assignment")).to_be_visible()
    expect(
        page.get_by_role("link", name="E2E-ASSIGN-SELECT", exact=True)
    ).to_be_visible()
    expect(
        page.get_by_role("link", name="E2E-ASSIGN-CREATE", exact=True)
    ).to_be_visible()

    page.goto(
        f"{base_url}/database/needs-customer-assignment/"
        f"{e2e_seed.assignment_select_policy_id}"
    )
    page.get_by_label("Search servicing customers").fill("Ada")
    page.get_by_role("button", name="Search candidates").click()
    expect(page.get_by_label("Ada Lovelace", exact=True)).to_be_visible()
    page.get_by_label("Ada Lovelace", exact=True).check()
    page.get_by_role("button", name="Save assignment").click()
    expect(page).to_have_url(re.compile(r"/database/needs-customer-assignment\?assigned=1$"))
    expect(
        page.get_by_role("link", name="E2E-ASSIGN-SELECT", exact=True)
    ).to_have_count(0)
    expect(
        page.get_by_role("link", name="E2E-ASSIGN-CREATE", exact=True)
    ).to_be_visible()

    page.goto(
        f"{base_url}/database/needs-customer-assignment/"
        f"{e2e_seed.assignment_create_policy_id}"
    )
    page.get_by_label("First name").fill("Grace")
    page.get_by_label("Last name").fill("Hopper")
    page.get_by_label(
        re.compile(r"Create a separate commercial account")
    ).check()
    page.get_by_role("button", name="Save assignment").click()
    expect(page).to_have_url(re.compile(r"/database/needs-customer-assignment\?assigned=1$"))
    expect(page.get_by_text("No policies need customer assignment")).to_be_visible()

    engine = create_engine(e2e_env["database_url"])
    try:
        with engine.connect() as connection:
            customer_id, account_id = connection.execute(
                text("SELECT customer_id, account_id FROM policies WHERE id = :policy_id"),
                {"policy_id": e2e_seed.assignment_create_policy_id},
            ).one()
            full_name, party_id = connection.execute(
                text("SELECT full_name, party_id FROM customers WHERE id = :customer_id"),
                {"customer_id": customer_id},
            ).one()
            party_type = connection.execute(
                text("SELECT party_type FROM parties WHERE id = :party_id"),
                {"party_id": party_id},
            ).scalar_one()
            account_type = connection.execute(
                text("SELECT account_type FROM accounts WHERE id = :account_id"),
                {"account_id": account_id},
            ).scalar_one()
    finally:
        engine.dispose()

    assert full_name == "Grace Hopper"
    assert party_type == "person"
    assert account_type == "commercial"
    assert account_id != e2e_seed.assignment_create_original_account_id
    assert_no_csrf_json_error(page)
    assert not errors
