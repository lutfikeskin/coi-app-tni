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
    viewer = admin_page.locator("#review-pdf-viewer")
    expect(viewer).to_be_visible()
    expect(viewer.locator('iframe[title="Uploaded policy PDF"]')).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_review_evidence_jump_and_restore_autosave(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(
        f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review"
    )

    evidence = admin_page.locator('[data-pdf-jump="2"]')
    expect(evidence).to_be_visible()
    evidence.click()
    expect(
        admin_page.locator('#review-pdf-viewer iframe[title="Uploaded policy PDF"]')
    ).to_have_attribute("src", re.compile(r"#page=2$"))

    insured_name = admin_page.locator('input[name="insured_name"]')
    with admin_page.expect_response(re.compile(r"/review/draft$"), timeout=10_000) as draft_info:
        insured_name.fill("Edited Ada")
    assert draft_info.value.status == 200
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)
    expect(admin_page.locator('input[name="expected_draft_version"]')).to_have_value("1")
    restore = admin_page.get_by_role("button", name="Restore", exact=True)
    expect(restore).to_be_visible()

    with admin_page.expect_response(re.compile(r"/review/draft$"), timeout=10_000) as restore_info:
        restore.click()
    assert restore_info.value.status == 200
    expect(insured_name).to_have_value("Ada Lovelace", timeout=10_000)
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible()
    expect(admin_page.get_by_role("button", name="Restore", exact=True)).to_have_count(0)
    admin_page.reload()
    expect(admin_page.locator('input[name="insured_name"]')).to_have_value("Ada Lovelace")

    # Establish a persisted override, then change it again and activate Restore
    # by keyboard while focusout submits the older value. The queued restored
    # value must win after the first request completes.
    with admin_page.expect_response(re.compile(r"/review/draft$"), timeout=10_000) as keyboard_draft_info:
        insured_name.fill("Keyboard Ada")
    assert keyboard_draft_info.value.status == 200
    restore = admin_page.get_by_role("button", name="Restore", exact=True)
    expect(restore).to_be_visible()
    insured_name.fill("Keyboard Pending")
    with admin_page.expect_response(re.compile(r"/review/draft$"), timeout=10_000) as keyboard_pending_info:
        restore.focus()
        admin_page.keyboard.press("Enter")
    assert keyboard_pending_info.value.status == 200
    expect(insured_name).to_have_value("Ada Lovelace", timeout=10_000)
    admin_page.wait_for_timeout(1_000)  # wait for queued restored-value autosave
    admin_page.reload()
    expect(admin_page.locator('input[name="insured_name"]')).to_have_value("Ada Lovelace")
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_review_draft_autosave_uses_bounded_retry_after_failure(
    admin_page, base_url, e2e_seed
):
    attempts = 0

    def intercept_draft_post(route):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            route.continue_()
        else:
            route.fulfill(
                status=503,
                content_type="text/html",
                body="Draft service temporarily unavailable",
            )

    admin_page.goto(
        f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review"
    )
    admin_page.route(re.compile(r".*/review/draft$"), intercept_draft_post)
    insured_name = admin_page.locator('input[name="insured_name"]')

    # First failure retries successfully. A later failure must still receive all
    # bounded retries, proving success reset the retry count.
    insured_name.fill("Retry reset proof")
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)
    expect(admin_page.locator(".global-status")).to_have_text(
        "Draft autosave recovered.", timeout=10_000
    )
    assert attempts == 2

    insured_name.fill("Retry exhaustion proof")
    retry_notice = admin_page.locator("[data-review-draft-autosave-retry-notice]")
    expect(retry_notice).to_be_visible(timeout=12_000)
    assert attempts == 6
    admin_page.wait_for_timeout(1000)
    assert attempts == 6


def test_review_draft_recovery_preserves_unrelated_htmx_error(
    admin_page, base_url, e2e_seed
):
    attempts = 0

    def intercept_first_draft_post(route):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            route.fulfill(
                status=503,
                content_type="text/html",
                body="Draft service temporarily unavailable",
            )
        else:
            route.continue_()

    admin_page.goto(
        f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review"
    )
    admin_page.route(re.compile(r".*/review/draft$"), intercept_first_draft_post)
    admin_page.locator('input[name="insured_name"]').fill("Recovery proof")
    expect(admin_page.locator(".global-status")).to_have_text(
        "Draft autosave could not be completed. Retrying your edits.", timeout=10_000
    )

    # A non-review HTMX failure replaces the draft status and clears its marker.
    admin_page.evaluate(
        """() => {
          const source = document.createElement('button');
          document.body.append(source);
          htmx.ajax('GET', '/not-found', { source, target: '#process-policies-review' });
        }"""
    )
    unrelated_error = "The page could not be refreshed. Your search options are unchanged."
    expect(admin_page.locator(".global-status")).to_have_text(
        unrelated_error, timeout=10_000
    )
    assert admin_page.locator(".global-status").evaluate(
        "element => !element.hasAttribute('data-status-source')"
    )

    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)
    expect(admin_page.locator(".global-status")).to_have_text(unrelated_error)
    assert attempts == 2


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
