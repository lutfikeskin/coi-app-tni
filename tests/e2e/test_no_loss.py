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
    """Wave 4: the date stays submittable (readonly, not disabled) until Removal."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/no-loss/create?policy_id={e2e_seed.policy_id}")
    removal = admin_page.locator("#no-loss-removal")
    date_input = admin_page.locator("#no-loss-cancellation-date")
    expect(removal).to_be_visible()
    assert date_input.evaluate("el => el.disabled") is False
    expect(date_input).to_have_js_property("readOnly", True)
    expect(date_input).to_have_attribute("aria-disabled", "true")
    removal.check()
    assert date_input.evaluate("el => el.disabled") is False
    expect(date_input).to_have_js_property("readOnly", False)
    expect(date_input).to_have_attribute("aria-disabled", "false")
    removal.uncheck()
    assert date_input.evaluate("el => el.disabled") is False
    expect(date_input).to_have_js_property("readOnly", True)
    expect(date_input).to_have_attribute("aria-disabled", "true")
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
