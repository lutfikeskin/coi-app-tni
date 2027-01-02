"""PC-03 / FC-03 Process Policies browser coverage."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qsl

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
    assert (
        admin_page.locator('select[name="requested_policy_type"]').input_value()
        == "commercial_auto"
    )
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_seeded_review_page_shows_editors_and_actions(admin_page, base_url, e2e_seed, e2e_env):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from core.application.artifact_storage_fs import FileSystemArtifactStore
    from core.application.extraction_jobs import ExtractionJobService

    engine = create_engine(e2e_env["database_url"])
    with Session(engine) as session:
        service = ExtractionJobService(
            session, FileSystemArtifactStore(str(e2e_env["artifact_dir"]))
        )
        job = service.operations.get(e2e_seed.review_job_uuid)
        service._write_review_draft_artifact(
            job, {"policy_overrides": {"liability_limit": "$2,000,000"}}, version=1
        )
        session.commit()
    engine.dispose()
    errors = attach_console_collector(admin_page)
    review_url = f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review"
    response = admin_page.goto(review_url)
    assert response is not None
    assert response.status == 200

    expect(admin_page.locator('[name="liability_limit"]')).to_have_count(0)
    expect(admin_page.locator("form[data-review-draft-autosave]")).to_have_count(0)
    admin_page.get_by_role("button", name="Add coverage", exact=True).click()
    admin_page.locator('[name="coverages.0.coverage_code"]').select_option("AUTO_LIAB_CSL")
    amount = admin_page.locator('[name="coverages.0.combined_single_limit"]')
    amount.fill("1-2m")
    with admin_page.expect_response(re.compile(r"/review/draft$")) as invalid:
        admin_page.get_by_role("button", name="Save revised draft").click()
    assert invalid.value.status == 422
    expect(amount).to_have_value("1-2m")
    # The intentionally rejected request is reported by the browser console.
    errors[:] = [error for error in errors if "422" not in error]
    amount.fill("2000000")
    with admin_page.expect_response(re.compile(r"/review/draft$")) as revised:
        admin_page.get_by_role("button", name="Save revised draft").click()
    assert revised.value.status == 200
    expect(admin_page.locator("form[data-review-draft-autosave]")).to_have_count(1)
    form = admin_page.locator("#process-policies-review-form")
    expected = {
        name: form.locator(f'[name="{name}"]').input_value()
        for name in ("_csrf", "expected_state_token")
    }
    with admin_page.expect_response(re.compile(r"/review/draft/discard$")) as discarded:
        admin_page.get_by_role("button", name="Discard draft", exact=True).click()
    assert discarded.value.status == 200
    fields = parse_qsl(discarded.value.request.post_data, keep_blank_values=True)
    assert sorted(name for name, _ in fields) == sorted(expected)
    assert dict(fields) == expected
    expect(admin_page.locator('input[name="insured_name"]')).to_be_visible()
    expect(admin_page.get_by_role("button", name="Save to the Database")).to_be_visible()
    expect(admin_page.get_by_role("button", name="Remove entire review")).to_be_visible()
    expect(admin_page.locator("#review-pdf-viewer")).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)


def test_review_evidence_jump_and_restore_autosave(admin_page, base_url, e2e_seed):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review")

    evidence = admin_page.locator('[data-pdf-jump="2"]')
    expect(evidence).to_be_visible()
    viewer = admin_page.locator("#review-pdf-viewer")
    expect(viewer.locator("iframe")).to_have_attribute("loading", "lazy")
    expect(viewer.locator("iframe")).to_have_attribute("src", re.compile(r"#navpanes=0$"))
    expect(viewer.locator("canvas, .coi-pdf-toolbar")).to_have_count(0)
    evidence.click()
    expect(viewer.locator("iframe")).to_have_attribute("src", re.compile(r"#navpanes=0&page=2$"))

    insured_name = admin_page.locator('input[name="insured_name"]')
    with admin_page.expect_response(re.compile(r"/review/draft$"), timeout=10_000) as draft_info:
        insured_name.fill("Edited Ada")
    assert draft_info.value.status == 200
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)
    expect(admin_page.locator("[data-review-draft-discard]")).to_be_visible()
    restore = admin_page.get_by_role("button", name="Restore Insured name", exact=True)
    expect(restore).to_be_visible()

    with admin_page.expect_response(re.compile(r"/review/draft$"), timeout=10_000) as restore_info:
        restore.click()
    assert restore_info.value.status == 200
    expect(insured_name).to_have_value("Ada Lovelace", timeout=10_000)
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible()
    expect(admin_page.get_by_role("button", name="Restore Insured name", exact=True)).to_have_count(
        0
    )
    admin_page.reload()
    expect(admin_page.locator('input[name="insured_name"]')).to_have_value("Ada Lovelace")

    # Establish a persisted override, then change it again and activate Restore
    # by keyboard while focusout submits the older value. The queued restored
    # value must win after the first request completes.
    with admin_page.expect_response(
        re.compile(r"/review/draft$"), timeout=10_000
    ) as keyboard_draft_info:
        insured_name.fill("Keyboard Ada")
    assert keyboard_draft_info.value.status == 200
    restore = admin_page.get_by_role("button", name="Restore Insured name", exact=True)
    expect(restore).to_be_visible()
    insured_name.fill("Keyboard Pending")
    with admin_page.expect_response(
        re.compile(r"/review/draft$"), timeout=10_000
    ) as keyboard_pending_info:
        restore.focus()
        admin_page.keyboard.press("Enter")
    assert keyboard_pending_info.value.status == 200
    expect(insured_name).to_have_value("Ada Lovelace", timeout=10_000)
    admin_page.wait_for_timeout(1_000)  # wait for queued restored-value autosave
    admin_page.reload()
    expect(admin_page.locator('input[name="insured_name"]')).to_have_value("Ada Lovelace")
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_review_draft_autosave_uses_bounded_retry_after_failure(admin_page, base_url, e2e_seed):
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

    admin_page.goto(f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review")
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


def test_review_draft_recovery_preserves_unrelated_htmx_error(admin_page, base_url, e2e_seed):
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

    admin_page.goto(f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review")
    admin_page.route(re.compile(r".*/review/draft$"), intercept_first_draft_post)
    admin_page.locator('input[name="insured_name"]').fill("Recovery proof")
    expect(admin_page.locator(".global-status")).to_have_text(
        "Draft autosave could not be completed. Retrying your edits.", timeout=10_000
    )

    # A non-review HTMX failure lands in the assertive errors region, leaving
    # the polite draft status alone (Wave 3 channel split).
    admin_page.evaluate(
        """() => {
          const source = document.createElement('button');
          document.body.append(source);
          htmx.ajax('GET', '/not-found', { source, target: '#process-policies-review' });
        }"""
    )
    unrelated_error = "The request could not be completed. Your edits remain on this page."
    expect(admin_page.locator(".global-errors")).to_have_text(unrelated_error, timeout=10_000)
    expect(admin_page.locator(".global-errors")).to_have_attribute("role", "alert")
    assert "Retrying your edits" not in (admin_page.locator(".global-errors").inner_text() or "")

    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)
    expect(admin_page.locator(".global-errors")).to_have_text(unrelated_error)
    assert attempts == 2


def test_rejected_security_token_tells_the_user_to_reload(admin_page, base_url):
    def reject_token(route):
        route.fulfill(
            status=403,
            content_type="application/json",
            body=json.dumps(
                {
                    "message": "The security token is invalid or expired.",
                    "error_code": "csrf.invalid",
                    "correlation_id": "e2e",
                    "field_errors": [],
                }
            ),
        )

    admin_page.goto(f"{base_url}/policies/process")
    admin_page.route(re.compile(r".*/csrf-probe$"), reject_token)
    admin_page.evaluate(
        """() => {
          const source = document.createElement('button');
          document.body.append(source);
          htmx.ajax('POST', '/csrf-probe', { source, target: 'body', swap: 'none' });
        }"""
    )
    expect(admin_page.locator(".global-errors")).to_have_text(
        "The security token is invalid or expired. Reload the page and try again.",
        timeout=10_000,
    )


def test_selected_upload_files_can_be_removed_and_cleared(admin_page, base_url, tmp_path):
    first = tmp_path / "first-policy.pdf"
    second = tmp_path / "second-policy.pdf"
    first.write_bytes(blank_pdf())
    second.write_bytes(blank_pdf())

    admin_page.goto(f"{base_url}/policies/process")
    upload_input = admin_page.locator("[data-upload-input]")
    upload_input.set_input_files([str(first), str(second)])

    admin_page.locator("[data-upload-dropzone]").evaluate("""zone => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(['%PDF-1.4'], 'third-policy.pdf', {type: 'application/pdf'}));
      transfer.items.add(new File(['%PDF-1.4'], 'fourth-policy.pdf', {type: 'application/pdf'}));
      zone.dispatchEvent(new DragEvent('drop', {bubbles: true, dataTransfer: transfer}));
    }""")

    selection = admin_page.locator("[data-upload-selection]")
    expect(selection).to_be_visible()
    expect(selection.locator("li")).to_have_count(4)
    assert upload_input.evaluate("input => [...input.files].map(file => file.name)") == [
        "first-policy.pdf",
        "second-policy.pdf",
        "third-policy.pdf",
        "fourth-policy.pdf",
    ]
    admin_page.locator('[data-upload-remove="0"]').click()
    expect(selection.locator("li")).to_have_count(3)
    assert upload_input.evaluate("input => input.files.length") == 3

    admin_page.locator("[data-upload-clear]").click()
    expect(selection).to_be_hidden()
    assert upload_input.evaluate("input => input.files.length") == 0


def test_review_reflows_without_clipping(admin_page, base_url, e2e_seed):
    admin_page.set_viewport_size({"width": 768, "height": 759})
    admin_page.goto(f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review")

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
    """Upload stays on the workspace queue; extraction may fail without Gemini — not 403."""
    pdf_path = tmp_path / "upload-e2e.pdf"
    pdf_path.write_bytes(blank_pdf())

    admin_page.goto(f"{base_url}/policies/process")
    admin_page.locator("[data-upload-input]").set_input_files(str(pdf_path))
    admin_page.locator("form[data-upload-form]").get_by_role(
        "button", name="Start Extraction"
    ).click()
    admin_page.wait_for_url("**/policies/process?uploaded=1*", timeout=60_000)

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


def test_review_autosave_preserves_focus_and_pdf_viewer(admin_page, base_url, e2e_seed):
    """Autosave keeps focus, caret and the original PDF iframe."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/policies/process/jobs/{e2e_seed.review_job_uuid}/review")
    field = admin_page.locator('input[name="insured_name"]')
    iframe = admin_page.locator("#review-pdf-viewer iframe")
    expect(iframe).to_be_attached()
    iframe_id = iframe.evaluate("element => element.src")

    field.click()
    field.press_sequentially(" Focus", delay=30)
    with admin_page.expect_response(re.compile(r"/review/draft$"), timeout=10_000):
        pass
    admin_page.wait_for_timeout(2_500)  # debounce + swap + settle
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)

    expect(admin_page.locator('input[name="insured_name"]')).to_be_focused()
    assert "Focus" in (admin_page.locator('input[name="insured_name"]').input_value() or "")
    # PDF viewer untouched by the form-only swap: same frame, same src.
    expect(admin_page.locator("#review-pdf-viewer iframe")).to_be_attached()
    assert (
        admin_page.locator("#review-pdf-viewer iframe").evaluate("element => element.src")
        == iframe_id
    )
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_upload_dropzone_exposes_single_tab_stop(admin_page, base_url):
    """Wave 3: the file input (not the wrapper div) is the keyboard control."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/policies/process")
    zone = admin_page.locator("[data-upload-dropzone]")
    expect(zone).to_be_visible()
    assert zone.get_attribute("tabindex") is None
    assert zone.get_attribute("role") is None
    file_input = admin_page.locator("[data-upload-input]")
    file_input.focus()
    expect(file_input).to_be_focused()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_upload_refreshes_queue_without_full_reload(admin_page, base_url, tmp_path):
    """Wave 3: successful upload refreshes the queue in place (no navigation)."""
    from support.seed import blank_pdf

    errors = attach_console_collector(admin_page)
    pdf_path = tmp_path / "upload-noreload.pdf"
    pdf_path.write_bytes(blank_pdf())
    admin_page.goto(f"{base_url}/policies/process")
    admin_page.evaluate(
        "() => { document.querySelector('.global-errors').textContent = 'stale error'; }"
    )
    # NOTE: history.replaceState also fires framenavigated, so only full
    # document loads count as reloads here.
    loads = []
    admin_page.on("load", lambda page: loads.append(page.url))
    admin_page.locator("[data-upload-input]").set_input_files(str(pdf_path))
    admin_page.locator("form[data-upload-form]").get_by_role(
        "button", name="Start Extraction"
    ).click()
    expect(admin_page.locator(".global-status")).to_have_text(
        re.compile(r"Upload complete\. 1 file queued"), timeout=60_000
    )
    expect(admin_page).to_have_url(re.compile(r"uploaded=1"))
    queue = admin_page.locator("#process-policies-queue")
    expect(queue).to_be_visible()
    # The uploaded file shows up in the live queue without a reload.
    expect(queue).to_contain_text("upload-noreload.pdf", timeout=15_000)
    expect(queue.locator(".process-queue-empty")).to_have_count(0)
    badge = queue.locator(".process-queue-count")
    if badge.count():
        expect(badge.first).not_to_have_text("")
    expect(admin_page.locator(".global-errors")).to_have_text("")
    assert not loads, f"upload caused full document loads: {loads}"
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_upload_cancel_aborts_inflight_post(admin_page, base_url, tmp_path):
    """Wave 3: Cancel aborts a stalled upload and restores the form."""
    from support.seed import blank_pdf

    errors = attach_console_collector(admin_page)
    pdf_path = tmp_path / "upload-cancel.pdf"
    pdf_path.write_bytes(blank_pdf())

    def stall_upload(route):
        # Never respond: the request hangs until the test cancels it.
        return None

    admin_page.route("**/policies/process/uploads", stall_upload)
    admin_page.goto(f"{base_url}/policies/process")
    admin_page.locator("[data-upload-input]").set_input_files(str(pdf_path))
    admin_page.locator("form[data-upload-form]").get_by_role(
        "button", name="Start Extraction"
    ).click()
    cancel = admin_page.locator("[data-upload-cancel]")
    expect(cancel).to_be_visible(timeout=10_000)
    cancel.click()
    expect(admin_page.locator("#upload-progress")).to_be_hidden(timeout=10_000)
    expect(admin_page.locator(".global-status")).to_have_text("Upload cancelled.")
    start = admin_page.locator("form[data-upload-form]").get_by_role(
        "button", name="Start Extraction"
    )
    expect(start).to_be_enabled()
    assert_no_console_errors(errors)


def test_popover_fallback_without_native_api(admin_page, base_url):
    """Wave 3: without the Popover API, triggers emulate open/Escape/focus-return."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("""() => {
      delete HTMLElement.prototype.showPopover;
      delete HTMLElement.prototype.togglePopover;
      delete HTMLElement.prototype.hidePopover;
      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.id = 'fallback-trigger';
      trigger.textContent = 'Open fallback dialog';
      trigger.setAttribute('popovertarget', 'fallback-popover');
      const popover = document.createElement('div');
      popover.id = 'fallback-popover';
      popover.setAttribute('popover', '');
      popover.innerHTML = '<button type=\"button\" id=\"fallback-close\">Close</button>';
      document.body.append(trigger, popover);
    }""")
    popover = admin_page.locator("#fallback-popover")
    trigger = admin_page.locator("#fallback-trigger")
    assert popover.evaluate("element => getComputedStyle(element).display") == "none"
    trigger.click()
    expect(popover).to_be_visible()
    expect(admin_page.locator("#fallback-close")).to_be_focused()
    admin_page.keyboard.press("Escape")
    assert popover.evaluate("element => getComputedStyle(element).display") == "none"
    expect(trigger).to_be_focused()
    assert_no_console_errors(errors)


def test_related_policy_button_stages_hidden_value(admin_page, base_url):
    """Wave 4: data-set-related-policy stages the hidden input (CSP-safe)."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("""() => {
      const form = document.createElement('form');
      form.id = 'stage-form';
      form.addEventListener('submit', (event) => event.preventDefault());
      const hidden = document.createElement('input');
      hidden.type = 'hidden';
      hidden.name = 'related_policy_id';
      hidden.value = '';
      hidden.setAttribute('form', 'stage-form');
      const button = document.createElement('button');
      button.type = 'submit';
      button.setAttribute('form', 'stage-form');
      button.setAttribute('data-set-related-policy', '4242');
      button.textContent = 'Stage';
      document.body.append(form, hidden, button);
    }""")
    admin_page.locator("button[data-set-related-policy]").click()
    expect(admin_page.locator('input[name="related_policy_id"]')).to_have_value("4242")
    assert_no_console_errors(errors)


def test_document_queue_tracks_running_waiting_and_cancelled_uploads(
    admin_page, base_url, e2e_env, tmp_path
):
    import hashlib

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from support.seed import LOCAL_ADMIN_EMAIL

    from core.application.artifact_storage_fs import FileSystemArtifactStore
    from core.application.extraction_jobs import ExtractionJobService
    from core.audit import AuditActor
    from core.database import AppUser, Job

    engine = create_engine(e2e_env["database_url"])
    job_ids = []
    with Session(engine) as session:
        user = session.query(AppUser).filter_by(email=LOCAL_ADMIN_EMAIL).one()
        service = ExtractionJobService(
            session,
            FileSystemArtifactStore(str(e2e_env["artifact_dir"])),
            actor=AuditActor(user_id=user.id, email=user.email, role=user.role),
        )
        for index, name in enumerate(
            ["Fleet-policy.pdf", "Renewal-policy.pdf", "Vehicle-schedule.pdf"]
        ):
            pdf = blank_pdf(pages=index + 1)
            job = service.create_process_pdf_job(
                content=pdf,
                filename=name,
                content_type="application/pdf",
                sha256=hashlib.sha256(pdf).hexdigest(),
                idempotency_key=f"queue-display-{index}",
            )
            job_ids.append(str(job.snapshot.job_id))
        session.query(Job).filter_by(job_uuid=job_ids[0]).one().status = "running"
        session.commit()
    errors = attach_console_collector(admin_page)
    try:
        admin_page.goto(f"{base_url}/policies/process")
        queue = admin_page.locator("#process-policies-queue")
        running = queue.locator(".process-job-row", has_text="Fleet-policy.pdf")
        waiting = queue.locator(".process-job-row", has_text="Renewal-policy.pdf")
        expect(queue.locator(".process-job-row").first).to_contain_text("Fleet-policy.pdf")
        expect(running).to_contain_text("Reading policy")
        expect(waiting).to_contain_text("Upload received")
        expect(waiting.locator("progress")).to_have_count(0)
        expect(queue.locator(".process-queue-count")).to_contain_text("2 queued")
        for width in (1365, 540):
            admin_page.set_viewport_size({"width": width, "height": 900})
            close_nav = admin_page.get_by_role("button", name="Close", exact=True)
            if width == 540 and close_nav.is_visible():
                close_nav.click()
            queue.scroll_into_view_if_needed()
            assert admin_page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            admin_page.screenshot(
                path=str(tmp_path / f"document-queue-{width}.png"), animations="disabled"
            )
        with Session(engine) as session:
            session.query(Job).filter_by(job_uuid=job_ids[2]).one().status = "running"
            session.commit()
        expect(queue.locator(".process-queue-count")).to_contain_text(
            "2 processing", timeout=10_000
        )
        expect(queue.locator(".process-queue-count")).to_contain_text("1 queued")
        waiting.get_by_role("button", name="Cancel", exact=True).click()
        expect(waiting).to_contain_text("Cancelled")
        expect(queue.locator(".process-queue-count")).to_contain_text("0 queued")
        assert_no_console_errors(errors)
    finally:
        with Session(engine) as session:
            for job in session.query(Job).filter(Job.job_uuid.in_(job_ids)):
                job.status = "cancelled"
                job.error_code = "discarded_by_user"
            session.commit()
        engine.dispose()


def test_cancel_actions_render_red_in_their_real_containers(admin_page, base_url):
    """Page stylesheets load after components.css; the red must still win."""
    admin_page.goto(f"{base_url}/dashboard")
    colors = admin_page.evaluate("""() => {
      const signal = getComputedStyle(document.documentElement).getPropertyValue('--signal').trim();
      const probe = document.createElement('span');
      probe.style.color = signal;
      document.body.append(probe);
      const red = getComputedStyle(probe).color;
      const host = document.createElement('div');
      host.innerHTML = `
        <div class="process-queue-row-actions"><form><button class="row-action is-danger" id="d-queue">Cancel</button></form></div>
        <div class="ledger-group-head"><button class="ledger-button-link is-danger" id="d-export">Cancel</button></div>
        <div class="process-upload"><button class="quiet-button is-danger" id="d-upload">Cancel upload</button></div>
        <div class="ledger-line"><a class="ledger-action is-danger" id="d-ledger" href="#">Cancel policy</a></div>
        <div class="ledger-preview-actions"><a class="primary-button is-danger" id="d-preview" href="#">Cancel policy</a></div>
        <div class="admin-card-footer bitrix-apply"><button class="admin-button is-danger-solid" id="d-bitrix">Cancel 3 policies</button></div>`;
      document.getElementById('main-content').append(host);
      const color = (id, prop) => getComputedStyle(document.getElementById(id))[prop];
      return {
        red,
        queue: color('d-queue', 'color'),
        export: color('d-export', 'color'),
        upload: color('d-upload', 'color'),
        ledger: color('d-ledger', 'color'),
        preview: color('d-preview', 'backgroundColor'),
        bitrix: color('d-bitrix', 'backgroundColor'),
      };
    }""")
    red = colors.pop("red")
    assert colors == dict.fromkeys(colors, red)


def test_bitrix_cancel_button_counts_the_reasons_picked(admin_page, base_url):
    """The count follows the reason selects: ready rows plus rows given a reason."""
    admin_page.goto(f"{base_url}/dashboard")
    admin_page.evaluate("""() => {
      const host = document.createElement('div');
      host.innerHTML = `<form data-bitrix-cancel-form>
        <select name="row_reason" id="r1"><option value="">Skip for now</option><option value="non_payment">Non-payment</option></select>
        <select name="row_reason" id="r2"><option value="">Skip for now</option><option value="non_payment">Non-payment</option></select>
        <button type="submit" data-cancel-count data-ready="1">Cancel 1 policy</button>
      </form>`;
      document.getElementById('main-content').append(host);
    }""")
    button = admin_page.locator("[data-cancel-count]")
    admin_page.select_option("#r1", "non_payment")
    expect(button).to_have_text("Cancel 2 policies")
    admin_page.select_option("#r2", "non_payment")
    expect(button).to_have_text("Cancel 3 policies")
    admin_page.select_option("#r1", "")
    admin_page.select_option("#r2", "")
    expect(button).to_have_text("Cancel 1 policy")
    admin_page.evaluate("document.querySelector('[data-cancel-count]').dataset.ready = '0'")
    admin_page.select_option("#r1", "")
    expect(button).to_have_text("Cancel 0 policies")
    expect(button).to_be_disabled()


def test_auto_coverage_copy_keeps_vehicle_assignment_explicit(admin_page, base_url, e2e_env):
    from sqlalchemy import create_engine

    from core.application.artifact_storage_fs import FileSystemArtifactStore
    from tests.test_extraction_jobs import (
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )

    engine = create_engine(e2e_env["database_url"])
    store = FileSystemArtifactStore(str(e2e_env["artifact_dir"]))
    job_id, _ = _seed_user_and_job(engine, store, idempotency_key="e2e-vehicle-coverage")
    payload = _saveable_payload(policy_number="SYN-AUTO-REVIEW")
    payload["classification"]["document_type"] = "memorandum"
    payload["policy"].update(policy_type="commercial_auto", document_type="memorandum")
    vins = ["1" * 17, "2" * 17]
    payload["vehicles"] = [{"vin": v, "year": 2024, "model": "Test", "make": "Demo"} for v in vins]
    payload["coverages"] = [
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limit_structure": "deductible_only",
            "limits": {},
            "deductible": 1000,
        }
    ]
    _execute_with_payload(engine, store, job_id, payload)
    engine.dispose()
    page = admin_page
    page.goto(f"{base_url}/policies/process/jobs/{job_id}/review")
    first = page.locator('[name="coverages.0.vehicle_vin"]')
    expect(first).to_have_value("")
    first.select_option(vins[0])
    page.get_by_role("button", name="Copy to another vehicle").click()
    second = page.locator('[name="coverages.1.vehicle_vin"]')
    expect(second).to_have_value("")
    expect(page.locator('[name="coverages.1.deductible"]')).to_have_value("1000")
    second.select_option(vins[1])
    # Selecting a vehicle can already have started a previous draft request.
    with page.expect_response(
        lambda r: r.url.endswith("/review/draft") and "2500" in (r.request.post_data or "")
    ) as pending:
        page.locator('[name="coverages.1.deductible"]').fill("2500")
    assert pending.value.status == 200
    page.reload()
    expect(first).to_have_value(vins[0])
    expect(second).to_have_value(vins[1])
    expect(page.locator('[name="coverages.1.deductible"]')).to_have_value("2500")


def test_laptop_upload_containment_and_batch_guard(admin_page, base_url):
    page = admin_page
    page.set_viewport_size({"width": 1024, "height": 768})
    page.goto(f"{base_url}/policies/process")
    expect(page.locator(".rail-collapse-toggle")).to_be_visible()
    card = page.locator("#process-policies-upload")
    start = card.get_by_role("button", name="Start Extraction")
    expect(start).to_be_visible()
    for opened in (False, True):
        if opened:
            card.locator("summary").click()
        assert card.evaluate("""card => {
            const form = card.querySelector("form");
            const rect = card.getBoundingClientRect();
            const queue = document.querySelector("#process-policies-queue").getBoundingClientRect();
            return form.scrollWidth <= form.clientWidth &&
                [...form.querySelectorAll(".upload-dropzone, input[type=file], details, summary, select, button[type=submit]")]
                .filter(el => el.getClientRects().length).every(el => {
                    const r = el.getBoundingClientRect();
                    return r.left >= rect.left && r.right <= rect.right &&
                        (r.right <= queue.left || r.bottom <= queue.top);
                });
        }""")
    card.locator("summary").click()
    expect(start).to_be_disabled()
    picker = card.locator("[data-upload-input]")
    pdf = blank_pdf()
    files = [
        {"name": f"Policy-{n:02}.pdf", "mimeType": "application/pdf", "buffer": pdf}
        for n in range(1, 12)
    ]
    picker.set_input_files(files)
    expect(card.locator("[data-upload-summary]")).to_contain_text(
        "11 files selected. Remove 1 to start (max 10)."
    )
    expect(start).to_be_disabled()
    card.locator("[data-upload-remove]").first.click()
    expect(start).to_be_enabled()
    picker.set_input_files(
        [files[0], {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"notes"}]
    )
    expect(card.locator("li").last).to_contain_text("Not a PDF")
    expect(start).to_be_disabled()
    picker.evaluate("""input => {
        const transfer = new DataTransfer();
        const size = Number(input.form.dataset.uploadMaxBytes) + 1;
        transfer.items.add(new File([new Uint8Array(size)], 'large.pdf', {type: 'application/pdf'}));
        input.files = transfer.files;
        input.dispatchEvent(new Event('change', {bubbles: true}));
    }""")
    expect(card.locator("li")).to_contain_text("Exceeds")
    expect(start).to_be_disabled()
    card.locator("[data-upload-clear]").click()
    expect(start).to_be_disabled()


@pytest.fixture
def existing_policy_review(e2e_env, base_url, request):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from core.application.artifact_storage_fs import FileSystemArtifactStore
    from core.application.policy_review import PolicyReviewService
    from tests.test_extraction_jobs import (
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )

    engine = create_engine(e2e_env["database_url"])
    store = FileSystemArtifactStore(str(e2e_env["artifact_dir"]))
    job_id, _ = _seed_user_and_job(engine, store, idempotency_key=request.node.name)
    number = f"SYN-{job_id[:8]}"
    payload = _saveable_payload(policy_number=number)
    payload["coverages"] = []
    payload["vehicles"] = [
        {
            "vin": "1HGCM82633A004352",
            "make": "Demo",
            "model": "Test",
            "year": 2022,
            "vehicle_type": "Pickup",
        }
    ]
    if getattr(request, "param", None) in {"gl", "gl_classes"}:
        payload["classification"]["policy_type"] = "general_liability"
        payload["vehicles"] = []
        payload["coverages"] = [
            {
                "coverage_code": "GL_OCCURRENCE",
                "limits": {"per_occurrence": 1000000, "deductible": 500},
            },
            {"coverage_code": "GL_AGGREGATE", "limits": {"aggregate": 2000000}},
        ]
        payload["product_data"] = {
            "general_liability": {
                "coverage_trigger": "claims_made",
                "retroactive_date": "01/01/2020",
            }
        }
    else:
        payload["drivers"] = [{"full_name": "Demo Driver"}]
    scenario = getattr(request, "param", None)
    if scenario == "gl_classes":
        payload["product_data"]["general_liability"]["classifications"] = [
            {"class_code": "91580", "description": "Supervisors", "exposure": "2000"},
        ]
    if scenario in {"destructive", "toggle"}:
        from tests.test_review_gate_adversarial import _pass_commercial_auto_payload

        original_vehicles = payload["vehicles"]
        payload = _pass_commercial_auto_payload(policy_number=number)
        payload["vehicles"] = original_vehicles
        if scenario == "toggle":
            payload["vehicles"].extend(
                [
                    {"vin": "1M8GDM9AXKP042788", "year": 2023, "make": "Demo", "model": "Truck"},
                    {"vin": "1G1JC5240R7252367", "year": 2024, "make": "Demo", "model": "Pickup"},
                ]
            )
        else:
            payload["drivers"] = [{"full_name": "Driver One"}, {"full_name": "Driver Two"}]
    payload["policy"]["premium"] = "7200"
    with Session(engine) as session:
        assert PolicyReviewService(session).save_reviewed(payload).success
    if scenario == "toggle":
        payload["vehicles"] = payload["vehicles"][:1]
    if scenario == "destructive":
        payload["drivers"].pop()
    if scenario == "gl_classes":
        payload["product_data"]["general_liability"].pop("classifications")
    payload["policy"]["premium"] = "8450"
    payload["policy"]["naic_number"] = "24260"
    assert "naic" not in payload["policy"]
    _execute_with_payload(engine, store, job_id, payload)
    yield engine, number, f"{base_url}/policies/process/jobs/{job_id}"
    engine.dispose()


@pytest.mark.parametrize("existing_policy_review", ["auto", "gl"], indirect=True)
def test_existing_update_accepts_unchanged_naic_on_first_save(admin_page, existing_policy_review):
    from sqlalchemy.orm import Session

    from core.database import Policy

    engine, number, path = existing_policy_review
    page = admin_page
    page.goto(f"{path}/review")
    expect(page.locator('input[name="naic_number"]')).to_have_value("24260")
    expect(page.locator("#confirm-existing-update")).to_have_count(0)
    with page.expect_response(f"{path}/save") as saved:
        page.get_by_role("button", name="Save to the Database").click()
    assert "confirm_existing_update" not in saved.value.request.post_data
    assert saved.value.status == 303
    with Session(engine) as session:
        policy = session.query(Policy).filter_by(policy_number=number).one()
        assert (policy.naic_number, policy.premium) == ("24260", "8450")
        if policy.policy_type == "general_liability":
            assert any(row.deductible == 500 for row in policy.coverages)
        else:
            assert policy.vehicles[0].vehicle_type == "Pickup"
            assert policy.drivers[0].full_name == "Demo Driver"


@pytest.mark.parametrize("existing_policy_review", ["destructive"], indirect=True)
def test_existing_update_requires_fresh_differences(admin_page, existing_policy_review):
    from sqlalchemy.orm import Session

    from core.database import Policy

    engine, number, path = existing_policy_review
    page = admin_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{path}/review")
    confirm = page.locator("#confirm-existing-update")
    save = page.locator("[data-review-save]")
    save.click()
    expect(page.locator(".update-confirmation")).to_have_class(re.compile("is-invalid"))
    assert page.locator("#main-content").evaluate("el => el.scrollWidth <= el.clientWidth")
    confirm.check()
    premium = page.locator('input[name="premium"]')
    expect(premium).to_have_value("8450")
    with page.expect_response(f"{path}/review/draft") as draft:
        premium.fill("9325")
        expect(confirm).not_to_be_checked()
    assert draft.value.status == 200
    token = page.locator('input[name="reviewed_diff_token"]')
    expect(token).to_have_value("")
    page.get_by_role("button", name="View differences").click()
    modal = page.get_by_role("dialog", name="Differences")
    expect(modal).to_contain_text("9325")
    expect(modal).not_to_contain_text("8450")
    expect(premium).to_have_value("9325")
    expect(confirm).not_to_be_checked()
    expect(token).to_have_value(re.compile(".+"))
    modal.get_by_role("button", name="Close differences").click()
    confirm.check()
    with page.expect_response(f"{path}/review/draft") as deleted:
        page.locator("[data-remove-vehicle]").first.click()
        expect(confirm).not_to_be_checked()
        expect(token).to_have_value("")
    assert deleted.value.status == 200
    page.get_by_role("button", name="View differences").click()
    expect(modal).to_contain_text("2 removed")
    expect(modal).to_contain_text("9325")
    modal.get_by_role("button", name="Close differences").click()
    confirm.check()
    with page.expect_response(f"{path}/save") as saved:
        save.click()
    assert saved.value.status == 303
    with Session(engine) as session:
        policy = session.query(Policy).filter_by(policy_number=number).one()
        assert policy.premium == "9325"
        assert not policy.vehicles


@pytest.mark.parametrize("existing_policy_review", ["toggle"], indirect=True)
def test_update_mode_refreshes_schedules_differences_and_confirmation(
    admin_page, existing_policy_review, tmp_path
):
    from sqlalchemy.orm import Session

    from core.database import Policy

    engine, number, path = existing_policy_review
    proof = Path(os.environ.get("POLICY_MERGE_PROOF_DIR", tmp_path))
    proof.mkdir(parents=True, exist_ok=True)
    page = admin_page
    errors = attach_console_collector(page)
    page.set_viewport_size({"width": 1512, "height": 1040})
    page.goto(f"{path}/review")
    full = page.get_by_role("radio", name="Full declarations sync (remove omitted)")
    merge = page.get_by_role("radio", name="Merge (keep omitted)")
    vehicles = page.locator("[data-vehicle-row]")
    confirm = page.locator("#confirm-existing-update")
    save = page.locator("[data-review-save]")
    dialog = page.get_by_role("dialog", name="Differences")
    differences = page.get_by_role("button", name="View differences")
    token = page.locator('[name="reviewed_diff_token"]')
    expect(full).to_be_checked()
    expect(save).to_have_text("Update policy & remove 2 vehicles")
    expect(vehicles).to_have_count(1)
    initial = token.input_value()
    assert initial
    confirm.check()
    with page.expect_response(f"{path}/review/draft?refresh_mode=1") as switched:
        merge.check()
    assert switched.value.status == 200
    expect(vehicles).to_have_count(3)
    expect(confirm).to_have_count(0)
    expect(save).to_have_text("Save to the Database")
    expect(page.locator(".review-diff-popover-body")).not_to_contain_text("Will be removed")
    page.reload()
    expect(merge).to_be_checked()
    expect(vehicles).to_have_count(3)
    expect(page.get_by_text("Saved draft loaded")).to_be_visible()
    merge.scroll_into_view_if_needed()
    page.screenshot(path=proof / "01-merge.png", caret="initial")
    differences.click()
    expect(dialog).to_contain_text("No schedule removals or limit reductions")
    dialog.get_by_role("button", name="Close differences").click()
    with page.expect_response(f"{path}/review/draft?refresh_mode=1") as switched:
        full.check()
    assert switched.value.status == 200
    expect(vehicles).to_have_count(1)
    expect(confirm).not_to_be_checked()
    expect(token).to_have_value(initial)
    expect(save).to_have_text("Update policy & remove 2 vehicles")
    expect(page.locator(".review-diff-popover-body")).to_contain_text("2 removed")
    expect(page.locator("#main-content")).to_be_visible()
    assert page.locator("#main-content").evaluate("el => el.scrollWidth <= el.clientWidth")
    page.screenshot(path=proof / "02-full-sync.png", caret="initial")
    differences.click()
    expect(dialog.locator("article").first).to_contain_text("Will be removed")
    expect(dialog.locator(".review-diff-item-removed")).to_have_count(2)
    page.screenshot(path=proof / "03-differences.png", caret="initial")
    dialog.get_by_role("button", name="Close differences").click()
    confirm.check()
    with page.expect_response(f"{path}/save") as saved:
        save.click()
    assert saved.value.status == 303
    with Session(engine) as session:
        policy = session.query(Policy).filter_by(policy_number=number).one()
        assert [vehicle.vin for vehicle in policy.vehicles] == ["1HGCM82633A004352"]
    assert_no_console_errors(errors)


@pytest.mark.parametrize("existing_policy_review", ["gl_classes"], indirect=True)
def test_review_gl_classification_explicit_removal(admin_page, existing_policy_review):
    from sqlalchemy.orm import Session

    from core.database import Policy

    engine, number, path = existing_policy_review
    page = admin_page
    page.goto(f"{path}/review")
    expect(page.locator('[name="gl_classes.0.class_code"]')).to_have_value("91580")
    expect(page.locator("#confirm-existing-update")).to_have_count(0)
    with page.expect_response(f"{path}/review/draft") as draft:
        page.locator("[data-remove-classification]").click()
    assert draft.value.status == 200
    page.reload()
    expect(page.locator("[data-classification-row]")).to_have_count(0)
    expect(page.locator("[data-review-save]")).to_have_text(
        "Update policy & remove 1 GL classification"
    )
    page.get_by_role("button", name="View differences").click()
    dialog = page.get_by_role("dialog", name="Differences")
    expect(dialog.locator("article").first).to_contain_text("GL classification")
    dialog.get_by_role("button", name="Close differences").click()
    page.locator("#confirm-existing-update").check()
    with page.expect_response(f"{path}/save") as saved:
        page.locator("[data-review-save]").click()
    assert saved.value.status == 303
    with Session(engine) as session:
        policy = session.query(Policy).filter_by(policy_number=number).one()
        assert (
            json.loads(policy.extraction_extras)["product_extensions"][
                "general_liability.classifications"
            ]
            == []
        )
