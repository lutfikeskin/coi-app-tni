"""HTMX 4 review autosave ordering and preservation regressions."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e


@pytest.fixture(autouse=True)
def clean_review_draft(admin_page, e2e_env, e2e_seed):
    """Keep new autosave scenarios from changing the shared legacy-review baseline."""
    yield
    admin_page.close()
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from core.application.artifact_storage_fs import FileSystemArtifactStore
    from core.application.extraction_jobs import ExtractionJobService

    engine = create_engine(e2e_env["database_url"])
    store = FileSystemArtifactStore(str(e2e_env["artifact_dir"]))
    with Session(engine) as session:
        ExtractionJobService(session, store).discard_review_draft(e2e_seed.review_job_uuid)
        session.commit()
    engine.dispose()
    # Runtime deletion is asynchronous; finish deletion of this test job's
    # synthetic drafts so the next test can start at its original version.
    draft_dir = e2e_env["artifact_dir"] / "extractions" / e2e_seed.review_job_uuid
    for draft in draft_dir.glob("review_draft_v*.json"):
        if re.fullmatch(r"review_draft_v\d+\.json", draft.name):
            store.delete(draft.relative_to(e2e_env["artifact_dir"]).as_posix())


def _review_url(base_url, seed) -> str:
    return f"{base_url}/policies/process/jobs/{seed.review_job_uuid}/review"


def test_delayed_autosave_keeps_newer_unfocused_field_version_caret_and_pdf(
    admin_page, base_url, e2e_seed, tmp_path
):
    admin_page.goto(_review_url(base_url, e2e_seed))
    form = admin_page.locator("#process-policies-review-form")
    first = form.locator('input[name="insured_name"]')
    second = form.locator('input[name="carrier_name"]')
    expect(second).to_be_visible()
    admin_page.evaluate(
        "document.querySelector('#review-pdf-viewer iframe').dataset.identity = 'htmx4-proof'"
    )
    initial_token = form.locator('input[name="expected_state_token"]').input_value()
    requests: list[dict[str, str]] = []
    held = []

    def intercept(route):
        requests.append(dict(parse_qsl(route.request.post_data or "", keep_blank_values=True)))
        if len(requests) == 1:
            held.append(route)
        else:
            route.continue_()

    admin_page.route(re.compile(r".*/review/draft$"), intercept)
    first.fill("Delayed first value")
    first.press("Tab")
    admin_page.wait_for_timeout(800)
    assert len(held) == 1

    second.fill("Newer carrier value")
    second.evaluate("element => element.setSelectionRange(5, 5)")
    first.focus()  # the newer field is deliberately unfocused when response one swaps
    pending_route = held.pop()
    response = pending_route.fetch()
    pending_route.fulfill(response=response)

    admin_page.wait_for_timeout(1_500)
    assert len(requests) > 1
    expect(admin_page.locator('input[name="insured_name"]')).to_have_value("Delayed first value")
    expect(admin_page.locator('input[name="carrier_name"]')).to_have_value("Newer carrier value")
    assert requests[0]["expected_state_token"] == initial_token
    assert requests[1]["expected_state_token"] != initial_token
    assert "expected_draft_version" not in requests[1]
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)
    assert (
        admin_page.locator("#review-pdf-viewer iframe").get_attribute("data-identity")
        == "htmx4-proof"
    )

    second.focus()
    second.evaluate("element => element.setSelectionRange(5, 5)")
    with admin_page.expect_response(re.compile(r".*/review/draft$"), timeout=10_000):
        second.press_sequentially("X", delay=20)
    # Locator assertions poll without evaluating a string, which the app's CSP
    # (no 'unsafe-eval') can reject.
    expect(admin_page.locator("#process-policies-review-form")).not_to_have_class(
        re.compile(r"\bhtmx-request\b")
    )
    assert second.evaluate("element => element.selectionStart") == 6
    admin_page.screenshot(path=str(tmp_path / "htmx4-review.png"), full_page=True)
    assert (
        admin_page.locator("#review-pdf-viewer iframe").get_attribute("data-identity")
        == "htmx4-proof"
    )


def test_server_422_preserves_current_values_without_retry_loop(admin_page, base_url, e2e_seed):
    admin_page.goto(_review_url(base_url, e2e_seed))
    field = admin_page.locator('input[name="insured_name"]')
    attempts = 0

    def return_real_validation(route):
        nonlocal attempts
        attempts += 1
        pairs = parse_qsl(route.request.post_data or "", keep_blank_values=True)
        forced = [*pairs, ("unexpected_autosave_field", "rejected")]
        response = route.fetch(post_data=urlencode(forced))
        assert response.status == 422
        route.fulfill(response=response)

    admin_page.route(re.compile(r".*/review/draft$"), return_real_validation)
    field.fill("Value retained after validation")
    field.press("Tab")
    expect(admin_page.get_by_text("One or more review fields are not editable.")).to_be_visible(
        timeout=10_000
    )
    expect(admin_page.locator('input[name="insured_name"]')).to_have_value(
        "Value retained after validation"
    )
    admin_page.wait_for_timeout(2_000)
    assert attempts == 1


def test_csrf_rejection_preserves_review_and_dirty_state(admin_page, base_url, e2e_seed):
    admin_page.goto(_review_url(base_url, e2e_seed))

    def reject_csrf(route):
        pairs = parse_qsl(route.request.post_data or "", keep_blank_values=True)
        pairs = [(key, "invalid" if key == "_csrf" else value) for key, value in pairs]
        headers = {**route.request.headers, "x-csrf-token": "invalid"}
        response = route.fetch(headers=headers, post_data=urlencode(pairs))
        assert response.status == 403
        route.fulfill(response=response)

    admin_page.route("**/review/draft", reject_csrf)
    field = admin_page.locator('input[name="insured_name"]')
    field.fill("Unsaved after CSRF rejection")
    field.press("Tab")
    expect(admin_page.locator(".global-errors")).not_to_be_empty()
    expect(field).to_have_value("Unsaved after CSRF rejection")
    prompts = []
    admin_page.on("dialog", lambda dialog: (prompts.append(dialog.message), dialog.dismiss()))
    admin_page.locator('a[aria-label="Database"]:visible').first.click()
    expect(admin_page).to_have_url(_review_url(base_url, e2e_seed))
    assert prompts


def test_unrelated_htmx_swap_does_not_clear_dirty_review_baseline(admin_page, base_url, e2e_seed):
    admin_page.goto(_review_url(base_url, e2e_seed))
    field = admin_page.locator('input[name="insured_name"]')
    original = field.input_value()
    edited = f"{original} dirty proof"
    autosaves = 0

    def abort_autosave(route):
        nonlocal autosaves
        autosaves += 1
        route.abort()

    admin_page.route(re.compile(r".*/review/draft$"), abort_autosave)
    field.fill(edited)
    admin_page.evaluate(
        """() => {
          const target = document.createElement('div');
          target.id = 'unrelated-swap-target';
          document.body.append(target);
          return htmx.ajax('GET', '/coi/create/search?query=no-match', {
            source: target, target, swap: 'innerHTML'
          });
        }"""
    )
    expect(admin_page.locator("#unrelated-swap-target")).not_to_be_empty()

    prompts: list[str] = []

    def dismiss(dialog):
        prompts.append(dialog.message)
        dialog.dismiss()

    admin_page.on("dialog", dismiss)
    admin_page.locator('a[aria-label="Database"]:visible').first.click()
    expect(admin_page).to_have_url(_review_url(base_url, e2e_seed))
    expect(field).to_have_value(edited)
    assert prompts, "unrelated swap incorrectly cleared the real dirty baseline"
    assert autosaves <= 1


def test_final_save_waits_for_inflight_autosave_before_native_submit(
    admin_page, base_url, e2e_seed
):
    admin_page.goto(_review_url(base_url, e2e_seed))
    held = []
    final_saves = []

    def hold_first_draft(route):
        if not held:
            held.append(route)
        else:
            route.continue_()

    admin_page.route(re.compile(r".*/review/draft$"), hold_first_draft)
    admin_page.route(
        re.compile(r".*/jobs/[^/]+/save$"),
        lambda route: (final_saves.append(route.request.post_data or ""), route.abort()),
    )
    field = admin_page.locator('input[name="insured_name"]')
    field.fill("Final save coordination proof")
    field.press("Tab")
    admin_page.wait_for_timeout(800)
    assert len(held) == 1

    admin_page.get_by_role("button", name="Save to the Database", exact=True).click()
    admin_page.get_by_role("button", name="Save to the Database", exact=True).click()
    admin_page.wait_for_timeout(300)
    assert not final_saves, "final save raced ahead of the active draft request"

    pending = held.pop()
    pending.fulfill(response=pending.fetch())
    admin_page.wait_for_timeout(1_000)
    assert len(final_saves) == 1
    assert "Final+save+coordination+proof" in final_saves[0]


def test_discard_draft_waits_for_inflight_autosave(admin_page, base_url, e2e_seed):
    admin_page.goto(_review_url(base_url, e2e_seed))
    field = admin_page.locator('input[name="insured_name"]')
    field.fill("Draft needed for discard coordination")
    field.press("Tab")
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible(timeout=10_000)
    discard = admin_page.get_by_role("button", name="Discard draft", exact=True)
    expect(discard).to_be_visible()

    held = []
    discard_requests = []

    def hold_draft(route):
        held.append(route)

    def observe_discard(route):
        discard_requests.append(route.request.url)
        route.continue_()

    admin_page.route(re.compile(r".*/review/draft$"), hold_draft)
    admin_page.route(re.compile(r".*/review/draft/discard$"), observe_discard)
    field.fill("Newer value pending before discard")
    field.press("Tab")
    admin_page.wait_for_timeout(800)
    assert len(held) == 1

    discard.click()
    admin_page.wait_for_timeout(300)
    assert not discard_requests, "discard raced ahead of the active draft request"
    pending = held.pop()
    pending.fulfill(response=pending.fetch())
    expect(discard).to_be_hidden(timeout=10_000)
    assert len(discard_requests) == 1
    expect(admin_page.locator('input[name="insured_name"]')).to_have_value("Ada Lovelace")


def test_unchecked_save_only_requirement_allows_autosave_but_blocks_final_save(
    admin_page, base_url, e2e_seed
):
    admin_page.goto(_review_url(base_url, e2e_seed))
    admin_page.locator("#process-policies-review-form").evaluate(
        """form => {
          const confirmation = document.createElement('input');
          confirmation.type = 'checkbox';
          confirmation.name = 'confirm_existing_update';
          confirmation.required = true;
          confirmation.setAttribute('data-review-save-only', '');
          confirmation.id = 'synthetic-save-confirmation';
          form.append(confirmation);
        }"""
    )
    final_saves = []
    admin_page.route(
        re.compile(r".*/jobs/[^/]+/save$"),
        lambda route: (final_saves.append(route.request.url), route.abort()),
    )

    field = admin_page.locator('input[name="carrier_name"]')
    with admin_page.expect_response(re.compile(r".*/review/draft$"), timeout=10_000) as saved:
        field.fill("Autosave ignores final confirmation")
        field.press("Tab")
    assert saved.value.status == 200
    expect(field).to_have_value("Autosave ignores final confirmation")

    # The original save-only controls survive autosave.
    expect(admin_page.locator("#synthetic-save-confirmation")).to_have_count(1)
    admin_page.get_by_role("button", name="Save to the Database", exact=True).click()
    admin_page.wait_for_timeout(500)
    assert not final_saves
    confirmation = admin_page.locator("#synthetic-save-confirmation")
    assert confirmation.evaluate("element => element.validity.valueMissing") is True


def test_two_tab_stale_discard_returns_409_shows_warning_and_keeps_newer_draft(
    admin_page, base_url, e2e_seed
):
    url = _review_url(base_url, e2e_seed)
    admin_page.goto(url)

    # Tab 1 creates draft v1.
    field_1 = admin_page.locator('input[name="insured_name"]')
    with admin_page.expect_response(re.compile(r".*/review/draft$"), timeout=10_000) as resp_1:
        field_1.fill("Synthetic First Edit")
        field_1.press("Tab")
    assert resp_1.value.status == 200
    token = '#process-policies-review-form input[name="expected_state_token"]'
    expect(admin_page.get_by_text("Draft saved.")).to_be_visible()
    first_token = admin_page.locator(token).input_value()
    discard_1 = admin_page.locator("[data-review-draft-discard]")
    expect(discard_1).to_be_visible()

    # Tab 2 opens the same review and advances the draft to v2.
    tab_2 = admin_page.context.new_page()
    try:
        tab_2.goto(url)
        expect(tab_2.locator(token)).to_have_value(first_token)
        field_2 = tab_2.locator('input[name="insured_name"]')
        with tab_2.expect_response(re.compile(r".*/review/draft$"), timeout=10_000) as resp_2:
            field_2.fill("Synthetic Second Edit")
            field_2.press("Tab")
        assert resp_2.value.status == 200
        expect(tab_2.locator(token)).not_to_have_value(first_token)
        second_token = tab_2.locator(token).input_value()

        # Tab 1 still holds stale v1 and clicks "Discard draft".
        with admin_page.expect_response(
            re.compile(r".*/review/draft/discard$"), timeout=10_000
        ) as discard_resp:
            discard_1.click()
        assert discard_resp.value.status == 409

        notice = admin_page.locator("#process-policies-draft-notice")
        expect(notice).to_be_visible(timeout=10_000)
        expect(notice).to_contain_text(
            "The latest saved draft is now shown. Review it before discarding."
        )
        expect(admin_page.locator(token)).to_have_value(second_token)
        expect(admin_page.locator('input[name="insured_name"]')).to_have_value(
            "Synthetic Second Edit"
        )

        # Reloading Tab 2 confirms the newer draft was never lost.
        tab_2.reload()
        expect(tab_2.locator(token)).to_have_value(second_token)
        expect(tab_2.locator('input[name="insured_name"]')).to_have_value("Synthetic Second Edit")
    finally:
        tab_2.close()


def test_two_tabs_conflict_preserves_local_edits_until_explicit_reload(
    admin_page, base_url, e2e_seed, tmp_path
):
    page = admin_page
    url = _review_url(base_url, e2e_seed)
    draft = re.compile(r"/review/draft$")
    page.goto(url)
    form = page.locator("#process-policies-review-form")
    token = form.locator('input[name="expected_state_token"]')
    with page.expect_response(draft) as first:
        form.locator('[name="insured_name"]').fill("Synthetic original")
    assert first.value.status == 200
    expect(page.get_by_text("Draft saved.")).to_be_visible()
    original_token = token.input_value()
    other = page.context.new_page()
    try:
        other.goto(url)
        with other.expect_response(draft) as latest:
            other.locator('input[name="insured_name"]').fill("Synthetic newer edit")
        assert latest.value.status == 200
        local = form.locator('[name="business_name"]')
        with page.expect_response(draft) as conflict:
            local.fill("Unsaved local edit")
        assert conflict.value.status == 409
        notice = page.locator("#process-policies-draft-notice")
        expect(notice).to_contain_text("Your edits are still on this page")
        expect(local).to_have_value("Unsaved local edit")
        expect(token).to_have_value(original_token)
        expect(form.locator("[data-review-draft-discard]")).to_be_disabled()
        expect(page.get_by_role("button", name="Save to the Database", exact=True)).to_be_disabled()
        expect(page.get_by_role("button", name="Remove entire review")).to_be_disabled()
        page.screenshot(path=str(tmp_path / "review-conflict.png"))
        posts = []
        page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
        local.press("Tab")
        local.fill("Still local")
        local.press("Enter")
        page.wait_for_timeout(1100)
        assert not posts
        other.reload()
        expect(other.locator('input[name="insured_name"]')).to_have_value("Synthetic newer edit")
        page.on("dialog", lambda dialog: dialog.accept())
        notice.get_by_role("link", name="Open latest review").click()
        expect(page.locator('input[name="insured_name"]')).to_have_value("Synthetic newer edit")
        expect(form.locator("[data-review-draft-discard]")).to_be_enabled()
    finally:
        other.close()
