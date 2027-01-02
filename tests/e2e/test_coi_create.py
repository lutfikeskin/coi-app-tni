"""PC-05 / FC-04 Create COI browser coverage (includes CSRF origin regression)."""

from __future__ import annotations

import re
import zipfile
from datetime import timedelta
from io import BytesIO
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect
from pypdf import PdfReader
from sqlalchemy import create_engine
from support.assertions import (
    assert_no_console_errors,
    assert_no_csrf_json_error,
    assert_no_forbidden_markers,
    attach_console_collector,
)
from support.seed import POLICY_NUMBER

from core import business_time
from core.database import AdditionalInterest, CoiHolder, Coverage, Policy
from core.platform.unit_of_work import UnitOfWork
from tests.baseline_fixtures import seed_policy_master_term_and_baseline

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def coi_switching_data(e2e_env):
    engine = create_engine(e2e_env["database_url"])
    policy_ids = []
    with UnitOfWork(engine) as uow:
        for suffix in ("A", "B"):
            policy = Policy(
                policy_number=f"SWITCH-{suffix}",
                insured_name=f"Switch Insured {suffix}",
                policy_type="commercial_auto",
                status="active",
                carrier_name="Example Mutual",
                customer_id=e2e_env["seed"].customer_id,
                insured_address="1 Example Way",
                insured_city="Austin",
                insured_state_code="TX",
                insured_zip="78701",
                effective_date=business_time.today(),
                expiration_date=business_time.today() + timedelta(days=365),
            )
            policy.coverages.append(
                Coverage(coverage_code="AUTO_LIAB_CSL", combined_single_limit=1000000)
            )
            uow.session.add(policy)
            uow.session.flush()
            seed_policy_master_term_and_baseline(uow.session, policy)
            policy_ids.append(policy.id)
        for suffix in ("A", "B", "C"):
            name = f"Switch Holder {suffix}"
            uow.session.add(
                CoiHolder(
                    name=name,
                    name_key=name.casefold(),
                    tenant_id=1,
                    address="2 Example Way",
                    city="Austin",
                    state="TX",
                    zip="78701",
                )
            )
        uow.commit()
    yield engine, policy_ids
    engine.dispose()


def _pdf_text(content):
    return " ".join(
        " ".join(page.extract_text() for page in PdfReader(BytesIO(content)).pages).split()
    )


def _check_preview(page, action, insured, holder):
    with page.expect_response(
        lambda response: response.url.endswith("/coi/create/preview")
    ) as pending:
        action()
    response = pending.value
    assert response.status == 200, response.text()
    viewer = page.locator("#create-coi-preview-panel iframe")
    expect(viewer).to_be_visible()
    src = viewer.get_attribute("src")
    pdf = page.request.get(src.split("#")[0])
    assert pdf.ok
    text = _pdf_text(pdf.body())
    assert insured in text
    assert holder in text
    for other in ("Switch Holder A", "Switch Holder B", "Switch Holder C"):
        if other != holder:
            assert other not in text
    return src, pdf.body()


def _holder_search_for(response, name):
    parsed = urlparse(response.url)
    query = parse_qs(parsed.query).get("query", [""])[0]
    return "/coi/create/holder-search" in parsed.path and name.casefold() in query.casefold()


def _choose_holder(page, name):
    holder_input = page.locator("#coi-holder-query")
    holder_input.click()
    with page.expect_response(lambda response: _holder_search_for(response, name)):
        holder_input.fill(name)
    option = page.locator("#coi-holder-options .coi-combobox-option", has_text=name)
    expect(option).to_be_visible()
    option.click()


def test_single_bulk_switching_downloads_and_records_current_holders(
    admin_page, base_url, coi_switching_data
):
    engine, (policy_a, policy_b) = coi_switching_data
    page = admin_page
    page.goto(f"{base_url}/coi/create?policy_id={policy_a}")
    edit = page.get_by_role("button", name="Edit holder in library")
    expect(edit).to_have_count(0)
    first_src, first_pdf = _check_preview(
        page, lambda: _choose_holder(page, "Switch Holder A"), "Switch Insured A", "Switch Holder A"
    )
    _check_preview(
        page, lambda: _choose_holder(page, "Switch Holder B"), "Switch Insured A", "Switch Holder B"
    )
    expect(edit).to_have_attribute("title", "Edit holder in library")
    edit.press("Enter")
    expect(page.locator("#edit-holder-name")).to_have_value("Switch Holder B")
    page.locator("#edit-holder-address").fill("3 Example Way")
    page.get_by_role("button", name="Save holder", exact=True).click()
    expect(page.locator("#coi-selected-holder")).to_contain_text("3 Example Way")
    # Another render must not change bytes behind an earlier tab's PDF URL.
    assert page.request.get(first_src.split("#")[0]).body() == first_pdf
    _check_preview(
        page,
        lambda: page.get_by_role("link", name="Bulk", exact=True).click(),
        "Switch Insured A",
        "Switch Holder B",
    )
    expect(edit).to_have_count(0)
    _check_preview(
        page, lambda: _choose_holder(page, "Switch Holder A"), "Switch Insured A", "Switch Holder B"
    )
    _check_preview(
        page,
        lambda: page.get_by_role("button", name="Remove Switch Holder B", exact=True).click(),
        "Switch Insured A",
        "Switch Holder A",
    )
    _check_preview(
        page, lambda: _choose_holder(page, "Switch Holder C"), "Switch Insured A", "Switch Holder A"
    )
    _check_preview(
        page,
        lambda: page.get_by_role("link", name="Single", exact=True).click(),
        "Switch Insured A",
        "Switch Holder A",
    )
    page.locator(".coi-clear-holders").click()
    expect(page.locator("#coi-selected-holder")).to_have_count(0)
    expect(edit).to_have_count(0)
    expect(page.locator("#create-coi-preview-panel iframe")).to_have_count(0)
    _check_preview(
        page, lambda: _choose_holder(page, "Switch Holder C"), "Switch Insured A", "Switch Holder C"
    )
    _check_preview(
        page,
        lambda: page.locator("#insured-name").fill("Edited Insured Example"),
        "Edited Insured Example",
        "Switch Holder C",
    )
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AdditionalInterest).filter_by(policy_id=policy_a).count() == 0
    with page.expect_download(lambda item: "/coi/create/jobs/" in item.url) as download:
        page.get_by_role("button", name="Download PDF", exact=True).click()
    text = _pdf_text(download.value.path().read_bytes())
    assert "Edited Insured Example" in text and "Switch Holder C" in text
    assert "Switch Holder A" not in text and "Switch Holder B" not in text
    expect(page.locator("#insured-name")).to_have_value("Edited Insured Example")
    _check_preview(
        page,
        lambda: page.locator("#insured-name").fill("Next Insured Example"),
        "Next Insured Example",
        "Switch Holder C",
    )
    with page.expect_download(lambda item: "/coi/create/jobs/" in item.url) as download:
        page.get_by_role("button", name="Download PDF", exact=True).click()
    text = _pdf_text(download.value.path().read_bytes())
    assert "Next Insured Example" in text and "Edited Insured Example" not in text
    with UnitOfWork(engine) as uow:
        assert [
            row.name for row in uow.session.query(AdditionalInterest).filter_by(policy_id=policy_a)
        ] == ["Switch Holder C"]
    _check_preview(
        page,
        lambda: page.get_by_role("radio", name="Certificate Holder", exact=True).check(),
        "Next Insured Example",
        "Switch Holder C",
    )

    def change_policy():
        page.locator("#create-coi-query").fill("SWITCH-B")
        page.locator("#create-coi-search-results .coi-combobox-option", has_text="SWITCH-B").click()

    _check_preview(page, change_policy, "Switch Insured B", "Switch Holder C")
    _check_preview(
        page,
        lambda: page.get_by_role("link", name="Bulk", exact=True).click(),
        "Switch Insured B",
        "Switch Holder C",
    )
    page.locator(".coi-clear-holders").click()
    expect(page.locator(".coi-selected-holders li")).to_have_count(0)
    expect(page.locator("#create-coi-preview-panel iframe")).to_have_count(0)
    _check_preview(
        page, lambda: _choose_holder(page, "Switch Holder B"), "Switch Insured B", "Switch Holder B"
    )
    _check_preview(
        page, lambda: _choose_holder(page, "Switch Holder A"), "Switch Insured B", "Switch Holder B"
    )
    with page.expect_download(lambda item: "/coi/create/jobs/" in item.url) as download:
        page.get_by_role("button", name="Generate ZIP", exact=True).click()
    with zipfile.ZipFile(download.value.path()) as archive:
        texts = [_pdf_text(archive.read(name)) for name in archive.namelist()]
    assert len(texts) == 2
    assert all("Switch Insured B" in text and "Switch Holder C" not in text for text in texts)
    assert "Switch Holder B" in texts[0] and "Switch Holder A" in texts[1]
    with UnitOfWork(engine) as uow:
        assert {
            row.name for row in uow.session.query(AdditionalInterest).filter_by(policy_id=policy_b)
        } == {"Switch Holder A", "Switch Holder B"}


def test_bulk_gmail_drafts_after_zip_reuses_generated_package(
    admin_page, base_url, coi_switching_data
):
    _, (policy_a, _) = coi_switching_data
    page = admin_page
    _check_preview(
        page,
        lambda: page.goto(
            f"{base_url}/coi/create?policy_id={policy_a}"
            "&holder=Switch%20Holder%20A&holder=Switch%20Holder%20B&mode=bulk"
        ),
        "Switch Insured A",
        "Switch Holder A",
    )
    # The native ZIP post sends the description with CRLF; the HTMX draft post sends LF.
    with page.expect_download():
        page.get_by_role("button", name="Generate ZIP", exact=True).click()
    with page.expect_response(
        lambda response: response.url.endswith("/coi/create/generate")
    ) as pending:
        page.get_by_role("button", name="Gmail Drafts", exact=True).click()
    response = pending.value
    assert response.status == 200, response.text()
    assert "text/html" in response.headers["content-type"]
    expect(page.locator(".global-errors")).to_have_text("")


def test_three_policy_vehicle_selection_and_preview(admin_page, base_url, coi_switching_data):
    from tests.test_coi_sources import seed_portfolio

    engine, _ = coi_switching_data
    with UnitOfWork(engine) as uow:
        primary, _, _ = seed_portfolio(uow.session)
        policy_id = primary.id
        vehicle_id = primary.vehicles[1].id
        uow.commit()
    page = admin_page
    page.goto(f"{base_url}/coi/create?policy_id={policy_id}&holder=Switch%20Holder%20A")

    def select_and_wait(action):
        with page.expect_response(
            lambda r: r.url.endswith("/coi/create/compose-defaults")
        ) as response:
            action()
        assert response.value.status == 200

    for kind in ("ntl", "gl"):
        choice = page.locator(f"#{kind}_source")
        select_and_wait(lambda choice=choice: choice.select_option(index=1))
        expect(choice.locator("option[selected]")).to_have_count(1)
    select_and_wait(lambda: page.locator('input[name="include_physical_damage"]').check())
    vehicle = page.locator(f'input[name="vehicle_id"][value="{vehicle_id}"]')
    expect(vehicle).to_be_visible()
    select_and_wait(vehicle.check)
    expect(page.locator("#comp-deductible")).to_have_value("$1,000")
    expect(page.locator("#coll-deductible")).to_have_value("$1,000")
    frame = page.locator("#create-coi-preview-panel iframe")
    expect(frame).to_be_visible(timeout=10000)
    response = page.request.get(frame.get_attribute("src").split("#")[0])
    assert response.ok
    text = _pdf_text(response.body())
    for expected in ("SYN-GL", "SYN-NTL", "SYN-PD", "2" * 17):
        assert expected in text
    assert "1" * 17 not in text


def test_preview_ignores_response_when_form_changes_before_debounce(
    admin_page, base_url, coi_switching_data
):
    _, (policy_a, _) = coi_switching_data
    page = admin_page
    _check_preview(
        page,
        lambda: page.goto(f"{base_url}/coi/create?policy_id={policy_a}&holder=Switch%20Holder%20A"),
        "Switch Insured A",
        "Switch Holder A",
    )
    held = []
    page.route("**/coi/create/preview", lambda route: held.append(route))
    # Wait for the intercepted request without arbitrary sleeps.
    with page.expect_request(lambda request: request.url.endswith("/coi/create/preview")):
        page.locator("#insured-name").fill("Delayed Insured Example")
    expect(page.locator("#create-coi-preview-panel")).to_have_attribute("aria-busy", "true")
    assert held
    expect(page.locator("#create-coi-preview-panel iframe")).to_have_count(0)
    route = held.pop(0)
    response = route.fetch()
    page.locator("#insured-name").fill("Current Insured Example")
    with page.expect_response(lambda response: response.url.endswith("/coi/create/preview")):
        route.fulfill(response=response)
    page.unroute("**/coi/create/preview")
    expect(page.locator("#create-coi-preview-panel iframe")).to_have_count(0)
    _check_preview(
        page,
        lambda: page.locator("#insured-name").press("Tab"),
        "Current Insured Example",
        "Switch Holder A",
    )


def _select_policy(admin_page) -> None:
    """Pick the seeded policy through the searchable policy combobox."""
    admin_page.fill("#create-coi-query", POLICY_NUMBER)
    results = admin_page.locator("#create-coi-search-results")
    expect(results).to_contain_text(POLICY_NUMBER, timeout=10000)
    results.locator(".coi-combobox-option", has_text=POLICY_NUMBER).first.click()
    # Selection surfaces as real text (chip), never as placeholder content.
    expect(admin_page.locator(".coi-selected-value")).to_contain_text(POLICY_NUMBER)
    expect(admin_page.locator("#create-coi-query")).to_have_attribute(
        "placeholder", re.compile(r"^Type a policy number")
    )
    expect(admin_page.locator(".coi-clear-policy")).to_be_visible()


def _select_first_holder(admin_page) -> None:
    """Pick the first holder through the searchable holder combobox."""
    holder_input = admin_page.locator("#coi-holder-query")
    expect(holder_input).to_be_visible(timeout=10000)
    holder_input.click()
    options = admin_page.locator("#coi-holder-options .coi-combobox-option")
    expect(options.first).to_be_visible()
    selected_name = options.first.locator("strong").inner_text().strip()
    options.first.click()
    expect(holder_input).to_have_attribute("placeholder", re.compile(r"^Type a holder name"))
    expect(holder_input).to_have_value("")
    expect(admin_page.locator("#coi-selected-holder")).to_contain_text(selected_name)


def test_create_coi_page_loads(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    expect(
        admin_page.get_by_role("heading", name="Create Certificate of Insurance")
    ).to_be_visible()
    expect(admin_page.locator("#create-coi-query")).to_be_visible()
    expect(admin_page.locator("#create-coi-preview-panel")).to_be_visible()
    expect(admin_page.get_by_role("heading", name="Choose a policy")).to_be_visible()
    expect(admin_page.get_by_text("Step 1 of 3", exact=True)).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_policy_combobox_opens_with_recent_policies(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    admin_page.locator("#create-coi-query").click()
    combobox = admin_page.locator("#create-coi-query").locator("xpath=ancestor::*[@data-combobox]")
    expect(combobox).to_have_class(re.compile(r"is-open"))
    expect(
        admin_page.locator("#create-coi-search-results .coi-combobox-option").first
    ).to_be_visible()


def test_select_policy_post_succeeds_without_csrf_origin_error(admin_page, base_url):
    """Regression: browser Origin must be accepted for Select policy POST."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    expect(admin_page.locator(".coi-clear-policy")).to_be_visible()
    holder_section = admin_page.get_by_role("region", name="Certificate Holder Details")
    expect(holder_section).to_be_visible()
    expect(
        holder_section.get_by_role("combobox", name="Quick fill from holder library")
    ).to_be_visible()
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
    assert_no_forbidden_markers(admin_page)
    assert "csrf.invalid_origin" not in admin_page.content()


def test_select_holder_updates_selection(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    _select_first_holder(admin_page)
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible()
    assert_no_csrf_json_error(admin_page)


def test_add_holder_uses_modal_popover(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)

    popover = admin_page.locator("#add-holder-popover")
    expect(popover).not_to_be_visible()
    admin_page.get_by_role("button", name="Add new holder", exact=True).click()
    expect(popover).to_be_visible()
    expect(popover.get_by_role("heading", name="Add new holder")).to_be_visible()
    expect(popover.locator("#new-holder-name")).to_be_focused()
    popover.get_by_role("button", name="Cancel", exact=True).click()
    expect(popover).not_to_be_visible()


def test_streamlit_like_editor_order_and_narrow_reflow(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    _select_first_holder(admin_page)

    sections = admin_page.locator(
        ".coi-holder-section, .coi-holder-fields-block, .coi-insured-section, "
        "#create-coi-operations-section, #create-coi-coverage-section"
    )
    boxes = sections.evaluate_all(
        "nodes => nodes.map(node => ({name: node.className, id: node.id, top: node.getBoundingClientRect().top}))"
    )
    by_hook = {
        item["id"]
        or next(
            hook
            for hook in (
                "coi-holder-section",
                "coi-holder-fields-block",
                "coi-insured-section",
            )
            if hook in item["name"]
        ): item["top"]
        for item in boxes
    }
    assert (
        by_hook["coi-holder-section"]
        < by_hook["coi-holder-fields-block"]
        < by_hook["coi-insured-section"]
        < by_hook["create-coi-operations-section"]
        < by_hook["create-coi-coverage-section"]
    )

    fieldset_borders = admin_page.locator(".insured-overlay, .holder-overlay").evaluate_all(
        "nodes => nodes.map(node => getComputedStyle(node).borderTopWidth)"
    )
    assert fieldset_borders == ["0px", "0px"]

    admin_page.set_viewport_size({"width": 375, "height": 812})
    expect(admin_page.locator(".create-coi-split-preview")).to_be_visible()
    overflow = admin_page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 1


def test_holder_search_is_keyboard_operable(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    holder_input = admin_page.locator("#coi-holder-query")
    with admin_page.expect_response(lambda response: "/coi/create/holder-search" in response.url):
        holder_input.click()
    options = admin_page.locator("#coi-holder-options .coi-combobox-option")
    expect(options.first).to_be_visible(timeout=10000)
    # APG pattern: DOM focus stays in the input; arrows move a virtual cursor.
    holder_input.press("ArrowDown")
    expect(holder_input).to_be_focused()
    expect(holder_input).to_have_attribute("aria-activedescendant", re.compile(r".+"))
    active_id = holder_input.get_attribute("aria-activedescendant")
    assert active_id
    expect(admin_page.locator(f"#{active_id}")).to_be_visible()
    holder_input.press("Enter")
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible(timeout=10000)


def test_policy_combobox_keeps_focus_and_announces_active(admin_page, base_url):
    errors = attach_console_collector(admin_page)
    admin_page.goto(f"{base_url}/coi/create")
    box = admin_page.locator("#create-coi-query")
    box.fill(POLICY_NUMBER)
    results = admin_page.locator("#create-coi-search-results")
    expect(results).to_contain_text(POLICY_NUMBER, timeout=10000)
    box.press("ArrowDown")
    expect(box).to_be_focused()
    expect(box).to_have_attribute("aria-expanded", "true")
    active_id = box.get_attribute("aria-activedescendant")
    assert active_id, "ArrowDown must expose an active option"
    active_number = admin_page.locator(f"#{active_id} strong").inner_text().strip()
    assert active_number
    box.press("Enter")
    expect(admin_page.locator(".coi-selected-value")).to_contain_text(active_number)
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)


def test_preview_generates_after_policy_and_holder_selected(admin_page, base_url):
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)
    _select_first_holder(admin_page)
    expect(admin_page.locator("#holder-name-overlay")).to_be_visible()

    preview = admin_page.locator("#create-coi-preview-panel")
    expect(preview).to_be_visible()
    # The seeded CSL is recorded on the policy and cannot be changed on a certificate.
    limit = admin_page.locator("#liability-limit")
    expect(limit).to_have_value("$1,000,000 CSL")
    expect(limit).not_to_be_editable()
    native_viewer = preview.locator('iframe[title="Draft certificate preview"]')
    expect(native_viewer).to_be_visible(timeout=20000)
    expect(preview.locator(".coi-pdf-toolbar")).to_have_count(0)
    assert_no_csrf_json_error(admin_page)
    assert "csrf.invalid_origin" not in preview.inner_text()


def test_selected_policy_controls_reflow_without_clipping(admin_page, base_url):
    admin_page.set_viewport_size({"width": 768, "height": 759})
    admin_page.goto(f"{base_url}/coi/create")
    _select_policy(admin_page)

    search_row = admin_page.locator(".coi-policy-search .coi-policy-search-row")
    query = admin_page.locator("#create-coi-query")
    clear = admin_page.locator(".coi-clear-policy")
    expect(search_row).to_be_visible()
    expect(query).to_be_visible()
    expect(clear).to_be_visible()

    def control_metrics():
        return search_row.evaluate(
            """row => {
              const rowBox = row.getBoundingClientRect();
              const queryBox = row.querySelector('#create-coi-query').getBoundingClientRect();
              const clearBox = row.querySelector('.coi-clear-policy').getBoundingClientRect();
              return {
                rowLeft: rowBox.left,
                rowRight: rowBox.right,
                queryLeft: queryBox.left,
                queryRight: queryBox.right,
                clearLeft: clearBox.left,
                clearRight: clearBox.right,
                documentOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
              };
            }"""
        )

    metrics = control_metrics()
    assert metrics["queryLeft"] >= metrics["rowLeft"] - 1
    assert metrics["queryRight"] <= metrics["rowRight"] + 1
    assert metrics["clearLeft"] >= metrics["rowLeft"] - 1
    assert metrics["clearRight"] <= metrics["rowRight"] + 1
    assert metrics["documentOverflow"] <= 1

    admin_page.evaluate("document.documentElement.style.zoom = '2'")
    zoomed = control_metrics()
    assert zoomed["queryLeft"] >= zoomed["rowLeft"] - 1
    assert zoomed["queryRight"] <= zoomed["rowRight"] + 1
    assert zoomed["clearLeft"] >= zoomed["rowLeft"] - 1
    assert zoomed["clearRight"] <= zoomed["rowRight"] + 1
    assert zoomed["documentOverflow"] <= 1


def _edited_copy(pdf: bytes) -> bytes:
    """Overlay new text the way a PDF editor would, keeping the file's metadata."""
    import fitz

    doc = fitz.open(stream=pdf, filetype="pdf")
    doc[0].insert_text((40, 40), "EDITED BY A THIRD PARTY")
    return doc.tobytes()


def _upload(page, name, content):
    page.locator("#verify-file").set_input_files(
        {"name": name, "mimeType": "application/pdf", "buffer": content}
    )
    with page.expect_response(lambda r: r.url.endswith("/documents/verify")) as done:
        page.get_by_role("button", name="Check document").click()
    assert done.value.status == 200


def test_verify_document_page_checks_issued_and_edited_copies(
    admin_page, base_url, coi_switching_data, tmp_path
):
    _, (policy_a, _) = coi_switching_data
    page = admin_page
    _check_preview(
        page,
        lambda: page.goto(f"{base_url}/coi/create?policy_id={policy_a}&holder=Switch%20Holder%20A"),
        "Switch Insured A",
        "Switch Holder A",
    )
    with page.expect_download(lambda item: "/coi/create/jobs/" in item.url) as download:
        page.get_by_role("button", name="Download PDF", exact=True).click()
    issued = download.value.path().read_bytes()
    assert PdfReader(BytesIO(issued)).metadata.get("/TNIDocumentID")

    page.get_by_role("link", name="Verify Document").click()
    expect(page.get_by_role("heading", name="Verify Document")).to_be_visible()

    _upload(page, "issued.pdf", issued)
    result = page.locator("#verify-result")
    expect(result).to_contain_text("Genuine — unchanged")
    expect(result).to_contain_text("Switch Holder A")
    # The checked file opens in the browser's own PDF viewer.
    frame = page.locator("#verify-preview iframe")
    expect(frame).to_be_visible()
    preview = page.request.get(frame.get_attribute("src").split("#")[0])
    assert preview.ok and preview.body() == issued

    _upload(page, "edited.pdf", _edited_copy(issued))
    expect(result).to_contain_text("Changed after we issued it")
    expect(result.locator(".verify-change-side.is-received")).to_contain_text(
        "EDITED BY A THIRD PARTY"
    )
    expect(page.locator("[data-verify-stepper] .is-active")).to_contain_text("Review")
    expect(page.locator(".global-errors")).to_have_text("")


def test_auto_only_policy_leaves_general_liability_unchecked_on_create_coi(
    admin_page, base_url, e2e_seed
):
    """CA-10 (B01): Auto-only policy must not pre-check GL or bleed Auto limits into GL."""
    errors = attach_console_collector(admin_page)
    admin_page.goto(
        f"{base_url}/coi/create?policy_id={e2e_seed.policy_id}&holder=Baseline%20Holder%20Co"
    )
    gl_checkbox = admin_page.locator('input[name="has_general_liability"]')
    auto_checkbox = admin_page.locator('input[name="has_auto_liability"]')
    expect(gl_checkbox).to_be_visible()
    expect(gl_checkbox).not_to_be_checked()
    expect(auto_checkbox).to_be_checked()
    expect(admin_page.locator("#gl-limits-preset")).to_have_count(0)
    assert_no_console_errors(errors)
    assert_no_csrf_json_error(admin_page)
