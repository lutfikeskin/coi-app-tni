from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import pymupdf
from fastapi.testclient import TestClient

from core.application.evaluation_collection import import_collection
from core.application.evaluation_collection_review import load_case
from core.application.evaluation_corpus import iter_private_fixtures
from core.application.web_sessions import WebSessionService
from core.database import AppUser, ExtractionRun, init_db
from core.platform.unit_of_work import UnitOfWork
from modules.extraction.identifier_detection import KINDS
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings(**overrides) -> WebSettings:
    values = {
        "environment": "development",
        "public_origin": "http://testserver",
        "allowed_hosts": ("testserver",),
        "gemini_api_key": "test-key",
        "extraction_jobs_inline_enabled": True,
    }
    values.update(overrides)
    return WebSettings(**values)


def _session(engine, *, role: str, email: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _pdf_bytes(page_count: int = 1) -> bytes:
    document = pymupdf.open()
    try:
        for page_number in range(1, page_count + 1):
            page = document.new_page()
            page.insert_text(
                (72, 72),
                f"synthetic declarations page {page_number} commercial auto",
            )
        return document.tobytes()
    finally:
        document.close()


def _register_collection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    page_count: int = 1,
    collection: str = "review_batch",
):
    source = tmp_path / f"{collection}-source"
    root = tmp_path / f"{collection}-private"
    source.mkdir()
    content = _pdf_bytes(page_count)
    (source / "synthetic.pdf").write_bytes(content)
    import_collection(
        source,
        collection,
        env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(root)},
    )
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(root))
    manifest = json.loads(
        (root / "_collections" / collection / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    case_id = manifest["cases"][0]["case_id"]
    return root, content, case_id, load_case(collection, case_id)


def _add_protection_run(root: Path, case: dict, content: bytes, *, label: str = "synthetic"):
    protected_reference = f"_collections/{case['collection']}/runs/{label}/protected.pdf"
    protected_path = root / protected_reference
    protected_path.parent.mkdir(parents=True, exist_ok=True)
    protected_path.write_bytes(content)
    report_path = protected_path.parent / "report.json"
    report_path.write_text(
        json.dumps(
            {
                "created_at": "2026-09-20T00:00:00+00:00",
                "totals": {"cases": 1},
                "results": [
                    {
                        "case_id": case["entry"]["case_id"],
                        "document_sha256": case["entry"]["document_sha256"],
                        "status": "protected",
                        "protected_reference": protected_reference,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def _patch_provider(monkeypatch, calls: list[bytes]):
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
        calls.append(file_bytes)
        run = ExtractionRun(
            correlation_id=correlation_id or "collection-extract",
            document_sha256=hashlib.sha256(file_bytes).hexdigest(),
            status="succeeded",
            started_at=datetime.now(timezone.utc).replace(tzinfo=None),
            completed_at=datetime.now(timezone.utc).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "declarations_page",
                "policy": {
                    "insured_name": "Synthetic Extracted Name",
                    "policy_number": "SYNTHETIC-POLICY",
                    "carrier_name": "Synthetic Carrier",
                },
                "coverages": [],
                "extractable": True,
            },
            {"source": "synthetic-test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)


def _collection_form(admin, case: dict, **overrides):
    values = {
        "_csrf": admin.csrf_token,
        "version": case["version"],
        "policy_type": "commercial_auto",
        "document_type": "declarations_page",
        "carrier": "synthetic_carrier",
        "provider_confirmed": "1",
    }
    values.update(overrides)
    return values


def test_collection_routes_are_private_to_admin_and_block_operator_reads_and_pii(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "collection-auth.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    root, content, case_id, _case = _register_collection(tmp_path, monkeypatch)
    engine = init_db(str(db_path))
    operator = _session(engine, role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = [
            client.get("/admin/evaluation-corpus/collections/review_batch"),
            client.get(
                f"/admin/evaluation-corpus/collections/review_batch/{case_id}/document/original"
            ),
            client.get(
                f"/admin/evaluation-corpus/collections/review_batch/{case_id}/page/original"
            ),
            client.post(
                f"/admin/evaluation-corpus/collections/review_batch/{case_id}/pii",
                data={"page": "1"},
            ),
        ]
        client.cookies.set("coi_session", operator.raw_token)
        operator_responses = [
            client.get("/admin/evaluation-corpus/collections/review_batch"),
            client.get(
                f"/admin/evaluation-corpus/collections/review_batch/{case_id}/document/original"
            ),
            client.get(
                f"/admin/evaluation-corpus/collections/review_batch/{case_id}/page/original"
            ),
            client.post(
                f"/admin/evaluation-corpus/collections/review_batch/{case_id}/pii",
                data={"page": "1"},
            ),
        ]

    assert [response.status_code for response in anonymous] == [401] * 4
    assert [response.status_code for response in operator_responses] == [403] * 4
    assert (root / "_collections" / "review_batch").is_dir()
    assert content.startswith(b"%PDF")


def test_admin_can_list_and_render_original_and_protected_pages_without_provider_call(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "collection-read.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    root, content, case_id, case = _register_collection(tmp_path, monkeypatch)
    _add_protection_run(root, case, content)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    calls: list[bytes] = []

    def _unexpected_provider(*args, **kwargs):
        calls.append(b"provider-called")
        raise AssertionError("GET collection routes must not invoke extraction")

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _unexpected_provider)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        listing = client.get("/admin/evaluation-corpus/collections/review_batch")
        detail = client.get(
            f"/admin/evaluation-corpus/collections/review_batch/{case_id}"
        )
        original = client.get(
            f"/admin/evaluation-corpus/collections/review_batch/{case_id}/document/original"
        )
        protected_png = client.get(
            f"/admin/evaluation-corpus/collections/review_batch/{case_id}/page/protected",
            params={"run": "synthetic"},
        )

    assert listing.status_code == detail.status_code == 200
    assert case_id in listing.text
    assert "synthetic.pdf" in detail.text
    assert original.status_code == 200
    assert original.content == content
    assert protected_png.status_code == 200
    assert protected_png.headers["content-type"].startswith("image/png")
    assert protected_png.content.startswith(b"\x89PNG")
    for response in (listing, detail, original, protected_png):
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == []


def test_pii_post_requires_csrf_persists_partial_review_and_rejects_stale_version(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "collection-pii.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _root, _content, case_id, case = _register_collection(tmp_path, monkeypatch)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    endpoint = f"/admin/evaluation-corpus/collections/review_batch/{case_id}/pii"
    form = {
        "_csrf": admin.csrf_token,
        "version": case["version"],
        "page": "1",
        "categories": KINDS[0],
        "verdict": "pending",
    }

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        missing_csrf = client.post(endpoint, data={"version": case["version"], "page": "1"})
        saved = client.post(
            endpoint,
            data=form,
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        stale = client.post(
            endpoint,
            data=form,
            headers={"X-CSRF-Token": admin.csrf_token},
        )

    assert missing_csrf.status_code == 403
    assert saved.status_code == 303
    assert stale.status_code == 409
    updated = load_case("review_batch", case_id)
    assert updated["pii"]["review_status"] == "human_review_in_progress"
    assert updated["metadata"]["pii_review_status"] == "human_review_in_progress"


def test_extract_requires_provider_confirmation_and_rejects_oversized_case_before_provider(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "collection-limit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _root, _content, case_id, case = _register_collection(
        tmp_path, monkeypatch, page_count=11, collection="large_batch"
    )
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    calls: list[bytes] = []
    _patch_provider(monkeypatch, calls)
    endpoint = f"/admin/evaluation-corpus/collections/large_batch/{case_id}/extract"

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        unconfirmed = client.post(
            endpoint,
            data=_collection_form(admin, case, provider_confirmed="0"),
        )
        oversized = client.post(
            endpoint,
            data=_collection_form(admin, case),
        )

    assert unconfirmed.status_code == 400
    assert "provider extraction" in unconfirmed.json()["message"]
    assert oversized.status_code == 400
    assert "page extraction limit" in oversized.json()["message"]
    assert calls == []


def test_collection_extract_draft_approval_and_idempotent_repeat(monkeypatch, tmp_path):
    db_path = tmp_path / "collection-extract.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    root, content, case_id, case = _register_collection(tmp_path, monkeypatch)
    admin = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    calls: list[bytes] = []
    _patch_provider(monkeypatch, calls)
    endpoint = f"/admin/evaluation-corpus/collections/review_batch/{case_id}/extract"
    extract_form = _collection_form(admin, case)
    original_before = content

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        extracted = client.post(endpoint, data=extract_form, follow_redirects=False)
        assert extracted.status_code == 303
        job_uuid = extracted.headers["location"].rsplit("/", 1)[-1]

        editor = client.get(extracted.headers["location"])
        assert editor.status_code == 200
        assert 'name="collection_version"' in editor.text

        repeated = client.post(endpoint, data=extract_form, follow_redirects=False)
        assert repeated.status_code == 303
        assert repeated.headers["location"].endswith(job_uuid)
        assert len(calls) == 1

        draft_case = load_case("review_batch", case_id)
        save_draft = client.post(
            f"/admin/evaluation-corpus/jobs/{job_uuid}/save",
            data={
                "_csrf": admin.csrf_token,
                "collection_version": draft_case["version"],
                "insured_name": "Synthetic Edited Draft",
            },
            follow_redirects=False,
        )
        assert save_draft.status_code == 303
        assert save_draft.headers["location"].endswith("?saved=1")

        saved_case = load_case("review_batch", case_id)
        assert saved_case["draft"]["review_status"] == "pending"
        assert saved_case["draft"]["payload"]["policy"]["insured_name"] == "Synthetic Edited Draft"
        assert saved_case["golden"] is None
        assert saved_case["original"].read_bytes() == original_before
        assert all(pdf != saved_case["original"] for pdf, _golden in iter_private_fixtures(root))

        reloaded = client.get(f"/admin/evaluation-corpus/jobs/{job_uuid}?saved=1")
        assert reloaded.status_code == 200
        assert "Synthetic Edited Draft" in reloaded.text

        approval_case = load_case("review_batch", case_id)
        missing_confirmation = client.post(
            f"/admin/evaluation-corpus/jobs/{job_uuid}/save",
            data={
                "_csrf": admin.csrf_token,
                "collection_version": approval_case["version"],
                "insured_name": "Synthetic Approved Reference",
                "approve_reference": "1",
            },
        )
        assert missing_confirmation.status_code == 400
        assert "Confirm" in missing_confirmation.json()["message"]

        approval_case = load_case("review_batch", case_id)
        approved = client.post(
            f"/admin/evaluation-corpus/jobs/{job_uuid}/save",
            data={
                "_csrf": admin.csrf_token,
                "collection_version": approval_case["version"],
                "insured_name": "Synthetic Approved Reference",
                "approve_reference": "1",
                "reference_checked": "1",
            },
            follow_redirects=False,
        )
        assert approved.status_code == 303

    final_case = load_case("review_batch", case_id)
    assert final_case["metadata"]["extraction_review_status"] == "human_verified"
    assert final_case["golden"]["_meta"]["extraction_review_status"] == "human_verified"
    assert (final_case["original"], final_case["golden_path"]) in list(
        iter_private_fixtures(root)
    )
    assert (final_case["original"], final_case["golden_path"]) not in list(
        iter_private_fixtures(root, heldout_only=True)
    )
