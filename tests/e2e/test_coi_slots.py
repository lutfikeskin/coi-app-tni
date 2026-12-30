"""Customer-first multi-policy certificates in a real browser and database."""

from datetime import timedelta
from io import BytesIO
from urllib.parse import parse_qs, urlparse
from zipfile import ZipFile

import pytest
from playwright.sync_api import expect
from pypdf import PdfReader
from sqlalchemy import create_engine

from core import business_time
from core.database import AdditionalInterest, CoiHolder, DocumentIssuance, Policy
from core.platform.unit_of_work import UnitOfWork
from tests.coi_slot_fixtures import seed_lines

pytestmark = pytest.mark.e2e


def test_combined_certificate(admin_page, base_url, e2e_env, tmp_path):
    page = admin_page
    page.set_viewport_size({"width": 1560, "height": 1080})
    console_errors, page_errors = [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    engine = create_engine(e2e_env["database_url"])
    holder = "Portfolio Holder Example"
    with UnitOfWork(engine) as uow:
        policies = seed_lines(uow.session, slots=("auto", "gl", "cargo", "gl2"))
        expired = policies["gl2"]
        expired.expiration_date = expired.policy_term.expiration_date = (
            business_time.today() - timedelta(days=1)
        )
        expired_id = expired.id
        cid = policies["auto"].customer_id
        pid = policies["auto"].id
        gl_id = policies["gl"].id
        initial_version = policies["auto"].version
        auto_only = seed_lines(uow.session, prefix="SOLO", slots=("auto",))["auto"].id
        uow.session.add(
            CoiHolder(
                name=holder,
                name_key=holder.casefold(),
                tenant_id=1,
                address="10 Example Street",
                city="Austin",
                state="TX",
                zip="78701",
            )
        )
        uow.commit()

    def capture(step):
        page.screenshot(path=tmp_path / f"{step}.png", caret="initial")
        (tmp_path / f"{step}.aria.yml").write_text(
            page.locator("body").aria_snapshot(), encoding="utf-8"
        )

    page.goto(f"{base_url}/database/customers/{cid}")
    cta = page.get_by_role("link", name="Create Combined COI", exact=True)
    expect(cta).to_have_attribute("href", f"/coi/create?customer_id={cid}")
    capture("01-customer")
    cta.click()
    expect(page.locator("#create-coi-coverage-section")).to_be_visible()
    for slot, letter in (("gl", "A"), ("auto", "B"), ("cargo", "C")):
        expect(page.locator(f"[data-coi-slot={slot}] .coi-insurer-letter")).to_have_text(
            f"Insurer {letter}"
        )
        expect(page.locator(f"#{slot}_source option:checked")).to_contain_text(
            f"DEMO-{slot.upper()}"
        )
    expect(page.locator("[name=gl_subr_wvd] option:checked")).to_have_text("Default (Y)")
    expect(page.locator("#create-coi-coverage-section")).to_contain_text("Policy expired on")
    page.locator("#create-coi-coverage-section").scroll_into_view_if_needed()
    capture("02-slots")
    # Removing GL reallocates letters and must survive the holder HTMX swap.
    gl_key = page.locator("#gl_source").input_value()
    page.locator("#gl_source").select_option("")
    expect(page.locator("[data-coi-slot=auto] .coi-insurer-letter")).to_have_text("Insurer A")
    page.locator("#coi-holder-query").fill(holder)
    page.locator("#coi-holder-options .coi-combobox-option", has_text=holder).click()
    expect(page.locator("#coi-selected-holder")).to_contain_text(holder)
    expect(page.locator("#gl_source")).to_have_value("")
    frame = page.locator("#create-coi-preview-panel iframe")
    expect(frame).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith("/coi/create/preview")) as pending:
        page.locator("#gl_source").select_option(gl_key)
    assert pending.value.status == 200
    expect(frame).to_be_visible()
    preview = page.request.get(frame.get_attribute("src").split("#")[0])
    assert preview.ok
    expect(page.locator("input[name=preview_fingerprint]")).to_have_count(1)
    (tmp_path / "preview.pdf").write_bytes(preview.body())
    page.locator("#create-coi-coverage-section").scroll_into_view_if_needed()
    capture("03-preview")
    with page.expect_response(lambda r: r.url.endswith("/coi/create/preview")) as changed:
        page.locator("select[name=auto_addl_insd]").select_option("N")
    assert changed.value.ok
    assert (
        "also listed as an additional insured" not in page.locator("#coi-description").input_value()
    )
    with page.expect_response(lambda r: r.url.endswith("/coi/create/preview")) as restored:
        page.locator("select[name=auto_addl_insd]").select_option("")
    assert restored.value.ok
    assert "also listed as an additional insured" in page.locator("#coi-description").input_value()
    expect(frame).to_be_visible()
    with page.expect_download(lambda d: "/coi/create/jobs/" in d.url) as download:
        page.get_by_role("button", name="Download PDF", exact=True).click()
    download.value.save_as(tmp_path / "certificate.pdf")
    for name in ("preview", "certificate"):
        text = " ".join(PdfReader(tmp_path / f"{name}.pdf").pages[0].extract_text().split())
        (tmp_path / f"{name}.txt").write_text(text, encoding="utf-8")
        for expected in (
            "DEMO Freight LLC",
            holder,
            "DEMO-GL",
            "DEMO-AUTO",
            "DEMO-CARGO",
            "Carrier A",
            "Carrier B",
            "Carrier C",
            "$500,000",
            "$75,000",
            "$3,500",
            "$450,000",
            "$1,000,000",
            "$950,000",
            "$1,250,000",
            "$150,000",
        ):
            assert expected in text
        assert "DEMO-GL2" not in text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(DocumentIssuance).filter_by(policy_id=pid).count() == 1
        assert uow.session.query(AdditionalInterest).filter_by(policy_id=pid).one().name == holder
        assert uow.session.get(Policy, pid).version == initial_version + 1
    with page.expect_download(lambda d: "/coi/create/jobs/" in d.url) as repeated:
        page.get_by_role("button", name="Download PDF", exact=True).click()
    assert repeated.value.url == download.value.url
    assert repeated.value.path().read_bytes() == (tmp_path / "certificate.pdf").read_bytes()
    capture("04-delivered")

    page.goto(f"{base_url}/database/customers/{cid}")
    history = page.locator("#customer-certificates")
    expect(history.locator("tbody tr")).to_have_count(2)
    expect(history).to_contain_text("Combined COI")
    history.get_by_role("link", name="DEMO-GL", exact=True).first.click()
    expect(page).to_have_url(f"{base_url}/database/policies/{gl_id}")
    history = page.locator("#policy-certificates")
    expect(history.locator("tbody tr")).to_have_count(2)
    expect(history).to_contain_text(holder)
    expect(history).to_contain_text("DEMO-AUTO")
    expect(history).to_contain_text("DEMO-CARGO")
    history.scroll_into_view_if_needed()
    capture("05-gl-history")

    page.get_by_role("link", name="Verify Document").click()
    page.locator("#verify-file").set_input_files(tmp_path / "certificate.pdf")
    page.get_by_role("button", name="Check document").click()
    result = page.locator("#verify-result")
    expect(result).to_contain_text("Genuine — unchanged")
    for number in ("DEMO-AUTO", "DEMO-GL", "DEMO-CARGO"):
        expect(result).to_contain_text(number)
    result.get_by_text("Limits and endorsements").first.click()
    expect(result).to_contain_text("$500,000")
    page.locator("#verify-issued-heading").scroll_into_view_if_needed()
    capture("06-verified")
    page.get_by_text("Find generated documents by policy number").click()
    page.locator("#verify-policy-number").fill("demo gl")
    page.get_by_role("button", name="Find documents").click()
    matches = page.locator("#document-matches")
    matches.locator("summary").first.click()
    expect(matches).to_contain_text("DEMO-CARGO")
    expect(matches).to_contain_text(holder)
    capture("07-lookup")

    page.goto(f"{base_url}/coi/create?policy_id={pid}")
    page.get_by_role("link", name="Bulk", exact=True).click()
    expect(page.get_by_role("link", name="Bulk", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    for name in (holder, "Baseline Holder Co"):
        query = page.locator("#coi-holder-query")
        query.click()
        with page.expect_response(
            lambda r, name=name: (
                "/coi/create/holder-search" in r.url
                and parse_qs(urlparse(r.url).query).get("query") == [name]
            )
        ):
            query.fill(name)
        with page.expect_response(lambda r: r.url.endswith("/coi/create/preview")) as pending:
            page.locator("#coi-holder-options .coi-combobox-option", has_text=name).click()
        assert pending.value.ok
    expect(page.locator("#gl_source option:checked")).to_contain_text("DEMO-GL")
    expect(page.locator("[name=preview_fingerprint]")).to_have_count(1)
    capture("08-bulk")
    with page.expect_download() as batch:
        page.get_by_role("button", name="Generate ZIP").click()
    with ZipFile(batch.value.path()) as archive:
        assert len(archive.namelist()) == 2
        for name, member in zip((holder, "Baseline Holder Co"), archive.namelist(), strict=True):
            text = " ".join(
                PdfReader(BytesIO(archive.read(member))).pages[0].extract_text().split()
            )
            assert all(token in text for token in (name, "DEMO-AUTO", "DEMO-GL", "DEMO-CARGO"))
    page.goto(f"{base_url}/database/policies/{gl_id}")
    expect(history.locator("tbody tr")).to_have_count(4)
    expect(history).to_contain_text("ZIP download")
    history.scroll_into_view_if_needed()
    capture("09-bulk-history")
    page.goto(f"{base_url}/coi/create?policy_id={expired_id}")
    expect(page.get_by_role("alert").filter(has_text="Policy expired on")).to_be_visible()
    expect(page.locator("#create-coi-generate-form")).to_have_count(0)
    capture("10-expired")
    page.goto(f"{base_url}/coi/create?policy_id={auto_only}")
    gl = page.locator("input[name=has_general_liability]")
    expect(gl).to_be_visible()
    expect(gl).not_to_be_checked()
    expect(page.locator("input[name=has_auto_liability]")).to_be_checked()
    gl.scroll_into_view_if_needed()
    capture("11-auto-only")
    assert not console_errors and not page_errors, (console_errors, page_errors)
    engine.dispose()
