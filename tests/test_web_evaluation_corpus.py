from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.application.evaluation_corpus import CORPUS_UPLOAD_MAX_FILES
from core.application.web_sessions import WebSessionService
from core.database import AppUser, Artifact, ExtractionRun, Job, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.routes.process_policies import EXTRACTION_UPLOAD_MAX_FILES
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings(**overrides) -> WebSettings:
    values = {
        "environment": "development",
        "public_origin": "http://testserver",
        "allowed_hosts": ("testserver",),
        "gemini_api_key": "test-key",
    }
    values.update(overrides)
    return WebSettings(**values)


@pytest.fixture(autouse=True)
def _configured_private_corpus(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "EXTRACTION_PRIVATE_ACCURACY_ROOT",
        str(tmp_path / "private-corpus"),
    )


def _session(engine, *, role: str, email: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _blank_pdf(*, width: int = 72, height: int = 72) -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=height)
    writer.write(buffer)
    return buffer.getvalue()


def _csrf_and_idempotency(html: str) -> tuple[str, str]:
    csrf = re.search(r'name="_csrf" value="([^"]+)"', html)
    idem = re.search(r'name="idempotency_key" value="([^"]+)"', html)
    assert csrf and idem
    return csrf.group(1), idem.group(1)


def _intake_form(csrf: str, idempotency_key: str, **overrides) -> dict[str, str]:
    data = {
        "_csrf": csrf,
        "idempotency_key": idempotency_key,
        "policy_type": "commercial_auto",
        "document_type": "declarations_page",
        "carrier": "progressive",
        "tier": "private",
        "scanned": "false",
        "compare_mode": "structured",
    }
    data.update(overrides)
    return data


def _label_form(csrf: str, **overrides) -> dict[str, str]:
    """A finished label for a document with no vehicles or coverages."""
    data = {
        "_csrf": csrf,
        "insured_name": "Labelled Name LLC",
        "policy_number": "LABEL-1",
        "section_policy": "listed",
        "section_vehicles": "none",
        "section_coverages": "none",
        "expected_disposition": "REVIEW",
    }
    data.update(overrides)
    return data


def _job_uuid_from_html(html: str) -> str:
    match = re.search(r"/admin/evaluation-corpus/jobs/([a-f0-9\-]+)", html)
    assert match, "expected corpus job href in page"
    return match.group(1)


def test_evaluation_corpus_is_admin_only(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-guard.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    operator = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/admin/evaluation-corpus")
        client.cookies.set("coi_session", operator.raw_token)
        forbidden = client.get("/admin/evaluation-corpus")
        upload = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(operator.csrf_token, "k1"),
            files={"file": ("x.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": operator.csrf_token},
        )
        save = client.post(
            "/admin/evaluation-corpus/jobs/00000000-0000-0000-0000-000000000000/save",
            data={"_csrf": operator.csrf_token},
            headers={"X-CSRF-Token": operator.csrf_token},
        )

    assert anonymous.status_code == 401
    assert forbidden.status_code == upload.status_code == save.status_code == 403
    assert forbidden.json()["error_code"] == "auth.missing_capability"


def test_evaluation_corpus_page_requires_intake_questions(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-page.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/evaluation-corpus")
        process = client.get("/policies/process")

    assert page.status_code == 200
    assert "Evaluation Corpus" in page.text
    assert 'name="policy_type"' in page.text
    assert 'name="document_type"' in page.text
    assert 'name="carrier"' in page.text
    assert 'name="tier"' in page.text
    assert 'value="private"' in page.text
    assert 'value="sanitized"' not in page.text
    assert 'name="scanned"' in page.text
    assert 'name="compare_mode"' not in page.text
    assert "Auto-detect" not in page.text
    assert 'value="quote"' not in page.text
    assert f'data-upload-max-files="{CORPUS_UPLOAD_MAX_FILES}"' in page.text
    assert f"Up to {CORPUS_UPLOAD_MAX_FILES} PDFs" in page.text
    assert EXTRACTION_UPLOAD_MAX_FILES == 10
    assert f'data-upload-max-files="{EXTRACTION_UPLOAD_MAX_FILES}"' in process.text
    assert "Saving never writes a Policy" in page.text
    assert "data-upload-dropzone tabindex" not in page.text
    assert 'data-upload-dropzone" tabindex' not in page.text
    dropzone = re.search(r'<div class="upload-dropzone" data-upload-dropzone[^>]*>', page.text)
    assert dropzone is not None
    assert "tabindex" not in dropzone.group(0)
    assert "role=" not in dropzone.group(0)


def test_upload_rejects_missing_questions(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-missing.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/evaluation-corpus")
        csrf, idem = _csrf_and_idempotency(page.text)
        empty = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(csrf, idem, carrier=""),
            files={"file": ("x.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": admin.csrf_token},
        )
        omitted = client.post(
            "/admin/evaluation-corpus/uploads",
            data={
                "_csrf": csrf,
                "idempotency_key": idem,
                "policy_type": "commercial_auto",
                "carrier": "progressive",
                "tier": "private",
                "scanned": "false",
                "compare_mode": "structured",
            },
            files={"file": ("x.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": admin.csrf_token},
        )

    assert empty.status_code == omitted.status_code == 422
    assert empty.json()["error_code"] in {"validation.failed", "http.validation_failed"}
    assert omitted.json()["error_code"] in {"validation.failed", "http.validation_failed"}


def test_upload_rejects_quote_document_type(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-quote.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/evaluation-corpus")
        csrf, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(csrf, idem, document_type="quote"),
            files={"file": ("quote.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": admin.csrf_token},
        )

    assert response.status_code == 400
    assert response.json()["error_code"] == "validation.failed"
    assert response.json()["field_errors"][0]["field"] == "document_type"


def test_upload_rejects_sanitized_tier(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-sanitized.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(
        create_app(_settings(extraction_jobs_inline_enabled=True), rate_limiter=MemoryRateLimiter())
    ) as client:
        client.cookies.set("coi_session", admin.raw_token)
        response = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(admin.csrf_token, "sanitized-denied", tier="sanitized"),
            files={"file": ("x.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": admin.csrf_token},
        )

    assert response.status_code == 400
    assert response.json()["field_errors"][0]["field"] == "tier"
    assert response.json()["field_errors"][0]["message"] == (
        "Only private holdouts can be uploaded here."
    )


def test_upload_rejects_more_than_corpus_cap(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-too-many.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/evaluation-corpus")
        csrf, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(csrf, idem),
            files=[
                ("file", (f"doc-{index}.pdf", pdf, "application/pdf"))
                for index in range(CORPUS_UPLOAD_MAX_FILES + 1)
            ],
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )

    assert response.status_code == 400
    assert response.json()["error_code"] == "validation.failed"


def test_upload_enqueues_corpus_jobs_hidden_from_process_policies(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-upload.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh=False,
        user_policy_type=None,
        correlation_id=None,
        **kwargs,
    ):
        run = ExtractionRun(
            correlation_id=correlation_id or "corpus-extract",
            document_sha256=hashlib.sha256(file_bytes).hexdigest(),
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "declarations_page",
                "policy": {"insured_name": "Corpus Fixture", "policy_number": "CORPUS-1"},
                "coverages": [],
                "extractable": True,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)

    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/evaluation-corpus")
        csrf, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(csrf, idem, carrier="Progressive"),
            files={"file": ("dec-page.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"].startswith("/admin/evaluation-corpus?uploaded=")

        queued = client.get("/admin/evaluation-corpus")
        assert queued.status_code == 200
        assert "dec-page.pdf" in queued.text
        assert "progressive" in queued.text
        job_uuid = _job_uuid_from_html(queued.text)

        process = client.get("/policies/process")
        assert process.status_code == 200
        assert "dec-page.pdf" not in process.text
        assert job_uuid not in process.text

        hidden = client.get(f"/policies/process/jobs/{job_uuid}")
        assert hidden.status_code == 404

        status = client.get(f"/admin/evaluation-corpus/jobs/{job_uuid}")
        assert status.status_code == 200
        assert "dec-page.pdf" in status.text
        assert "Commercial Auto" in status.text
        assert "Save to the Database" not in status.text
        assert "/policies/process/jobs/" not in status.text
        assert "Corpus Fixture" not in status.text

        hidden_review = client.get(f"/policies/process/jobs/{job_uuid}/review")
        assert hidden_review.status_code == 404

        with UnitOfWork(client.app.state.runtime.engine) as uow:
            assert uow.session.query(Policy).count() == 0

        fragment = client.get(
            "/admin/evaluation-corpus/queue",
            headers={"HX-Request": "true"},
        )
        assert fragment.status_code == 200
        assert 'id="evaluation-corpus-queue"' in fragment.text
        assert "<html" not in fragment.text
        assert "dec-page.pdf" in fragment.text


def test_corpus_review_starts_blank_and_shows_the_pipeline_only_on_request(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-review.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh=False,
        user_policy_type=None,
        correlation_id=None,
        **kwargs,
    ):
        run = ExtractionRun(
            correlation_id=correlation_id or "corpus-review",
            document_sha256=hashlib.sha256(file_bytes).hexdigest(),
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "declarations_page",
                "policy": {
                    "insured_name": "Corpus Fixture",
                    "policy_number": "CORPUS-1",
                    "carrier_name": "Progressive",
                },
                "coverages": [],
                "extractable": True,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/evaluation-corpus")
        csrf, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(csrf, idem, carrier="progressive"),
            files={"file": ("dec-page.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert upload.status_code == 303
        queued = client.get("/admin/evaluation-corpus")
        job_uuid = _job_uuid_from_html(queued.text)

        url = f"/admin/evaluation-corpus/jobs/{job_uuid}"
        headers = {"X-CSRF-Token": admin.csrf_token, "HX-Request": "true"}
        review = client.get(url)
        assert review.status_code == 200
        assert 'name="insured_name" value=""' in review.text
        # Nothing the pipeline read may reach the page before the reviewer asks for it.
        for answer in ("Corpus Fixture", "CORPUS-1", "Pipeline outcome"):
            assert answer not in review.text
        assert "Save to the Database" not in review.text
        assert f"/policies/process/jobs/{job_uuid}/review" not in review.text
        document = client.get(f"{url}/document")
        assert document.status_code == 200
        assert document.content.startswith(b"%PDF")

        form = {"_csrf": admin.csrf_token, "insured_name": "Labelled Name LLC"}
        unchecked = client.post(f"{url}/compare", data=form, headers=headers)
        assert unchecked.status_code == 200
        assert "<html" not in unchecked.text
        assert "Corpus Fixture" in unchecked.text
        assert "0 checks agree" in unchecked.text
        assert "corpus-diff-critical" not in unchecked.text

        compared = client.post(
            f"{url}/compare", data={**form, "section_policy": "listed"}, headers=headers
        )
        assert "corpus-diff-critical" in compared.text
        assert "insured name" in compared.text

        with UnitOfWork(client.app.state.runtime.engine) as uow:
            assert uow.session.query(Policy).count() == 0


def _upload_corpus_job(client, admin, *, filename="dec-page.pdf", **intake):
    page = client.get("/admin/evaluation-corpus")
    csrf, idem = _csrf_and_idempotency(page.text)
    upload = client.post(
        "/admin/evaluation-corpus/uploads",
        data=_intake_form(csrf, idem, **intake),
        files={"file": (filename, _blank_pdf(), "application/pdf")},
        headers={"X-CSRF-Token": admin.csrf_token},
        follow_redirects=False,
    )
    assert upload.status_code == 303
    queued = client.get("/admin/evaluation-corpus")
    return _job_uuid_from_html(queued.text)


def test_corpus_save_writes_files_without_policy_or_manifest(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-save.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    manifest = Path(__file__).resolve().parents[1] / "tests" / "accuracy_manifest.json"
    manifest_before = manifest.read_bytes()

    def _patched(
        self,
        file_bytes,
        api_key,
        status_callback=None,
        force_refresh=False,
        user_policy_type=None,
        correlation_id=None,
        **kwargs,
    ):
        run = ExtractionRun(
            correlation_id=correlation_id or "corpus-save",
            document_sha256=hashlib.sha256(file_bytes).hexdigest(),
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "declarations_page",
                "policy": {
                    "insured_name": "Corpus Fixture",
                    "policy_number": "CORPUS-1",
                    "carrier_name": "Progressive",
                },
                "coverages": [],
                "extractable": True,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        job_uuid = _upload_corpus_job(client, admin, carrier="progressive")
        save = client.post(
            f"/admin/evaluation-corpus/jobs/{job_uuid}/save",
            data=_label_form(admin.csrf_token),
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert save.status_code == 303
        # The only document in the queue: back to the queue once it is saved.
        assert save.headers["location"] == "/admin/evaluation-corpus?all_saved=1"

        directory = tmp_path / "private-corpus" / "progressive" / "declarations_page"
        pdf_path = directory / "dec_page.pdf"
        golden_path = directory / "dec_page.json"
        extracted_path = directory / "dec_page.extracted.json"
        stub_path = directory / "dec_page.manifest-stub.json"
        assert pdf_path.is_file()
        assert golden_path.is_file()
        assert extracted_path.is_file()
        assert stub_path.is_file()
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
        extracted = json.loads(extracted_path.read_text(encoding="utf-8"))
        stub = json.loads(stub_path.read_text(encoding="utf-8"))
        assert golden["_meta"]["carrier"] == "progressive"
        assert golden["_meta"]["document_type"] == "declarations_page"
        assert golden["_meta"]["policy_type"] == "commercial_auto"
        assert golden["_meta"]["compare_mode"] == "structured"
        assert golden["_meta"]["expected_disposition"] == "REVIEW"
        assert "_meta" not in extracted
        assert golden["_meta"]["schema_version"] == 2
        assert golden["_meta"]["sections"] == {
            "policy": "listed",
            "vehicles": "none",
            "coverages": "none",
        }
        assert golden["_meta"]["labelled_blind"] is True
        assert golden["_meta"]["revised"] is False
        assert golden["_meta"]["source_sha256"] == hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        # Only what the reviewer typed: the pipeline's carrier is not copied in.
        assert set(golden) == {"_meta", "policy", "vehicles", "coverages"}
        assert golden["policy"] == {
            "policy_number": "LABEL-1",
            "insured_name": "Labelled Name LLC",
            "carrier_name": "",
            "underwriter_name": "",
            "effective_date": "",
            "expiration_date": "",
        }
        assert extracted["policy"]["insured_name"] == "Corpus Fixture"
        assert stub["tier"] == "private"
        assert stub["pdf_path"].endswith("dec_page.pdf")

        url = f"/admin/evaluation-corpus/jobs/{job_uuid}"
        assert client.get(f"{url}/document").content == pdf_path.read_bytes()
        assert client.get(f"/policies/process/jobs/{job_uuid}/document").status_code == 404
        first_pdf_before = pdf_path.read_bytes()
        first_golden_before = golden_path.read_bytes()
        second_job_uuid = _upload_corpus_job(
            client,
            admin,
            filename="dec-page.pdf",
            carrier="progressive",
        )
        shown = client.post(
            f"/admin/evaluation-corpus/jobs/{second_job_uuid}/compare",
            data={"_csrf": admin.csrf_token},
            headers={"X-CSRF-Token": admin.csrf_token},
        )
        assert shown.status_code == 200
        second_save = client.post(
            f"/admin/evaluation-corpus/jobs/{second_job_uuid}/save",
            data=_label_form(admin.csrf_token, insured_name="Second Fixture"),
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert second_save.status_code == 303
        second_golden = directory / "dec_page_2.json"
        assert second_golden.is_file()
        second_meta = json.loads(second_golden.read_text(encoding="utf-8"))["_meta"]
        assert second_meta["labelled_blind"] is False

        second_source = directory / "dec_page_2.extracted.json"
        original_files = [second_source, directory / "dec_page_2.pdf"]
        timestamps = [path.stat().st_mtime_ns for path in original_files]
        second_replace = client.post(
            f"/admin/evaluation-corpus/jobs/{second_job_uuid}/save",
            data=_label_form(
                admin.csrf_token, insured_name="Replaced Second Fixture", replace="on"
            ),
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert second_replace.status_code == 303
        assert timestamps == [path.stat().st_mtime_ns for path in original_files]
        assert pdf_path.read_bytes() == first_pdf_before
        assert golden_path.read_bytes() == first_golden_before
        assert (
            json.loads(second_golden.read_text(encoding="utf-8"))["policy"]["insured_name"]
            == "Replaced Second Fixture"
        )

        second_meta = json.loads(second_golden.read_text(encoding="utf-8"))["_meta"]
        assert (second_meta["labelled_blind"], second_meta["revised"]) == (False, True)

        after = client.get(f"/admin/evaluation-corpus/jobs/{job_uuid}")
        assert after.status_code == 200
        assert 'value="Labelled Name LLC"' in after.text
        assert 'value="REVIEW" selected' in after.text
        assert after.text.count('value="none" selected') == 2
        assert "Corpus Fixture" not in after.text
        with UnitOfWork(client.app.state.runtime.engine) as uow:
            assert uow.session.query(Policy).count() == 0

    assert manifest.read_bytes() == manifest_before


def test_invalid_or_stale_corpus_edits_preserve_saved_case(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-validation.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(*args, **kwargs):
        return (
            {
                "document_type": "declarations_page",
                "policy": {"insured_name": "Example"},
                "coverages": [],
                "extractable": True,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        job_uuid = _upload_corpus_job(client, admin, carrier="progressive")
        url = f"/admin/evaluation-corpus/jobs/{job_uuid}"
        headers = {"X-CSRF-Token": admin.csrf_token, "HX-Request": "true"}
        form = _label_form(admin.csrf_token, golden_version="")
        invalid = {
            **form,
            "section_coverages": "listed",
            "coverages.0.coverage_code": "COMP",
            "coverages.0.deductible": "invalid",
        }
        for action in ("compare", "save"):
            result = client.post(f"{url}/{action}", data=invalid, headers=headers)
            assert result.status_code == 422
            assert "Coverages 1 deductible" in result.text
            assert "Pipeline outcome" not in result.text
            bad_outcome = client.post(
                f"{url}/{action}", data={**form, "expected_disposition": "invalid"}, headers=headers
            )
            assert bad_outcome.status_code == 422
        # An untouched form, or one with a section nobody checked, is not a golden.
        untouched = client.post(
            f"{url}/save", data={"_csrf": admin.csrf_token, "golden_version": ""}, headers=headers
        )
        assert untouched.status_code == 422
        for section in ("Policy", "Vehicles", "Coverages", "Expected disposition"):
            assert f"<div>{section} ·" in untouched.text
        for change in (
            {"section_vehicles": ""},
            {"section_vehicles": "listed"},
            {"vehicles.0.vin": "1" * 17},
            {"expected_disposition": ""},
            {"effective_date": "soon"},
        ):
            assert (
                client.post(f"{url}/save", data={**form, **change}, headers=headers).status_code
                == 422
            )
        assert not list((tmp_path / "private-corpus").rglob("*.json"))
        saved = client.post(f"{url}/save", data=form, headers=headers)
        assert saved.status_code == 204
        assert saved.headers["HX-Redirect"] == "/admin/evaluation-corpus?all_saved=1"
        golden = tmp_path / "private-corpus" / "progressive" / "declarations_page" / "dec_page.json"
        before = golden.read_bytes()
        for action in ("compare", "save"):
            stale = client.post(
                f"{url}/{action}",
                data={**form, "insured_name": "Old", "replace": "1"},
                headers=headers,
            )
            assert stale.status_code == 409
            assert "Reopen" in stale.text
        assert golden.read_bytes() == before
        golden.write_text('{"policy":{"insured_name":"Wrong case"}}', encoding="utf-8")
        reopened = client.get(url)
        assert "missing or changed" in reopened.text
        assert "Wrong case" not in reopened.text


def test_a_golden_in_the_earlier_format_is_labelled_again_from_a_blank_form(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-earlier.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(*args, **kwargs):
        return (
            {"document_type": "declarations_page", "policy": {"insured_name": "Pipeline Copy"}},
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        job_uuid = _upload_corpus_job(client, admin, carrier="progressive")
        url = f"/admin/evaluation-corpus/jobs/{job_uuid}"
        headers = {"X-CSRF-Token": admin.csrf_token}
        client.post(f"{url}/save", data=_label_form(admin.csrf_token), headers=headers)
        golden = tmp_path / "private-corpus" / "progressive" / "declarations_page" / "dec_page.json"
        golden.write_text(
            json.dumps({"_meta": {"carrier": "progressive"}, "policy": {"insured_name": "Copied"}}),
            encoding="utf-8",
        )
        with UnitOfWork(client.app.state.runtime.engine) as uow:
            job = uow.session.query(Job).filter_by(job_uuid=job_uuid).one()
            digest = hashlib.sha256(golden.read_bytes()).hexdigest()
            job.result_summary_json = {**job.result_summary_json, "corpus_golden_sha256": digest}
            uow.commit()

        page = client.get(url)
        assert "earlier format" in page.text
        assert 'name="insured_name" value=""' in page.text
        assert "Copied" not in page.text
        assert 'value="listed" checked' not in page.text

        saved = client.post(
            f"{url}/save",
            data=_label_form(admin.csrf_token, replace="1"),
            headers=headers,
            follow_redirects=False,
        )
        assert saved.status_code == 303
        meta = json.loads(golden.read_text(encoding="utf-8"))["_meta"]
        assert meta["schema_version"] == 2
        assert (meta["labelled_blind"], meta["revised"]) == (False, False)


def test_corpus_can_label_a_non_extractable_snapshot(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-block.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(*args, **kwargs):
        return (
            {"document_type": "declarations_page", "extractable": False},
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        job_uuid = _upload_corpus_job(client, admin, carrier="progressive")
        url = f"/admin/evaluation-corpus/jobs/{job_uuid}"
        page = client.get(url)
        assert page.status_code == 200
        saved = client.post(
            f"{url}/save",
            data=_label_form(admin.csrf_token, expected_disposition="BLOCK"),
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        golden = tmp_path / "private-corpus" / "progressive" / "declarations_page" / "dec_page.json"
        payload = json.loads(golden.read_text(encoding="utf-8"))
        assert payload["_meta"]["expected_disposition"] == "BLOCK"
        assert "extractable" not in payload
        with UnitOfWork(client.app.state.runtime.engine) as uow:
            assert uow.session.query(Policy).count() == 0


def test_corpus_save_moves_on_to_the_next_document_to_review(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-next.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(self, file_bytes, api_key, **kwargs):
        return (
            {
                "document_type": "declarations_page",
                "policy": {"insured_name": "Corpus Fixture", "policy_number": "CORPUS-1"},
                "coverages": [],
                "extractable": True,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)

    def _save(client, job_uuid):
        return client.post(
            f"/admin/evaluation-corpus/jobs/{job_uuid}/save",
            data=_label_form(admin.csrf_token),
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        first = _upload_corpus_job(client, admin, filename="first.pdf")
        second = _upload_corpus_job(client, admin, filename="second.pdf")
        assert first != second

        # The queue is newest first, so the older upload follows the newer one.
        saved_second = _save(client, second)
        assert saved_second.status_code == 303
        assert saved_second.headers["location"] == (
            f"/admin/evaluation-corpus/jobs/{first}?previous_saved=1"
        )
        next_page = client.get(saved_second.headers["location"])
        assert next_page.status_code == 200
        assert "Saved the previous document to the corpus." in next_page.text
        assert 'class="corpus-review-page"' in next_page.text

        # Saving again skips documents that are already saved.
        saved_first = _save(client, first)
        assert saved_first.headers["location"] == "/admin/evaluation-corpus?all_saved=1"
        queue = client.get(saved_first.headers["location"])
        assert "Every extracted document in the queue is now saved" in queue.text


def test_corpus_save_skips_documents_whose_files_expired(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-expired.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def _patched(self, file_bytes, api_key, **kwargs):
        return (
            {
                "document_type": "declarations_page",
                "policy": {"insured_name": "Corpus Fixture", "policy_number": "CORPUS-1"},
                "coverages": [],
                "extractable": True,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    engine = init_db(str(db_path))
    admin = _session(engine, role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        oldest = _upload_corpus_job(client, admin, filename="oldest.pdf")
        expired = _upload_corpus_job(client, admin, filename="expired.pdf")
        newest = _upload_corpus_job(client, admin, filename="newest.pdf")

        # Past the artifact TTL the job stays succeeded, but its PDF and
        # snapshot are gone, so it can no longer be reviewed.
        with UnitOfWork(engine) as uow:
            job = uow.session.query(Job).filter_by(job_uuid=expired).one()
            for artifact in uow.session.query(Artifact).filter_by(job_id=job.id):
                artifact.expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
            uow.commit()

        saved = client.post(
            f"/admin/evaluation-corpus/jobs/{newest}/save",
            data=_label_form(admin.csrf_token),
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert saved.headers["location"] == (
            f"/admin/evaluation-corpus/jobs/{oldest}?previous_saved=1"
        )


def test_corpus_private_save_without_env_fails(monkeypatch, tmp_path):
    db_path = tmp_path / "corpus-private.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", raising=False)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    settings = _settings(extraction_jobs_inline_enabled=True)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/admin/evaluation-corpus")
        upload = client.post(
            "/admin/evaluation-corpus/uploads",
            data=_intake_form(admin.csrf_token, "private-root-missing"),
            files={"file": ("x.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": admin.csrf_token},
        )

    assert page.status_code == 200
    assert "Private corpus upload is unavailable" in page.text
    assert 'action="/admin/evaluation-corpus/uploads"' not in page.text
    assert upload.status_code == 400
    assert upload.json()["error_code"] == "validation.failed"
    payload = upload.json()
    blob = json.dumps(payload)
    assert "EXTRACTION_PRIVATE_ACCURACY_ROOT" in blob


def test_the_comparison_shows_the_outcome_the_evaluation_would_score():
    from core.application.evaluation_corpus import label_from_form
    from modules.extraction.evaluation.live_runner import _case_disposition
    from policyextract.testing import demo_result
    from web.presenters.evaluation_corpus import present_corpus_comparison

    payload = demo_result().payload
    label = label_from_form([("expected_disposition", "REVIEW")], complete=False)

    comparison = present_corpus_comparison(extracted=payload, label=label, carrier="default")

    assert comparison.outcome == _case_disposition(payload, None) == "PASS"
    assert comparison.expected_outcome == "REVIEW"
