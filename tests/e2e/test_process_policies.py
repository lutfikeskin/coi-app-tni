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
    expect(admin_page.get_by_role("button", name="Start Extraction")).to_be_visible()
    assert admin_page.locator('select[name="requested_policy_type"]').input_value() == "commercial_auto"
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
    expect(admin_page.get_by_role("button", name="Save to the Database")).to_be_visible()
    expect(admin_page.get_by_role("button", name=re.compile(r"Discard"))).to_be_visible()
    expect(admin_page.locator("#review-pdf-viewer")).to_be_visible()
    expect(admin_page.locator(".coi-pdf-toolbar")).to_be_visible(timeout=10_000)
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_selected_upload_files_can_be_removed_and_cleared(
    admin_page, base_url, tmp_path
):
    first = tmp_path / "first-policy.pdf"
    second = tmp_path / "second-policy.pdf"
    first.write_bytes(blank_pdf())
    second.write_bytes(blank_pdf())

    admin_page.goto(f"{base_url}/policies/process")
    upload_input = admin_page.locator("[data-upload-input]")
    upload_input.set_input_files([str(first), str(second)])

    selection = admin_page.locator("[data-upload-selection]")
    expect(selection).to_be_visible()
    expect(selection.locator("li")).to_have_count(2)
    admin_page.locator('[data-upload-remove="0"]').click()
    expect(selection.locator("li")).to_have_count(1)
    assert upload_input.evaluate("input => input.files.length") == 1

    admin_page.locator("[data-upload-clear]").click()
    expect(selection).to_be_hidden()
    assert upload_input.evaluate("input => input.files.length") == 0


def test_review_reflows_without_clipping(admin_page, base_url, e2e_seed):
    admin_page.set_viewport_size({"width": 768, "height": 759})
    admin_page.goto(
        f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review"
    )

    viewer = admin_page.locator(".review-split-viewer")
    fields = admin_page.locator(".review-split-fields")
    action_bar = admin_page.locator(".review-action-bar")
    expect(viewer).to_be_visible()
    expect(fields).to_be_visible()
    expect(action_bar).to_be_visible()
    metrics = admin_page.evaluate(
        """() => ({
          overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          viewerTop: document.querySelector('.review-split-viewer').getBoundingClientRect().top,
          fieldsTop: document.querySelector('.review-split-fields').getBoundingClientRect().top,
        })"""
    )
    assert metrics["overflow"] <= 1
    assert metrics["viewerTop"] < metrics["fieldsTop"]

    admin_page.evaluate("document.documentElement.style.zoom = '2'")
    zoomed = action_bar.evaluate(
        """bar => {
          const barBox = bar.getBoundingClientRect();
          const buttonBox = bar.querySelector('.primary-button').getBoundingClientRect();
          return {
            barLeft: barBox.left,
            barRight: barBox.right,
            buttonLeft: buttonBox.left,
            buttonRight: buttonBox.right,
          };
        }"""
    )
    assert zoomed["buttonLeft"] >= zoomed["barLeft"]
    assert zoomed["buttonRight"] <= zoomed["barRight"] + 1


def test_upload_submits_without_auth_or_csrf_failure(admin_page, base_url, tmp_path):
    """Upload reaches a job page; extraction may fail without Gemini — not 403."""
    pdf_path = tmp_path / "upload-e2e.pdf"
    pdf_path.write_bytes(blank_pdf())

    admin_page.goto(f"{base_url}/policies/process")
    admin_page.locator("[data-upload-input]").set_input_files(str(pdf_path))
    admin_page.locator("form[data-upload-form]").get_by_role(
        "button", name="Start Extraction"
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
