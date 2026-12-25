"""Private golden authoring with an offline synthetic extraction."""

import hashlib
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


def _fill_label(page):
    page.get_by_label("Policy number").fill("DEMO-2026")
    page.get_by_label("Insured name").fill("Northline Transport LLC")
    page.get_by_label("Carrier", exact=True).fill("Example Mutual Insurance")
    page.get_by_label("Effective date").fill("2026-01-01")
    page.get_by_label("Expiration date").fill("2027-01-01")
    page.get_by_label("Every policy detail is checked").check()
    for index, digit in enumerate("12"):
        page.get_by_role("button", name="Add vehicle").click()
        page.locator(f'[name="vehicles.{index}.vin"]').fill(digit * 17)
    page.get_by_label("Vehicles on the document").select_option("listed")
    page.get_by_role("button", name="Add coverage").click()
    page.locator('[name="coverages.0.coverage_code"]').select_option("COMP")
    page.locator('[name="coverages.0.deductible"]').fill("1500")
    page.get_by_label("Coverages on the document").select_option("listed")


def test_label_blind_compare_save_and_reopen(admin_page, base_url, e2e_env, monkeypatch):
    page = admin_page
    errors = attach_console_collector(page)
    job_id = _seed_case(e2e_env, monkeypatch)
    url = f"{base_url}/admin/evaluation-corpus"
    page.set_viewport_size({"width": 1440, "height": 960})
    page.goto(url)
    page.get_by_role("link", name="Fleet-memorandum.pdf").click()
    expect(page).to_have_url(f"{url}/jobs/{job_id}")
    expect(page).to_have_title(re.compile("Fleet-memorandum"))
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
    page.get_by_role("button", name="Previous page").click()
    expect(page.locator(".corpus-pdf-tools output")).to_have_text("Page 1 of 2")

    # The form starts empty and the page holds nothing the pipeline read.
    name = page.locator("#review-field-insured_name")
    expect(name).to_have_value("")
    assert "DEMO-2026" not in page.content()
    feedback = page.locator("#corpus-feedback [role=alert]")
    page.get_by_role("button", name="Save golden").click()
    expect(feedback).to_contain_text("Vehicles · Say whether the PDF lists any.")
    expect(page).to_have_url(f"{url}/jobs/{job_id}")

    _fill_label(page)
    expect(feedback).to_have_count(0)
    # The vehicles just typed are offered for the coverage, and none is assumed.
    vehicle = page.locator('[name="coverages.0.vehicle_vin"]')
    vehicle.focus()
    expect(vehicle.locator("option")).to_have_count(3)
    expect(vehicle).to_have_value("")
    page.get_by_role("button", name="Copy to another vehicle").click()
    expect(page.locator('[name="coverages.1.deductible"]')).to_have_value("1500")
    page.locator("[data-remove-coverage]").last.click()
    page.locator("#expected-disposition").select_option("REVIEW")

    comparison = page.locator("#corpus-comparison")
    page.locator(".corpus-switch label").filter(has_text="Pipeline result").click()
    expect(comparison).to_be_empty()
    page.get_by_role("button", name="Compare with my label").click()
    expect(comparison.locator("table")).to_contain_text("COMP · deductible")
    expect(comparison.locator("table")).to_contain_text("insured name")
    page.locator(".corpus-switch label").filter(has_text="My label").click()
    deductible = page.locator('[name="coverages.0.deductible"]')
    deductible.fill("1000")
    expect(comparison).to_be_empty()
    deductible.fill("1500")

    other_tab = page.context.new_page()
    other_tab.goto(f"{url}/jobs/{job_id}")
    page.get_by_role("button", name="Save golden").click()
    expect(page).to_have_url(f"{url}?all_saved=1")
    other_tab.locator("#review-field-insured_name").fill("Earlier review")
    other_tab.get_by_role("button", name="Save golden").click()
    expect(other_tab.locator("#corpus-feedback [role=alert]")).to_contain_text("Reopen")
    expect(other_tab.locator("#review-field-insured_name")).to_have_value("Earlier review")
    other_tab.close()

    page.get_by_role("link", name="View golden").click()
    expect(name).to_have_value("Northline Transport LLC")
    expect(deductible).to_have_value("1500")
    expect(vehicle).to_have_value("")
    expect(page.locator("#expected-disposition")).to_have_value("REVIEW")
    expect(page.get_by_label("Every policy detail is checked")).to_be_checked()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator(".corpus-policy")).to_be_visible()
    assert page.locator(".corpus-editor").bounding_box()["width"] <= 390
    expect_document()
    page.get_by_role("button", name="Zoom in").click()
    expect(page.get_by_role("button", name="Fit width")).to_have_attribute("aria-pressed", "true")

    # A refused save leaves the working form and document in place.
    deductible.fill("invalid")
    page.get_by_label("Replace saved golden").check()
    page.get_by_role("button", name="Update golden").click()
    expect(feedback).to_contain_text("Coverages 1 deductible")
    expect(deductible).to_have_value("invalid")
    expect(name).to_have_value("Northline Transport LLC")
    expect_document()
    deductible.fill("1250")
    page.get_by_role("button", name="Update golden").click()
    expect(page).to_have_url(f"{url}?all_saved=1")
    page.get_by_role("link", name="View golden").click()
    expect(deductible).to_have_value("1250")
    assert not [error for error in errors if "status of 422" not in error]
