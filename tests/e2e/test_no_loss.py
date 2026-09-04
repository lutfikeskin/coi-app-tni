"""No-loss statement browser coverage (Wave 4 toggle behavior)."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from support.assertions import (
    assert_no_console_errors,
    assert_no_csrf_json_error,
    attach_console_collector,
)

pytestmark = pytest.mark.e2e


def test_removal_checkbox_enables_cancellation_date(admin_page, base_url, e2e_seed):
    """Wave 4: the date input is disabled until Removal is checked (no hx-on)."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/no-loss/create?policy_id={e2e_seed.policy_id}")
    removal = admin_page.locator("#no-loss-removal")
    date_input = admin_page.locator("#no-loss-cancellation-date")
    expect(removal).to_be_visible()
    expect(date_input).to_be_disabled()
    removal.check()
    expect(date_input).to_be_enabled()
    removal.uncheck()
    expect(date_input).to_be_disabled()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
