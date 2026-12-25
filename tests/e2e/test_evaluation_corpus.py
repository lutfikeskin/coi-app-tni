"""Private golden authoring with an offline synthetic extraction."""

import hashlib
import json
import re
from io import BytesIO

import pytest
from playwright.sync_api import expect
from pypdf import PdfWriter
from sqlalchemy import create_engine
from support.assertions import attach_console_collector
from support.seed import LOCAL_ADMIN_EMAIL

from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.application.evaluation_corpus import validate_corpus_intake
from core.application.extraction_jobs import ExtractionJobService
from core.audit import AuditActor
from core.database import AppUser
from core.platform.unit_of_work import UnitOfWork
from policyextract.testing import build_text_pdf
from tests.test_extraction_jobs import _execute_with_payload

pytestmark = pytest.mark.e2e


def _seed_case(env, monkeypatch):
    engine = create_engine(env["database_url"])
    store = FileSystemArtifactStore(str(env["artifact_dir"]))
    first_page = build_text_pdf(
        [
            "MEMORANDUM OF INSURANCE",
            "Example Mutual Insurance",
            "Named insured: Northline Transport LLC",
            "Policy number: DEMO-2026",
            "Effective: 01/01/2026    Expires: 01/01/2027",
            "Vehicle 01   2024 Demo Truck     11111111111111111",
            "Vehicle 02   2023 Demo Truck     22222222222222222",
            "Comprehensive deductible $1,500",
        ]
    )
    writer = PdfWriter()
    writer.append(BytesIO(first_page))
    writer.append(
        BytesIO(build_text_pdf(["Schedule of vehicles", "See the memorandum for details."]))
    )
    buffer = BytesIO()
    writer.write(buffer)
    pdf = buffer.getvalue()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email=LOCAL_ADMIN_EMAIL).one()
        actor = AuditActor(user_id=user.id, email=user.email, role=user.role)
        intake = validate_corpus_intake(
            policy_type="commercial_auto",
            document_type="memorandum",
            carrier="example",
            tier="private",
            scanned=False,
            compare_mode="structured",
            source_filename="Fleet-memorandum.pdf",
        )
        job = ExtractionJobService(uow.session, store, actor=actor).create_corpus_pdf_job(
            content=pdf,
            filename=intake.source_filename,
            content_type="application/pdf",
            sha256=hashlib.sha256(pdf).hexdigest(),
            idempotency_key="golden-review-test",
            intake=intake,
        )
        job_id = str(job.snapshot.job_id)
        uow.commit()
    payload = {
        "document_type": "memorandum",
        "classification": {"policy_type": "commercial_auto", "document_type": "memorandum"},
        "policy": {
            "policy_type": "commercial_auto",
            "insured_name": "Northline Transport",
            "policy_number": "DEMO-2026",
            "carrier_name": "Example Mutual Insurance",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        },
        "vehicles": [
            {"vin": str(i) * 17, "make": "Demo", "model": "Truck", "year": 2025 - i} for i in (1, 2)
        ],
        "coverages": [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limits": {},
                "limit_structure": "deductible_only",
                "deductible": 1000,
            }
        ],
        "drivers": [],
    }
    monkeypatch.setattr("tests.test_extraction_jobs._minimal_pdf", lambda: pdf)
    _execute_with_payload(engine, store, job_id, payload)
    engine.dispose()
    return job_id


def test_review_compare_save_and_reopen(admin_page, base_url, e2e_env, monkeypatch):
    page = admin_page
    errors = attach_console_collector(page)
    job_id = _seed_case(e2e_env, monkeypatch)
    url = f"{base_url}/admin/evaluation-corpus"
    page.set_viewport_size({"width": 1440, "height": 960})
    page.goto(url)
    page.get_by_role("link", name="Fleet-memorandum.pdf").click()
    expect(page).to_have_url(f"{url}/jobs/{job_id}")
    expect(page).to_have_title(re.compile("Fleet-memorandum"))
    expect(page.locator("h1")).to_contain_text("Fleet-memorandum")
    canvas = page.locator("canvas[data-corpus-pdf]")

    def expect_document():
        expect(canvas).to_be_visible()
        assert canvas.evaluate("""c => c.getContext('2d').getImageData(0, 0, c.width, c.height)
      .data.some((value, i) => i % 4 !== 3 && value < 150)""")

    expect_document()
    assert page.request.get(f"{url}/jobs/{job_id}/document").body().startswith(b"%PDF")
    page.get_by_role("button", name="Next page").click()
    expect(page.locator(".corpus-pdf-tools output")).to_have_text("Page 2 of 2")
    expect(page.get_by_role("button", name="Next page")).to_be_disabled()
    expect_document()
    page.get_by_role("button", name="Previous page").click()
    expect(page.locator(".corpus-pdf-tools output")).to_have_text("Page 1 of 2")
    page.locator(".corpus-switch label").filter(has_text="Extracted").click()
    expect(page.locator(".corpus-extracted")).to_contain_text("Northline Transport")
    expect(page.locator(".corpus-extracted")).to_contain_text("Pipeline outcome")
    page.locator(".corpus-switch label").filter(has_text="My corrections").click()
    # Labeling a case alone must not re-normalize or enrich the extraction.
    page.locator("#expected-disposition").select_option("REVIEW")
    expect(page.locator("pre.corpus-json").last).to_contain_text('"expected_disposition": "REVIEW"')
    before, after = map(json.loads, page.locator("pre.corpus-json").all_text_contents())
    after.pop("_meta")
    assert before == after
    name = page.locator("#review-field-insured_name")
    name.fill("Northline Transport LLC")
    expect(page.locator(".corpus-tally")).to_contain_text("1 field changed")
    amount = page.locator('[name="coverages.0.deductible"]')
    amount.fill("1500")
    expect(page.locator(".corpus-tally")).to_contain_text("2 fields changed")
    page.locator(".corpus-switch label").filter(has_text="Changes").click()
    expect(page.locator(".corpus-changes > table")).to_contain_text("1500")
    page.locator(".corpus-switch label").filter(has_text="JSON").click()
    original, golden = page.locator("pre.corpus-json").all_text_contents()
    assert json.loads(original)["coverages"][0]["deductible"] == 1000
    assert json.loads(golden)["coverages"][0]["deductible"] == 1500
    assert json.loads(golden)["_meta"]["expected_disposition"] == "REVIEW"
    assert not json.loads(golden)["coverages"][0].get("vehicle_vin")
    other_tab = page.context.new_page()
    other_tab.goto(f"{url}/jobs/{job_id}")
    page.get_by_role("button", name="Save golden").click()
    expect(page).to_have_url(f"{url}?all_saved=1")
    other_name = other_tab.locator("#review-field-insured_name")
    other_name.fill("Earlier review")
    expect(other_tab.locator("#corpus-json-panes [role=alert]")).to_contain_text("Reopen")
    other_tab.get_by_role("button", name="Save golden").click()
    expect(other_tab.locator("#corpus-feedback [role=alert]")).to_contain_text("Reopen")
    expect(other_name).to_have_value("Earlier review")
    other_tab.close()
    page.get_by_role("link", name="View golden").click()
    expect(name).to_have_value("Northline Transport LLC")
    expect(amount).to_have_value("1500")
    expect(page.locator("#expected-disposition")).to_have_value("REVIEW")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator(".corpus-policy")).to_be_visible()
    assert page.locator(".corpus-editor").bounding_box()["width"] <= 390
    expect(page.get_by_role("button", name="Open navigation")).to_be_visible()
    expect_document()
    expect(page.locator("#shell-nav")).not_to_be_in_viewport()
    assert not errors

    # Expected 422 responses leave the working form and document in place.
    page.get_by_role("button", name="Zoom in").click()
    expect(page.get_by_role("button", name="Fit width")).to_have_attribute("aria-pressed", "true")
    expect(page.locator('[name="coverages.0.vehicle_vin"]')).to_have_value("")
    expect(page.locator(".corpus-edit")).to_contain_text("Vehicle not specified in PDF")
    amount.fill("invalid")
    expect(page.locator("#corpus-json-panes [role=alert]")).to_contain_text("deductible")
    page.get_by_label("Replace saved golden").check()
    page.get_by_role("button", name="Update golden").click()
    expect(page.locator("#corpus-feedback [role=alert]")).to_contain_text("deductible")
    expect(amount).to_have_value("invalid")
    expect(name).to_have_value("Northline Transport LLC")
    expect_document()
    amount.fill("1250")
    expect(page.locator(".corpus-tally")).to_contain_text("2 fields changed")
    expect(page.locator("#corpus-feedback")).to_be_empty()
    page.get_by_role("button", name="Update golden").click()
    expect(page).to_have_url(f"{url}?all_saved=1")
    page.get_by_role("link", name="View golden").click()
    expect(amount).to_have_value("1250")
    expect(page.locator("pre.corpus-json").first).to_contain_text('"deductible": 1000')
    page.get_by_role("button", name="Restore Insured name").click()
    expect(name).to_have_value("Northline Transport")
    expect(page.locator(".corpus-tally")).to_contain_text("1 field changed")
    assert not [error for error in errors if "status of 422" not in error]
