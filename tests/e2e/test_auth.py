"""PC-00 authentication browser coverage."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from support.assertions import (
    assert_no_console_errors,
    assert_no_csrf_json_error,
    attach_console_collector,
)
from support.seed import LOCAL_PASSWORD

pytestmark = pytest.mark.e2e


def test_sign_in_page_shows_development_password(fresh_page, base_url):
    errors = attach_console_collector(fresh_page)
    expect(fresh_page.get_by_role("heading", name="Sign in to the operations desk")).to_be_visible()
    expect(fresh_page.locator("#password")).to_be_visible()
    expect(fresh_page.get_by_role("button", name="Sign in locally")).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(fresh_page)


def test_local_login_reaches_dashboard(page, base_url):
    errors = attach_console_collector(page)
    page.goto(f"{base_url}/")
    page.fill("#password", LOCAL_PASSWORD)
    page.get_by_role("button", name="Sign in locally").click()
    page.wait_for_url("**/dashboard")
    expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(page)


def test_bad_password_stays_on_sign_in(page, base_url):
    page.goto(f"{base_url}/")
    page.fill("#password", "wrong-password")
    page.get_by_role("button", name="Sign in locally").click()
    page.wait_for_url("**/auth/sign-in?error=invalid_login")
    expect(page.locator("#password")).to_be_visible()
    expect(page.get_by_text("Sign-in was not completed")).to_be_visible()
