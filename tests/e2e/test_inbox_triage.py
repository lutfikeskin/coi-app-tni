"""Inbox triage review page: verdicts swap one row in place; failures keep the page."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from playwright.sync_api import expect
from sqlalchemy import create_engine
from support.assertions import assert_no_csrf_json_error, attach_console_collector

from core.inbox_triage_models import InboxTriageMessage
from core.platform.unit_of_work import UnitOfWork

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def triage_rows(e2e_env):
    engine = create_engine(e2e_env["database_url"])
    now = datetime.utcnow()
    with UnitOfWork(engine) as uow:
        for message_id, subject, decision in (
            ("e2e-coi", "COI for Example Shipper", "coi"),
            ("e2e-other", "COI for Second Shipper", "review"),
        ):
            uow.session.add(
                InboxTriageMessage(
                    tenant_id=1,
                    mailbox_email="sales@example.com",
                    gmail_message_id=message_id,
                    gmail_thread_id=f"thread-{message_id}",
                    received_at=now - timedelta(minutes=10),
                    sender_email="broker@example.com",
                    subject=subject,
                    status="done",
                    attempts=1,
                    classifier="jev",
                    coi_probability=0.91 if decision == "coi" else 0.5,
                    decision=decision,
                    details={
                        "holder_name": "Example Shipper",
                        "interest_type": "certificate_holder",
                    },
                    match_status="not_found",
                    candidate_count=0,
                    created_at=now,
                    updated_at=now,
                )
            )
        uow.commit()
    yield
    with UnitOfWork(engine) as uow:
        uow.session.query(InboxTriageMessage).filter(
            InboxTriageMessage.gmail_message_id.in_(("e2e-coi", "e2e-other"))
        ).delete(synchronize_session=False)
        uow.commit()
    engine.dispose()


def test_review_answers_swap_the_row_and_failures_keep_the_page(admin_page, base_url, triage_rows):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/admin/inbox-triage")
    expect(admin_page.get_by_role("heading", name="Inbox Triage", exact=True)).to_be_visible()
    row = admin_page.locator("[data-triage-row]").filter(has_text="COI for Example Shipper")
    other = admin_page.locator("[data-triage-row]").filter(has_text="COI for Second Shipper")
    expect(row.get_by_text("No policy found")).to_be_visible()
    expect(row.get_by_text("Details right?")).to_have_count(0)

    row.get_by_role("button", name="Yes").first.click()
    expect(row.get_by_text("Details right?")).to_be_visible()
    expect(row.get_by_role("button", name="Yes").first).to_have_attribute("aria-pressed", "true")
    expect(admin_page).to_have_url(f"{base_url}/admin/inbox-triage")
    assert_no_csrf_json_error(admin_page)

    # A failed request leaves the row as it was and says so.
    admin_page.route("**/admin/inbox-triage/messages/*/review", lambda route: route.abort())
    other.get_by_role("button", name="No").click()
    expect(admin_page.get_by_text("The answer was not saved. Try again.")).to_be_visible()
    expect(other.get_by_role("button", name="No")).to_have_attribute("aria-pressed", "false")
    admin_page.unroute("**/admin/inbox-triage/messages/*/review")

    admin_page.reload()
    expect(row.get_by_role("button", name="Yes").first).to_have_attribute("aria-pressed", "true")
    # Only the aborted request may log an error.
    assert not [
        error
        for error in errors
        if "net::ERR_FAILED" not in error and "Failed to fetch" not in error
    ]
