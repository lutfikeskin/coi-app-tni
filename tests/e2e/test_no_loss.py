"""Letter pages in the browser: No Loss toggles, and preview on request."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect
from sqlalchemy import create_engine
from support.assertions import (
    assert_no_console_errors,
    assert_no_csrf_json_error,
    attach_console_collector,
)

from core.database import DocumentIssuance, LetterPreview
from core.platform.unit_of_work import UnitOfWork

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize(
    ("path", "panel_id", "kind"),
    (
        ("/no-loss/create", "#create-no-loss-preview-panel", "no_loss"),
        ("/cancellation/create", "#create-cancellation-preview-panel", "cancellation"),
    ),
)
def test_letter_page_previews_only_when_asked(
    admin_page, base_url, e2e_seed, e2e_env, path, panel_id, kind
):
    """Opening the page writes nothing; Preview posts the form with its token."""
    page = admin_page
    errors = attach_console_collector(page)
    engine = create_engine(e2e_env["database_url"])

    def previews() -> int:
        with UnitOfWork(engine) as uow:
            return uow.session.query(LetterPreview).filter_by(kind=kind).count()

    before = previews()
    preview_posts: list[str] = []
    page.on(
        "request",
        lambda request: (
            preview_posts.append(request.url) if request.url.endswith(f"{path}/preview") else None
        ),
    )
    page.goto(f"{base_url}{path}?policy_id={e2e_seed.policy_id}")
    panel = page.locator(panel_id)
    expect(panel.get_by_text("choose Preview")).to_be_visible()
    expect(panel.locator("iframe")).to_have_count(0)
    page.wait_for_load_state("networkidle")
    assert preview_posts == []
    assert previews() == before

    with page.expect_response(lambda response: response.url.endswith(f"{path}/preview")) as done:
        panel.get_by_role("button", name="Preview", exact=True).click()
    assert done.value.status == 200
    expect(panel.locator("iframe")).to_have_count(1)
    expect(panel.get_by_role("link", name="Download PDF")).to_be_visible()
    expect(panel.get_by_role("button", name="Preview", exact=True)).to_have_count(0)
    # At least the requested preview; an edit-triggered re-preview may add one.
    assert previews() >= before + 1

    if kind == "no_loss":
        # The same-origin link downloads and issues the letter. (A cancellation
        # download would also move the shared seed policy to Pending.)
        link = panel.get_by_role("link", name="Download PDF")
        # The preview the link names: an edit-triggered re-preview may have
        # stored a newer row by the time the download finishes.
        preview_uuid = link.get_attribute("href").split("/")[-2]  # .../artifact/<uuid>/download
        with page.expect_download() as download:
            link.click()
        assert download.value.path().read_bytes().startswith(b"%PDF")
        with UnitOfWork(engine) as uow:
            row = (
                uow.session.query(LetterPreview)
                .filter_by(kind=kind, preview_uuid=preview_uuid)
                .one_or_none()
            )
            assert row is not None and row.issued_at is not None
            assert (
                uow.session.query(DocumentIssuance)
                .filter_by(correlation_id=row.correlation_id)
                .count()
                == 1
            )
    engine.dispose()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(page)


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


@pytest.mark.parametrize("path", ("/cancellation/create", "/no-loss/create"))
def test_letter_forms_leave_missing_policy_fields_blank_not_none(
    admin_page, base_url, e2e_seed, path
):
    """CA-10 (B02): null address/NAIC fields must never render literal 'None'."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}{path}?policy_id={e2e_seed.cancellation_policy_id}")
    for name in (
        "insured_state_code",
        "insured_address",
        "insured_zip",
        "insured_city",
        "naic_number",
    ):
        value = admin_page.locator(f'input[name="{name}"]').input_value()
        assert value != "None", f"{path} rendered literal 'None' in {name}"
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
