"""PC-03 / FC-03 Process Policies browser coverage."""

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
from support.seed import blank_pdf

pytestmark = pytest.mark.e2e


def test_upload_page_renders_dropzone(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/policies/process")
    expect(admin_page.get_by_role("heading", name="Process Policies")).to_be_visible()
    expect(admin_page.locator("[data-upload-dropzone]")).to_be_visible()
    expect(admin_page.locator("[data-upload-input]")).to_be_attached()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_seeded_review_page_shows_editors_and_actions(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    review_url = (
        f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review"
    )
    response = admin_page.goto(review_url)
    assert response is not None
    assert response.status == 200

    expect(admin_page.locator('input[name="insured_name"]')).to_be_visible()
    expect(admin_page.get_by_role("button", name="Confirm & Save")).to_be_visible()
    expect(admin_page.get_by_role("button", name=re.compile(r"Discard"))).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_upload_submits_without_auth_or_csrf_failure(admin_page, base_url, tmp_path):
    """Upload reaches a job page; extraction may fail without Gemini — not 403."""
    pdf_path = tmp_path / "upload-e2e.pdf"
    pdf_path.write_bytes(blank_pdf())

    admin_page.goto(f"{base_url}/policies/process")
    admin_page.locator("[data-upload-input]").set_input_files(str(pdf_path))
    admin_page.locator("form[data-upload-form]").get_by_role(
        "button", name="Upload and extract"
    ).click()
    admin_page.wait_for_url("**/policies/process/**", timeout=60_000)

    assert "csrf.invalid_origin" not in admin_page.content()
    assert "auth.unauthorized" not in admin_page.content()
    url = admin_page.url
    assert "/policies/process" in url
    body = admin_page.content().lower()
    assert (
        "job" in body
        or "review" in body
        or "failed" in body
        or "queued" in body
        or "succeeded" in body
        or "upload" in body
    )
