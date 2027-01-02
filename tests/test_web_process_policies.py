from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from io import BytesIO

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.extraction_jobs import ExtractionJobExecutor, ExtractionJobService
from core.application.job_operations import JobOperationsService
from core.application.malware_scan import AllowAllMalwareScanner
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_revision_backfill import (
    BACKFILL_CHANGE_KIND,
    BACKFILL_SOURCE_SYSTEM,
)
from core.application.policy_revisions import PolicyRevisionService
from core.application.web_sessions import WebSessionService
from core.audit import AuditActor
from core.canonical_policy import (
    SOURCE_KIND_IMPORT,
    SourceProvenance,
    snapshot_from_policy_projection,
)
from core.database import (
    Account,
    AppUser,
    Customer,
    ExtractionRun,
    Party,
    Policy,
    PolicyEndorsement,
    PolicyRevision,
    PolicyTransaction,
    init_db,
)
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.presenters.process_policies import process_policies_workflow_step
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

FORBIDDEN_PAYLOAD_MARKERS = (
    "%PDF",
    "raw_model",
    "model_response",
    "webhook",
    "api_key",
    "GEMINI_API_KEY",
)


def _settings(**overrides) -> WebSettings:
    values = {
        "environment": "development",
        "public_origin": "http://testserver",
        "allowed_hosts": ("testserver",),
        # The runtime takes the provider key from WebSettings, not the process
        # environment, so inline-executor tests must supply it here.
        "gemini_api_key": "test-key",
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


def _seed_run(
    engine,
    *,
    correlation_id: str = "corr-process-1",
    actor_email: str | None = None,
) -> int:
    sha = "a" * 64
    with UnitOfWork(engine) as uow:
        actor_user_id = None
        if actor_email is not None:
            actor_user_id = int(uow.session.query(AppUser).filter_by(email=actor_email).one().id)
        run = ExtractionRun(
            correlation_id=correlation_id,
            document_sha256=sha,
            actor_user_id=actor_user_id,
            requested_policy_type="AL",
            resolved_policy_type="AL",
            document_type="policy",
            extraction_goal="extract",
            routing_source="classifier",
            source="live",
            status="succeeded",
            contract_version="test-contract",
            routing_model="routing-model",
            extraction_model="extraction-model",
            config_fingerprint="fp-test",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            duration_ms=1500,
            input_tokens=10,
            cached_input_tokens=2,
            output_tokens=4,
            total_tokens=14,
            cost=0.0123,
            retry_count=0,
            steps_json=[{"name": "extract", "status": "ok"}],
            quality_flags_json=["low_confidence"],
        )
        uow.session.add(run)
        uow.session.flush()
        run_id = int(run.id)
        uow.commit()
        return run_id


def _blank_pdf(*, width: int = 72, height: int = 72) -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=height)
    writer.write(buffer)
    return buffer.getvalue()


def _empty_validation_metadata() -> dict:
    """Represent the M9 zero-finding metadata in provider test doubles."""
    return {
        "findings": [],
        "summary": {
            "total_count": 0,
            "severity_counts": {"ERROR": 0, "WARNING": 0},
            "reason_code_counts": {},
        },
    }


def _csrf_and_idempotency(html: str) -> tuple[str, str | None]:
    csrf = re.search(r'name="_csrf" value="([^"]+)"', html)
    idem = re.search(r'name="idempotency_key" value="([^"]+)"', html)
    assert csrf
    return csrf.group(1), idem.group(1) if idem else None


def _state_token_from_html(html: str) -> str:
    match = re.search(r'name="expected_state_token" value="([^"]+)"', html)
    assert match, "expected expected_state_token input in page"
    return match.group(1)


def _job_uuid_from_html(html: str) -> str:
    match = re.search(r"/policies/process/jobs/([a-f0-9\-]+)", html)
    assert match, "expected job href in page"
    return match.group(1)


def _job_uuids_from_html(html: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"/policies/process/jobs/([a-f0-9\-]+)", html)))


def test_coi_review_selection_and_final_validation_http(monkeypatch, tmp_path):
    from tests.test_extraction_jobs import _execute_with_payload, _seed_user_and_job

    db_path = tmp_path / "coi-selection-http.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="coi-http-create")
    payload = {
        "classification": {"policy_type": "unknown", "document_type": "certificate_of_insurance"},
        "policy_data_source": "coi_summary",
        "policy": {},
        "coi_summary": {
            "insured": {"name": "HTTP Fleet"},
            "policies": [
                {
                    "policy_number": "HTTP-AUTO",
                    "carrier_name": "Auto Carrier",
                    "policy_type": "commercial_auto",
                    "effective_date": "01/01/2026",
                    "expiration_date": "01/01/2027",
                    "limits": {"liability_limit": "$1,000,000"},
                },
                {
                    "policy_number": "HTTP-GL",
                    "carrier_name": "GL Carrier",
                    "policy_type": "general_liability",
                    "limits": {"gl_occurrence_limit": "$2,000,000"},
                },
            ],
        },
    }
    _execute_with_payload(engine, store, job_uuid, payload)
    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"{path}/review")
        assert page.status_code == 200
        assert 'name="selected_coi_policy_key"' not in page.text
        assert "multiple policies" in page.text
        response = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": _state_token_from_html(page.text),
                "idempotency_key": "coi-http-save",
            },
        )
        assert response.status_code == 400
        assert response.headers["content-type"].startswith("text/html")
        assert "multiple policies" in response.text
        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0


def test_vehicle_assignment_required_before_review_save(monkeypatch, tmp_path):
    from tests.test_extraction_jobs import (
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )

    db_path = tmp_path / "vehicle-review.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="vehicle-review")
    payload = _saveable_payload()
    payload["classification"]["document_type"] = "memorandum"
    payload["policy"].update(policy_type="commercial_auto", document_type="memorandum")
    vins = ["1" * 17, "2" * 17]
    payload["vehicles"] = [
        {"vin": vin, "make": "Test", "model": "Demo", "year": 2024} for vin in vins
    ]
    payload["coverages"] = [
        {
            "coverage_code": "COMP",
            "deductible": 1000,
            "family": "physical_damage",
            "limits": {},
            "limit_structure": "deductible_only",
        }
    ]
    _execute_with_payload(engine, store, job_uuid, payload)
    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"{path}/review")
        assert page.status_code == 200
        assert "Which vehicle is covered?" in page.text
        assert "Copy to another vehicle" in page.text
        assert all(f'<option value="{vin}"' in page.text for vin in vins)
        base = {
            "_csrf": session.csrf_token,
            "expected_draft_version": "0",
            "expected_state_token": _state_token_from_html(page.text),
            "coverages_present": "1",
            "vehicles_present": "1",
            "vehicles.0.vin": vins[0],
            "vehicles.1.vin": vins[1],
            "coverages.0.coverage_code": "COMP",
            "coverages.0.deductible": "1000",
            "coverages.0.vehicle_vin": "",
        }
        draft = client.post(f"{path}/review/draft", data=base)
        assert draft.status_code == 200
        base["expected_draft_version"] = "1"
        base["expected_state_token"] = _state_token_from_html(draft.text)
        blocked = client.post(f"{path}/save", data={**base, "idempotency_key": "missing-link"})
        assert blocked.status_code == 400
        assert "Choose the vehicle covered by this row" in blocked.text
        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0
        saved = client.post(
            f"{path}/save",
            data={**base, "idempotency_key": "confirmed", "coverages.0.vehicle_vin": vins[1]},
            follow_redirects=False,
        )
        assert saved.status_code == 303
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        assert [(row.vehicle.vin, row.deductible) for row in policy.coverages] == [(vins[1], 1000)]


def test_the_only_vehicle_is_chosen_for_the_reviewer(monkeypatch, tmp_path):
    from tests.test_extraction_jobs import (
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )

    db_path = tmp_path / "sole-vehicle-review.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="sole-vehicle-review")
    payload = _saveable_payload()
    payload["classification"].update(policy_type="commercial_auto", document_type="memorandum")
    payload["policy"].update(policy_type="commercial_auto", document_type="memorandum")
    vin = "1" * 17
    payload["vehicles"] = [{"vin": vin, "make": "Test", "model": "Demo", "year": 2024}]
    payload["coverages"] = [
        {
            "coverage_code": code,
            "deductible": deductible,
            "family": "physical_damage",
            "limits": {},
            "limit_structure": "deductible_only",
        }
        for code, deductible in (("COMP", None), ("COLL", 500))
    ]
    _execute_with_payload(engine, store, job_uuid, payload)
    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"{path}/review")
        assert page.status_code == 200
        assert page.text.count(f'<option value="{vin}" selected>') == 2
        # The missing deductible is shown on its own row.
        assert 'id="coverage-error-0-deductible"' in page.text
        assert 'id="coverage-error-1-deductible"' not in page.text
        saved = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_draft_version": "0",
                "expected_state_token": _state_token_from_html(page.text),
                "idempotency_key": "sole-vehicle",
                "coverages_present": "1",
                "coverages.0.coverage_code": "COMP",
                "coverages.0.deductible": "1000",
                "coverages.0.vehicle_vin": "",
            },
            follow_redirects=False,
        )
        assert saved.status_code == 303
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        assert [(row.vehicle.vin, row.deductible) for row in policy.coverages] == [(vin, 1000)]


def test_old_limit_draft_requires_explicit_structured_replacement(monkeypatch, tmp_path):
    from core.application.extraction_jobs import ExtractionJobService
    from core.application.job_operations import JobOperationsService
    from tests.test_extraction_jobs import (
        _actor,
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )

    db_path = tmp_path / "old-limit-draft.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="old-draft")
    payload = _saveable_payload()
    payload["policy"]["liability_limit"] = "$1,000,000"
    _execute_with_payload(engine, store, job_uuid, payload)
    old_draft = {
        "policy_overrides": {"liability_limit": "$2,000,000", "insured_city": "Saved City"},
        "collection_flags": {"drivers": True},
        "driver_drafts": [{"full_name": "Saved Driver", "license_number": "", "is_excluded": ""}],
        "match_meta": {"commercial_owner_name": "Saved Owner"},
    }
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=_actor())
        service._write_review_draft_artifact(
            JobOperationsService(uow.session).get(job_uuid), old_draft, version=1
        )
        uow.commit()
    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"{path}/review")
        assert 'name="liability_limit"' not in page.text
        assert "data-review-draft-autosave" not in page.text
        assert "$2,000,000" in page.text and "Save revised draft" in page.text
        assert "Save to the Database" not in page.text
        base = {
            "_csrf": session.csrf_token,
            "expected_draft_version": "1",
            "expected_state_token": _state_token_from_html(page.text),
            "coverages_present": "1",
            "coverages.0.coverage_code": "AUTO_LIAB_CSL",
            "coverages.0.combined_single_limit": "2000000",
        }
        assert (
            client.post(f"{path}/save", data={**base, "idempotency_key": "blocked"}).status_code
            == 400
        )
        assert client.post(f"{path}/review/draft", data=base).status_code == 422
        replacement = {**base, "replace_legacy_limit_edits": "1"}
        assert (
            client.post(
                f"{path}/review/draft", data={**replacement, "expected_draft_version": "0"}
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"{path}/review/draft",
                data={**replacement, "coverages.0.combined_single_limit": "1-2m"},
            ).status_code
            == 422
        )
        with UnitOfWork(engine) as uow:
            service = ExtractionJobService(uow.session, store, actor=_actor())
            assert (
                service._load_review_draft_payload(JobOperationsService(uow.session).get(job_uuid))
                == old_draft
            )
            assert uow.session.query(Policy).count() == 0
        revised = client.post(f"{path}/review/draft", data=replacement)
        assert revised.status_code == 200
        assert "data-review-draft-autosave" in revised.text
        assert "Save to the Database" in revised.text
        assert 'name="liability_limit"' not in revised.text
        assert (
            client.post(
                f"{path}/save",
                data={
                    "_csrf": session.csrf_token,
                    "idempotency_key": "old-form",
                    "liability_limit": "3000000",
                },
            ).status_code
            == 400
        )
        with UnitOfWork(engine) as uow:
            service = ExtractionJobService(uow.session, store, actor=_actor())
            draft = service._load_review_draft_payload(
                JobOperationsService(uow.session).get(job_uuid)
            )
            assert draft["policy_overrides"] == {"insured_city": "Saved City"}
            assert draft["driver_drafts"] == old_draft["driver_drafts"]
            assert draft["match_meta"] == old_draft["match_meta"]
        saved = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "revised-save",
                "expected_state_token": _state_token_from_html(revised.text),
            },
            follow_redirects=False,
        )
        assert saved.status_code == 303
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        assert policy.coverages[0].combined_single_limit == 2000000
        assert policy.insured_city == "Saved City"


def test_anonymous_process_policies_is_unauthorized(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "process-anon.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/policies/process")

    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"


def test_authenticated_without_policy_write_is_forbidden(monkeypatch, tmp_path):
    db_path = tmp_path / "process-forbidden.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setattr(
        "core.application.context.capabilities_for_role",
        lambda role: frozenset(),
    )
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/policies/process")

    assert response.status_code == 403
    assert response.json()["error_code"] == "auth.missing_capability"


def test_operator_empty_process_policies_list(monkeypatch, tmp_path):
    db_path = tmp_path / "process-empty.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/policies/process")

    assert response.status_code == 200
    assert "No extraction runs yet" in response.text
    assert "Enter a policy manually" in response.text
    assert "Upload & Extract" not in response.text
    assert "Durable web upload is disabled" in response.text
    for marker in FORBIDDEN_PAYLOAD_MARKERS:
        assert marker not in response.text


def test_manual_policy_entry_validates_and_persists(monkeypatch, tmp_path):
    db_path = tmp_path / "process-manual-entry.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    sync_requests: list[object] = []
    monkeypatch.setattr(
        "web.routes.process_policies.queue_changed_sync_after_save", sync_requests.append
    )

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process/manual")
        assert page.status_code == 200
        assert "Manual policy entry" in page.text
        assert 'name="policy_number"' in page.text
        assert 'name="insured_name"' in page.text

        invalid = client.post(
            "/policies/process/manual",
            data={"_csrf": session.csrf_token, "policy_number": ""},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert invalid.status_code == 422
        assert "Policy number and insured name are required." in invalid.text
        assert 'name="policy_number"' in invalid.text
        assert 'name="insured_name"' in invalid.text
        assert sync_requests == []

        saved = client.post(
            "/policies/process/manual",
            data={
                "_csrf": session.csrf_token,
                "policy_number": "MANUAL-HTTP-1",
                "insured_name": "Manual HTTP Insured",
                "carrier_name": "Manual Carrier",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "policy_type": "commercial_auto",
                "classification_confidence": "high",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert saved.headers["location"].startswith("/policies/process?manual_saved=1&policy_id=")
        # A new policy asks the worker for a changed-only Bitrix sync.
        assert len(sync_requests) == 1

        completed = client.get(saved.headers["location"])
        assert completed.status_code == 200
        assert "Manual policy saved." in completed.text

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="MANUAL-HTTP-1").one()
        assert policy.insured_name == "Manual HTTP Insured"
        assert policy.carrier_name == "Manual Carrier"
        assert policy.effective_date.isoformat() == "2026-01-01"
        assert policy.expiration_date.isoformat() == "2027-01-01"
        assert policy.policy_type == "commercial_auto"
        assert policy.classification_confidence == "high"


def test_endorsement_review_save_creates_parent_linked_transaction(monkeypatch, tmp_path):
    db_path = tmp_path / "process-endorsement-save.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    with UnitOfWork(engine) as uow:
        parent = Policy(
            policy_number="ENDORSE-HTTP-PARENT",
            insured_name="Endorsement Parent LLC",
            carrier_name="Parent Carrier",
        )
        uow.session.add(parent)
        uow.commit()
        parent_id = int(parent.id)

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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-endorsement",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "endorsement",
                "policy_data_source": "endorsement_summary",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "endorsement",
                },
                "endorsement": {
                    "parent_policy_number": "ENDORSE-HTTP-PARENT",
                    "endorsement_type": "vehicle_add",
                    "endorsement_form_number": "CA 20 01",
                    "effective_date": "2026-02-01",
                    "changes_summary": "Added vehicle 42.",
                },
                "_extraction_run_id": int(run.id),
                "_source_document_sha256": sha,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, upload_idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": upload_idem},
            files={"file": ("endorsement.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert upload.status_code == 303
        _loc_e = upload.headers["location"]
        if _loc_e.startswith("/policies/process?uploaded="):
            _qe = client.get("/policies/process")
            import re as _re_e

            _mme = _re_e.search(r"/policies/process/jobs/([a-f0-9\-]+)", _qe.text)
            assert _mme, "expected job href"
            job_path = f"/policies/process/jobs/{_mme.group(1)}"
        else:
            job_path = _loc_e

        review = client.get(f"{job_path}/review")
        assert review.status_code == 200
        assert "Endorsement" in review.text
        assert "Endorsements are saved read-only and linked to their parent policy." in review.text
        assert "ENDORSE-HTTP-PARENT" in review.text
        assert 'name="insured_name"' not in review.text
        _, save_idem = _csrf_and_idempotency(review.text)
        assert save_idem

        saved = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": save_idem,
                "expected_state_token": _state_token_from_html(review.text),
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert "saved=1" in saved.headers["location"]
        assert saved.headers["location"].startswith("/policies/process?")

    with UnitOfWork(engine) as uow:
        parent = uow.session.query(Policy).filter_by(id=parent_id).one()
        assert uow.session.query(Policy).count() == 1
        endorsement = uow.session.query(PolicyEndorsement).one()
        transaction = uow.session.query(PolicyTransaction).one()
        assert endorsement.parent_policy_id == parent_id
        assert endorsement.parent_policy_number == "ENDORSE-HTTP-PARENT"
        assert endorsement.endorsement_type == "vehicle_add"
        assert transaction.transaction_type == "endorsement"
        assert transaction.policy_term_id == parent.policy_term_id
        assert transaction.raw_payload["endorsement_id"] == endorsement.id


def test_upload_policy_type_is_constrained_and_validated(monkeypatch, tmp_path):
    db_path = tmp_path / "process-policy-type.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        assert page.status_code == 200
        assert 'name="requested_policy_type"' in page.text
        assert "Auto-detect" in page.text
        assert "Auto-detect (recommended)" not in page.text
        assert 'value="commercial_auto" selected' in page.text
        assert "Choose the policy family that best matches these documents" in page.text
        assert 'type="text" name="requested_policy_type"' not in page.text

        _, idempotency_key = _csrf_and_idempotency(page.text)
        assert idempotency_key
        response = client.post(
            "/policies/process/uploads",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": idempotency_key,
                "requested_policy_type": "arbitrary_policy_semantics",
            },
            files={"file": ("x.pdf", _blank_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 400
    assert response.json()["error_code"] == "validation.failed"
    assert response.json()["field_errors"][0]["field"] == "requested_policy_type"


def test_upload_when_flag_disabled_is_not_found(monkeypatch, tmp_path):
    db_path = tmp_path / "process-upload-off.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _csrf, _ = _csrf_and_idempotency(page.text)
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": "k1"},
            files={"file": ("x.pdf", b"%PDF-1.4\n", "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 404
    assert response.json()["error_code"] == "resource.not_found"


def test_upload_and_job_status_with_inline_executor(monkeypatch, tmp_path):
    db_path = tmp_path / "process-upload-on.db"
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
            correlation_id=correlation_id or "extract-test",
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
                "document_type": "policy",
                "policy": {
                    "insured_name": "Ada Lovelace",
                    "policy_number": "WEB-1",
                    "carrier_name": "Example Mutual",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "extractable": True,
                "validation": _empty_validation_metadata(),
                "raw_model": "SECRET_MODEL_TEXT",
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )

    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        assert "Start Extraction" in page.text
        assert 'id="upload-progress"' in page.text
        _csrf, idem = _csrf_and_idempotency(page.text)
        assert idem
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("policy.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        # Stay on Process Policies — queue shows Save and Review when ready
        assert location.startswith("/policies/process?uploaded=")
        queued = client.get("/policies/process")
        assert queued.status_code == 200
        assert ">Save</button>" in queued.text
        assert "Review" in queued.text
        assert "Save and create documents" not in queued.text
        job_uuid = _job_uuid_from_html(queued.text)
        location = f"/policies/process/jobs/{job_uuid}"
        assert f"{location}/review" in queued.text
        status = client.get(location, follow_redirects=False)
        assert status.status_code == 303
        assert status.headers["location"] == f"{location}/review"
        review_location = status.headers["location"]
        review = client.get(review_location)
        assert review.status_code == 200
        assert "Save" in review.text
        assert "Ada Lovelace" in review.text
        assert "Example Mutual" in review.text
        assert "SECRET_MODEL_TEXT" not in review.text
        assert "storage_key" not in review.text
        assert "GEMINI_API_KEY" not in review.text
        for marker in FORBIDDEN_PAYLOAD_MARKERS:
            assert marker not in review.text

        document = client.get(f"{location}/document")
        assert document.status_code == 200
        assert document.headers["content-type"].startswith("application/pdf")
        assert "frame-ancestors 'self'" in document.headers["content-security-policy"]
        assert "object-src 'none'" in document.headers["content-security-policy"]

        poll = client.get(
            f"{location}/status",
            headers={"HX-Request": "true"},
            follow_redirects=False,
        )
        assert poll.status_code == 204
        assert poll.headers["HX-Redirect"] == review_location

        _, direct_save_key = _csrf_and_idempotency(queued.text)
        direct_state_token = _state_token_from_html(queued.text)
        direct_saved = client.post(
            f"{location}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": direct_save_key,
                "expected_draft_version": "0",
                "expected_state_token": direct_state_token,
                "return_to": "queue",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert direct_saved.status_code == 303
        assert "saved=1" in direct_saved.headers["location"]
        assert "policy_id=" in direct_saved.headers["location"]

        settled_queue = client.get(direct_saved.headers["location"])
        assert settled_queue.status_code == 200
        assert "Create a COI" in settled_queue.text
        assert "/coi/create?policy_id=" in settled_queue.text
        assert "Recent activity" in settled_queue.text
        assert "Completed" in settled_queue.text
        assert "All documents handled." in settled_queue.text


def test_queue_status_poll_omits_section_wrapper(monkeypatch, tmp_path):
    db_path = tmp_path / "process-queue-poll.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")

    with TestClient(
        create_app(
            _settings(extraction_jobs_inline_enabled=True),
            rate_limiter=MemoryRateLimiter(),
        )
    ) as client:
        client.cookies.set("coi_session", session.raw_token)
        poll = client.get(
            "/policies/process/queue/status",
            headers={
                "HX-Request": "true",
                "HX-Target": "process-policies-queue-inflight",
            },
        )

    assert poll.status_code == 200
    assert 'id="process-policies-queue-inflight"' in poll.text
    assert '<section id="process-policies-queue"' not in poll.text
    assert "Waiting for uploads" not in poll.text
    assert "process-policies-stepper" not in poll.text


def test_queue_status_full_target_replaces_empty_state_and_oob_stepper(monkeypatch, tmp_path):
    db_path = tmp_path / "process-queue-full.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    pdf = _blank_pdf()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        ExtractionJobService(
            uow.session, InMemoryArtifactStore(), actor=actor
        ).create_process_pdf_job(
            content=pdf,
            filename="full-queue.pdf",
            content_type="application/pdf",
            sha256=hashlib.sha256(pdf).hexdigest(),
            idempotency_key="full-queue-status-1",
        )
        uow.commit()

    with TestClient(
        create_app(
            _settings(extraction_jobs_inline_enabled=True),
            rate_limiter=MemoryRateLimiter(),
        )
    ) as client:
        client.cookies.set("coi_session", session.raw_token)
        hashed = client.get(
            "/policies/process/queue/status",
            headers={
                "HX-Request": "true",
                "HX-Target": "#process-policies-queue",
            },
        )
        plain = client.get(
            "/policies/process/queue/status",
            headers={
                "HX-Request": "true",
                "HX-Target": "process-policies-queue",
            },
        )
        saved_page = client.get("/policies/process?saved=1")

    assert hashed.status_code == 200
    assert '<section id="process-policies-queue"' in hashed.text
    assert "full-queue.pdf" in hashed.text
    assert "Waiting for uploads" not in hashed.text
    assert "process-queue-count" in hashed.text
    assert 'id="process-policies-stepper"' in hashed.text
    assert 'hx-swap-oob="outerHTML"' in hashed.text
    assert 'aria-current="step"' in hashed.text
    assert "<strong>Extract</strong>" in hashed.text
    extract_li = re.search(
        r"<li([^>]*)><span>2</span><div><strong>Extract</strong>",
        hashed.text,
    )
    assert extract_li is not None
    assert "aria-current" in extract_li.group(1)
    assert plain.text == hashed.text
    assert saved_page.status_code == 200
    save_li = re.search(
        r"<li([^>]*)><span>3</span><div><strong>Save</strong>",
        saved_page.text,
    )
    assert save_li is not None
    assert "aria-current" in save_li.group(1)
    stepper_tag = re.search(r'<ol id="process-policies-stepper"[^>]*>', saved_page.text)
    assert stepper_tag is not None
    assert "hx-swap-oob" not in stepper_tag.group(0)


def test_process_policies_workflow_step_rules():
    assert process_policies_workflow_step(saved=False, extracting=False) == 1
    assert process_policies_workflow_step(saved=False, extracting=True) == 2
    assert process_policies_workflow_step(saved=True, extracting=False) == 3
    assert process_policies_workflow_step(saved=True, extracting=True) == 3


def test_queued_extraction_uses_status_badge_without_queue_progress(monkeypatch, tmp_path):
    db_path = tmp_path / "process-queued-status.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    pdf = _blank_pdf()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        ExtractionJobService(
            uow.session, InMemoryArtifactStore(), actor=actor
        ).create_process_pdf_job(
            content=pdf,
            filename="queued.pdf",
            content_type="application/pdf",
            sha256=hashlib.sha256(pdf).hexdigest(),
            idempotency_key="queued-status-1",
        )
        uow.commit()

    with TestClient(
        create_app(
            _settings(extraction_jobs_inline_enabled=True),
            rate_limiter=MemoryRateLimiter(),
        )
    ) as client:
        client.cookies.set("coi_session", session.raw_token)
        queue = client.get("/policies/process")
        assert "status-queued" in queue.text
        assert "process-row-progress" not in queue.text
        assert "Waiting for the next available worker" not in queue.text
        assert '<progress aria-label="Extracting queued.pdf"' not in queue.text
        with UnitOfWork(engine) as uow:
            from core.database import Job

            job = uow.session.query(Job).filter_by(idempotency_key="queued-status-1").one()
            job.status = "running"
            uow.commit()
        running = client.get("/policies/process")
        assert '<progress aria-label="Extracting queued.pdf"' in running.text


def test_save_and_skip_review_actions(monkeypatch, tmp_path):
    db_path = tmp_path / "process-save-skip.db"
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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-test",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "policy",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "policy_declaration",
                },
                "policy": {
                    "insured_name": "Ada Lovelace",
                    "policy_number": "WEB-SAVE-1",
                    "carrier_name": "Example Mutual",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "vehicles": [],
                "drivers": [],
                "_extraction_run_id": int(run.id),
                "_source_document_sha256": sha,
                "raw_model": "SECRET_MODEL_TEXT",
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )

    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    sync_requests: list[object] = []
    monkeypatch.setattr(
        "web.routes.process_policies.queue_changed_sync_after_save", sync_requests.append
    )

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _csrf, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("policy.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert upload.status_code == 303
        loc = upload.headers["location"]
        # Updated flow stays on queue; discover job href from queue page
        if loc.startswith("/policies/process?uploaded="):
            q = client.get("/policies/process")
            import re as _re2

            mm = _re2.search(r"/policies/process/jobs/([a-f0-9\-]+)", q.text)
            assert mm, "expected job href in queue after single upload"
            job_path = f"/policies/process/jobs/{mm.group(1)}"
        else:
            job_path = loc
        review = client.get(f"{job_path}/review")
        assert review.status_code == 200
        assert ">Save</button>" in review.text or "Save" in review.text
        assert "data-dirty-leave" in review.text
        assert 'name="insured_name"' in review.text
        _save_csrf, save_idem = _csrf_and_idempotency(review.text)
        assert save_idem

        bad_csrf = client.post(
            f"{job_path}/save",
            data={"_csrf": "bad", "idempotency_key": save_idem},
            follow_redirects=False,
        )
        assert bad_csrf.status_code == 403

        saved = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": save_idem,
                "expected_state_token": _state_token_from_html(review.text),
                "insured_name": "Ada Lovelace",
                "policy_number": "WEB-SAVE-1",
                "carrier_name": "Example Mutual",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert "saved=1" in saved.headers["location"] or "noop=1" in saved.headers["location"]
        assert len(sync_requests) == (1 if "saved=1" in saved.headers["location"] else 0)

        after = client.get(saved.headers["location"])
        assert after.status_code == 200
        assert "Open saved policy" in after.text or "Saved" in after.text
        assert 'primary-button">Confirm &amp; Save' not in after.text
        assert "SECRET_MODEL_TEXT" not in after.text
        for marker in FORBIDDEN_PAYLOAD_MARKERS:
            assert marker not in after.text

        conflict = client.post(
            f"{job_path}/save",
            data={"_csrf": session.csrf_token, "idempotency_key": "different-key"},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert conflict.status_code == 409
        assert len(sync_requests) <= 1

        # Discard path on a second upload
        page2 = client.get("/policies/process")
        _, idem2 = _csrf_and_idempotency(page2.text)
        upload2 = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem2},
            files={"file": ("policy2.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        _loc_j2 = upload2.headers["location"]
        if _loc_j2.startswith("/policies/process?uploaded="):
            _qj2 = client.get("/policies/process")
            import re as _re_j2

            _mmj2 = _re_j2.search(r"/policies/process/jobs/([a-f0-9\-]+)", _qj2.text)
            assert _mmj2, "expected job2 href"
            job2 = f"/policies/process/jobs/{_mmj2.group(1)}"
        else:
            job2 = _loc_j2
        review2 = client.get(f"{job2}/review")
        # The removal form precedes the review inputs.
        skip_keys = re.findall(r'name="idempotency_key" value="([^"]+)"', review2.text)
        assert skip_keys
        skipped = client.post(
            f"{job2}/skip",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": skip_keys[0],
                "expected_state_token": _state_token_from_html(review2.text),
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert skipped.status_code == 303
        assert skipped.headers["location"].startswith("/policies/process")
        assert "discarded=1" in skipped.headers["location"]


def test_non_extractable_cannot_save(monkeypatch, tmp_path):
    db_path = tmp_path / "process-nonext.db"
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
            correlation_id=correlation_id or "extract-ne",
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
                "document_type": "other",
                "extractable": False,
                "policy": {"insured_name": "Skip Me", "policy_number": "NE-1"},
                "raw_model": "SECRET_MODEL_TEXT",
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )
    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("x.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        _loc = upload.headers["location"]
        if _loc.startswith("/policies/process?uploaded="):
            _q = client.get("/policies/process")
            import re as _re_q

            _mm = _re_q.search(r"/policies/process/jobs/([a-f0-9\-]+)", _q.text)
            assert _mm, "expected job href in queue"
            job_path = f"/policies/process/jobs/{_mm.group(1)}"
        else:
            job_path = _loc
        review = client.get(f"{job_path}/review")
        assert 'primary-button">Confirm &amp; Save' not in review.text
        assert "Remove entire review" in review.text
        assert "No usable policy information" in review.text
        rejected = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": _state_token_from_html(review.text),
                "idempotency_key": "force-save",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert rejected.status_code in {400, 422}
        assert "SECRET_MODEL_TEXT" not in review.text


def test_review_without_result_artifact_shows_reupload_guidance(monkeypatch, tmp_path):
    db_path = tmp_path / "process-review-miss.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    store = InMemoryArtifactStore()
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
        created = ExtractionJobService(
            uow.session,
            store,
            actor=AuditActor(user_id=int(user.id), email=user.email, role=user.role),
        ).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="miss-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get(f"/policies/process/jobs/{job_uuid}/review")
    assert response.status_code == 200
    assert "Re-upload" in response.text
    assert "Remove from queue" not in response.text
    assert "SECRET_MODEL_TEXT" not in response.text


def test_missing_result_bytes_can_be_removed_from_queue(monkeypatch, tmp_path):
    db_path = tmp_path / "process-review-gone.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        runtime = client.app.state.runtime
        with UnitOfWork(runtime.engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            created = ExtractionJobService(
                uow.session, runtime.artifact_store(), actor=actor
            ).create_process_pdf_job(
                content=pdf,
                filename="stale-memo.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="stale-snapshot",
            )
            uow.commit()
            job_uuid = str(created.snapshot.job_id)

        def _saveable(content, api_key, **kwargs):
            run = ExtractionRun(
                correlation_id=kwargs["correlation_id"],
                document_sha256=sha,
                status="succeeded",
                started_at=datetime.now(UTC).replace(tzinfo=None),
                completed_at=datetime.now(UTC).replace(tzinfo=None),
                steps_json=[],
            )
            kwargs["session"].add(run)
            kwargs["session"].flush()
            return (
                {
                    "document_type": "policy",
                    "extractable": True,
                    "policy": {
                        "insured_name": "Ada Lovelace",
                        "policy_number": "STALE-1",
                    },
                },
                {"source": "test"},
                None,
            )

        executor = ExtractionJobExecutor(
            runtime.engine,
            runtime.artifact_store(),
            malware_scanner=AllowAllMalwareScanner(),
            api_key="test-key",
            process_pdf=_saveable,
        )
        assert executor.execute(job_uuid) is True
        with UnitOfWork(runtime.engine) as uow:
            job = JobOperationsService(uow.session).get(job_uuid)
            result = JobOperationsService(uow.session).result_artifact_for_job(job)
            assert result is not None
            runtime.artifact_store().delete(str(result.storage_key))

        queue = client.get("/policies/process")
        assert queue.status_code == 200
        assert "stale-memo.pdf" in queue.text
        assert "could not be loaded" in queue.text
        assert f'action="/policies/process/jobs/{job_uuid}/discard"' in queue.text
        assert ">Remove<" in queue.text
        assert f'href="/policies/process/jobs/{job_uuid}/review"' not in queue.text

        review = client.get(f"/policies/process/jobs/{job_uuid}/review")
        assert review.status_code == 200
        assert "Review unavailable" in review.text
        assert "Remove from queue" in review.text

        removed = client.post(
            f"/policies/process/jobs/{job_uuid}/discard",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": _state_token_from_html(queue.text),
                "abandon": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert removed.status_code == 303
        assert removed.headers["location"].startswith("/policies/process")

        after = client.get("/policies/process")
        assert "stale-memo.pdf" not in after.text


def test_operator_seeded_run_list_and_detail(monkeypatch, tmp_path):
    db_path = tmp_path / "process-seeded.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    run_id = _seed_run(engine, actor_email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        list_response = client.get("/policies/process")
        detail_response = client.get(f"/policies/process/runs/{run_id}")
        missing = client.get("/policies/process/runs/999999")

    assert list_response.status_code == 200
    assert f"Run #{run_id}" in list_response.text
    assert "succeeded" in list_response.text
    assert "Extraction history" in list_response.text

    assert detail_response.status_code == 200
    assert f"Run #{run_id}" in detail_response.text
    assert "corr-process-1" in detail_response.text
    assert "succeeded" in detail_response.text
    assert "test-contract" in detail_response.text
    assert "$0.0123" in detail_response.text
    assert "Back to run history" in detail_response.text
    assert "intentionally omitted" in detail_response.text

    assert missing.status_code == 404

    for body in (list_response.text, detail_response.text):
        for marker in FORBIDDEN_PAYLOAD_MARKERS:
            assert marker not in body
        assert "%PDF" not in body
        assert "low_confidence" not in body
        assert '"name": "extract"' not in body


def test_htmx_fragments_for_list_and_detail(monkeypatch, tmp_path):
    db_path = tmp_path / "process-htmx.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="admin@example.com")
    run_id = _seed_run(engine, correlation_id="corr-htmx-1")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        list_frag = client.get(
            "/policies/process",
            headers={"HX-Request": "true"},
        )
        detail_frag = client.get(
            f"/policies/process/runs/{run_id}",
            headers={"HX-Request": "true"},
        )

    assert list_frag.status_code == 200
    assert 'id="process-policies-runs"' in list_frag.text
    assert "Authenticated workspace" not in list_frag.text
    assert f"Run #{run_id}" in list_frag.text

    assert detail_frag.status_code == 200
    assert 'id="process-policies-run-detail"' in detail_frag.text
    assert "Authenticated workspace" not in detail_frag.text


def test_save_with_edited_scalars_persists_overrides(monkeypatch, tmp_path):
    db_path = tmp_path / "process-edit-save.db"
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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-edit",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "policy",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "policy_declaration",
                },
                "policy": {
                    "insured_name": "Original Name",
                    "policy_number": "WEB-EDIT-1",
                    "carrier_name": "Original Carrier",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                },
                "field_evidence": {
                    "insured_name": [
                        {"page_number": 2, "matched_text": "Original Name"},
                    ],
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "vehicles": [],
                "drivers": [],
                "_extraction_run_id": int(run.id),
                "_source_document_sha256": sha,
                "raw_model": "SECRET_MODEL_TEXT",
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )
    settings = _settings(extraction_jobs_inline_enabled=True)
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("policy.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        _loc = upload.headers["location"]
        if _loc.startswith("/policies/process?uploaded="):
            _q = client.get("/policies/process")
            import re as _re_q

            _mm = _re_q.search(r"/policies/process/jobs/([a-f0-9\-]+)", _q.text)
            assert _mm, "expected job href in queue"
            job_path = f"/policies/process/jobs/{_mm.group(1)}"
        else:
            job_path = _loc
        review = client.get(f"{job_path}/review")
        assert "data-dirty-leave" in review.text
        assert 'name="insured_name"' in review.text
        assert 'id="review-pdf-viewer"' in review.text
        assert "<iframe " in review.text
        assert "data-pdf-src=" not in review.text
        assert 'data-pdf-jump="2"' in review.text
        assert 'data-pdf-jump-target="review-pdf-viewer"' in review.text
        assert 'title="Original Name"' in review.text
        _, save_idem = _csrf_and_idempotency(review.text)
        saved = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": save_idem,
                "expected_state_token": _state_token_from_html(review.text),
                "insured_name": "Edited Web Name",
                "policy_number": "WEB-EDIT-1",
                "carrier_name": "Edited Web Carrier",
                "not_allowed_field": "should-fail",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code in {400, 422}

        saved_ok = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": save_idem,
                "expected_state_token": _state_token_from_html(review.text),
                "insured_name": "Edited Web Name",
                "business_name": "",
                "policy_number": "WEB-EDIT-1",
                "carrier_name": "Edited Web Carrier",
                "underwriter_name": "",
                "naic_number": "",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "premium": "",
                "insured_address": "",
                "insured_city": "",
                "insured_state_code": "",
                "insured_zip": "",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved_ok.status_code == 303
        assert "saved=1" in saved_ok.headers["location"]

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="WEB-EDIT-1").one()
        assert policy.insured_name == "Edited Web Name"
        assert policy.carrier_name == "Edited Web Carrier"


def test_review_shows_inventory_editors_and_saves_vehicle(monkeypatch, tmp_path):
    db_path = tmp_path / "process-coll-edit.db"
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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-coll",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "policy",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "policy_declaration",
                },
                "policy": {
                    "insured_name": "Coll Insured",
                    "policy_number": "WEB-COLL-1",
                    "carrier_name": "Coll Carrier",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "vehicles": [],
                "drivers": [],
                "_extraction_run_id": int(run.id),
                "_source_document_sha256": sha,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )
    settings = _settings(extraction_jobs_inline_enabled=True)
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("policy.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        _loc = upload.headers["location"]
        if _loc.startswith("/policies/process?uploaded="):
            _q = client.get("/policies/process")
            import re as _re_q

            _mm = _re_q.search(r"/policies/process/jobs/([a-f0-9\-]+)", _q.text)
            assert _mm, "expected job href in queue"
            job_path = f"/policies/process/jobs/{_mm.group(1)}"
        else:
            job_path = _loc
        review = client.get(f"{job_path}/review")
        assert 'name="vehicles_present"' in review.text
        assert 'name="drivers_present"' in review.text
        assert "canonical ontology codes" in review.text or "coverages_present" not in review.text
        assert "Inventory collections and relationships remain in Streamlit" not in review.text
        _, save_idem = _csrf_and_idempotency(review.text)
        saved = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": save_idem,
                "expected_state_token": _state_token_from_html(review.text),
                "insured_name": "Coll Insured",
                "business_name": "",
                "policy_number": "WEB-COLL-1",
                "carrier_name": "Coll Carrier",
                "underwriter_name": "",
                "naic_number": "",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "premium": "",
                "insured_address": "",
                "insured_city": "",
                "insured_state_code": "",
                "insured_zip": "",
                "vehicles_present": "1",
                "vehicles.0.year": "2021",
                "vehicles.0.make": "Freightliner",
                "vehicles.0.model": "Cascadia",
                "vehicles.0.vin": "1FTFW1ET5DFC10312",
                "vehicles.0.gvw": "33000",
                "vehicles.0.type": "Truck",
                "vehicles.0.chassis": "",
                "vehicles.0.body": "",
                "drivers_present": "1",
                "interests_present": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert "saved=1" in saved.headers["location"]

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="WEB-COLL-1").one()
        assert len(policy.vehicles) == 1
        assert policy.vehicles[0].vin == "1FTFW1ET5DFC10312"


def test_review_draft_refresh_survival_and_csrf(monkeypatch, tmp_path):
    db_path = tmp_path / "process-draft.db"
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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-draft",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "policy",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "policy_declaration",
                },
                "policy": {
                    "insured_name": "Ada Lovelace",
                    "policy_number": "WEB-DRAFT-1",
                    "carrier_name": "Example Mutual",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "vehicles": [],
                "drivers": [],
                "_extraction_run_id": int(run.id),
                "_source_document_sha256": sha,
                "raw_model": "SECRET_MODEL_TEXT",
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )
    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("policy.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        _loc = upload.headers["location"]
        if _loc.startswith("/policies/process?uploaded="):
            _q = client.get("/policies/process")
            import re as _re_q

            _mm = _re_q.search(r"/policies/process/jobs/([a-f0-9\-]+)", _q.text)
            assert _mm, "expected job href in queue"
            job_path = f"/policies/process/jobs/{_mm.group(1)}"
        else:
            job_path = _loc
        review = client.get(f"{job_path}/review")
        assert review.status_code == 200
        assert "data-review-draft-autosave" in review.text
        assert 'name="expected_draft_version"' not in review.text
        v0_token = _state_token_from_html(review.text)

        bad_csrf = client.post(
            f"{job_path}/review/draft",
            data={
                "_csrf": "bad",
                "expected_draft_version": "0",
                "expected_state_token": v0_token,
                "insured_name": "Draft Ada",
                "policy_number": "WEB-DRAFT-1",
            },
            follow_redirects=False,
        )
        assert bad_csrf.status_code == 403

        draft = client.post(
            f"{job_path}/review/draft",
            data={
                "_csrf": session.csrf_token,
                "expected_draft_version": "0",
                "expected_state_token": v0_token,
                "0": "{}",
                "htmx-internal-data": "{}",
                "insured_name": "Draft Ada",
                "business_name": "",
                "policy_number": "WEB-DRAFT-1",
                "carrier_name": "Example Mutual",
                "underwriter_name": "",
                "naic_number": "",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "premium": "",
                "insured_address": "",
                "insured_city": "",
                "insured_state_code": "",
                "insured_zip": "",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Request": "true",
            },
        )
        assert draft.status_code == 200
        assert "Draft saved." in draft.text
        assert _state_token_from_html(draft.text) != v0_token
        assert 'value="Draft Ada"' in draft.text
        v1_token = _state_token_from_html(draft.text)

        unknown_decimal = client.post(
            f"{job_path}/review/draft",
            data={
                "_csrf": session.csrf_token,
                "expected_draft_version": "1",
                "expected_state_token": v1_token,
                "123": "unexpected",
                "insured_name": "Draft Ada",
                "policy_number": "WEB-DRAFT-1",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Request": "true",
            },
        )
        assert unknown_decimal.status_code == 422
        assert "One or more review fields are not editable." in unknown_decimal.text

        stale = client.post(
            f"{job_path}/review/draft",
            data={
                "_csrf": session.csrf_token,
                "expected_draft_version": "0",
                "expected_state_token": v0_token,
                "insured_name": "Stale Ada",
                "policy_number": "WEB-DRAFT-1",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Request": "true",
            },
        )
        assert stale.status_code == 409
        assert "changed after you opened" in stale.text
        assert 'value="Stale Ada"' in stale.text

        refreshed = client.get(f"{job_path}/review")
        assert refreshed.status_code == 200
        assert 'value="Draft Ada"' in refreshed.text
        assert _state_token_from_html(refreshed.text) == v1_token
        assert "SECRET_MODEL_TEXT" not in refreshed.text

        _, save_idem = _csrf_and_idempotency(refreshed.text)
        saved = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": save_idem,
                "expected_state_token": v1_token,
                "insured_name": "Draft Ada",
                "policy_number": "WEB-DRAFT-1",
                "carrier_name": "Example Mutual",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303

        after = client.get(saved.headers["location"])
        assert after.status_code == 200
        assert "Draft Ada" in after.text or "Policy saved" in after.text or "Saved" in after.text
        assert "data-review-draft-autosave" not in after.text


def test_multi_file_upload_creates_jobs_and_populates_queue(monkeypatch, tmp_path):
    db_path = tmp_path / "process-multi.db"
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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-multi",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "policy",
                "policy": {
                    "insured_name": "Multi Insured",
                    "policy_number": f"WEB-MULTI-{sha[:8]}",
                    "carrier_name": "Multi Carrier",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
                "extractable": True,
                "validation": _empty_validation_metadata(),
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)

    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    pdf_one = _blank_pdf(width=72, height=72)
    pdf_two = _blank_pdf(width=144, height=144)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        # Wave 3: dropzone wrapper is no longer the labelled control; the
        # file input carries the label and the zone shows visible guidance.
        assert "Drop policy PDFs here" in page.text
        assert 'aria-label="Policy PDF files"' in page.text
        _, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=[
                ("file", ("first.pdf", pdf_one, "application/pdf")),
                ("file", ("second.pdf", pdf_two, "application/pdf")),
            ],
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith("/policies/process?uploaded=2")

        queue_page = client.get(location)
        assert queue_page.status_code == 200
        assert "Extraction queue" in queue_page.text
        assert "Ready" in queue_page.text
        assert "first.pdf" in queue_page.text
        assert "second.pdf" in queue_page.text
        assert queue_page.text.count("Save") >= 2
        assert queue_page.text.count("Review") >= 2
        assert "Save and create documents" not in queue_page.text
        for marker in FORBIDDEN_PAYLOAD_MARKERS:
            assert marker not in queue_page.text


def test_review_save_advances_to_next_review(monkeypatch, tmp_path):
    db_path = tmp_path / "process-next-review.db"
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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-next",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "policy",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "policy_declaration",
                },
                "policy": {
                    "insured_name": "Ada Lovelace",
                    "policy_number": f"WEB-NEXT-{sha[:8]}",
                    "carrier_name": "Example Mutual",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                },
                "coverages": [{"coverage_type": "AL", "limit_amount": 1000000}],
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)
    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf_one = _blank_pdf(width=72, height=72)
    pdf_two = _blank_pdf(width=144, height=144)

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=[
                ("file", ("first.pdf", pdf_one, "application/pdf")),
                ("file", ("second.pdf", pdf_two, "application/pdf")),
            ],
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert upload.status_code == 303
        queue_page = client.get("/policies/process")
        job_uuids = _job_uuids_from_html(queue_page.text)
        assert len(job_uuids) >= 2
        first_job = job_uuids[0]
        review = client.get(f"/policies/process/jobs/{first_job}/review")
        assert review.status_code == 200
        _, save_idem = _csrf_and_idempotency(review.text)
        saved = client.post(
            f"/policies/process/jobs/{first_job}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": save_idem,
                "expected_state_token": _state_token_from_html(review.text),
                "insured_name": "Ada Lovelace",
                "duplicate_action": "create_new",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        next_location = saved.headers["location"]
        assert "/review?prior_saved=1&policy_id=" in next_location
        assert "Open saved policy" in client.get(next_location).text
        next_job = _job_uuid_from_html(next_location)
        assert next_job != first_job
        assert next_job in job_uuids


def test_multi_file_upload_skips_invalid_sibling_files(monkeypatch, tmp_path):
    db_path = tmp_path / "process-multi-partial.db"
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
            correlation_id=correlation_id or "extract-multi-partial",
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
                "document_type": "policy",
                "policy": {"insured_name": "Ok", "policy_number": "WEB-OK-1"},
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr("core.extraction_service.ExtractionService.process_pdf", _patched)

    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=[
                ("file", ("good.pdf", pdf, "application/pdf")),
                ("file", ("bad.txt", b"not a pdf at all", "text/plain")),
            ],
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert "uploaded=1" in location
        assert "upload_errors=1" in location

        queue_page = client.get(location)
        assert queue_page.status_code == 200
        assert "good.pdf" in queue_page.text
        assert "were rejected" in queue_page.text


def test_upload_batch_rejects_too_many_files(monkeypatch, tmp_path):
    db_path = tmp_path / "process-too-many.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=[("file", (f"doc-{i}.pdf", pdf, "application/pdf")) for i in range(11)],
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )

    assert response.status_code == 400
    assert response.json()["error_code"] == "validation.failed"


def test_queue_cancel_marks_queued_job_cancelled(monkeypatch, tmp_path):
    db_path = tmp_path / "process-queue-cancel.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="operator@example.com")
    store = InMemoryArtifactStore()
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="cancel-me.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="queue-cancel-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        assert "cancel-me.pdf" in page.text
        _csrf, _ = _csrf_and_idempotency(page.text)

        cancel = client.post(
            f"/policies/process/jobs/{job_uuid}/cancel",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert cancel.status_code == 303

        after = client.get("/policies/process")
        assert "Cancelled" in after.text


def test_queue_retry_creates_new_job_from_failed_upload(monkeypatch, tmp_path):
    db_path = tmp_path / "process-queue-retry.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        # Use the app's own runtime engine/artifact store so the queued job's
        # PDF bytes are visible to the HTTP retry route under test.
        runtime = client.app.state.runtime
        with UnitOfWork(runtime.engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            created = ExtractionJobService(
                uow.session, runtime.artifact_store(), actor=actor
            ).create_process_pdf_job(
                content=pdf,
                filename="retry-me.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="queue-retry-1",
            )
            uow.commit()
            job_uuid = str(created.snapshot.job_id)

        executor = ExtractionJobExecutor(
            runtime.engine,
            runtime.artifact_store(),
            malware_scanner=AllowAllMalwareScanner(),
            api_key="test-key",
            process_pdf=lambda content, api_key, **kwargs: ({}, {}, "boom"),
        )
        assert executor.execute(job_uuid) is False

        page = client.get("/policies/process")
        assert "retry-me.pdf" in page.text
        assert "Failed" in page.text

        job_page = client.get(f"/policies/process/jobs/{job_uuid}")
        _, retry_key = _csrf_and_idempotency(job_page.text)
        assert retry_key
        retry = client.post(
            f"/policies/process/jobs/{job_uuid}/retry",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": retry_key,
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert retry.status_code == 303
        new_location = retry.headers["location"]
        assert new_location.startswith("/policies/process/jobs/")
        assert new_location != f"/policies/process/jobs/{job_uuid}"

        new_status = client.get(new_location)
        assert new_status.status_code == 200


def test_failed_job_can_be_discarded(monkeypatch, tmp_path):
    db_path = tmp_path / "process-queue-discard.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    with TestClient(
        create_app(_settings(extraction_jobs_inline_enabled=True), rate_limiter=MemoryRateLimiter())
    ) as client:
        client.cookies.set("coi_session", session.raw_token)
        runtime = client.app.state.runtime
        with UnitOfWork(runtime.engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            created = ExtractionJobService(
                uow.session, runtime.artifact_store(), actor=actor
            ).create_process_pdf_job(
                content=pdf,
                filename="discard-me.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="queue-discard-1",
            )
            job = JobOperationsService(uow.session).get(str(created.snapshot.job_id))
            job.status = "failed"
            job.error_code = "test_failure"
            job.error_detail = "Test failure."
            uow.commit()
            job_uuid = str(created.snapshot.job_id)

        queue_page = client.get("/policies/process")
        assert "discard-me.pdf" in queue_page.text
        assert f'action="/policies/process/jobs/{job_uuid}/discard"' in queue_page.text
        assert ">Discard<" in queue_page.text

        page = client.get(f"/policies/process/jobs/{job_uuid}")
        assert "Discard failed extraction" in page.text
        discarded = client.post(
            f"/policies/process/jobs/{job_uuid}/discard",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert discarded.status_code == 303

        refreshed_queue = client.get("/policies/process")
        assert "discard-me.pdf" not in refreshed_queue.text

        with UnitOfWork(runtime.engine) as uow:
            job = JobOperationsService(uow.session).get(job_uuid)
            assert job.status == "cancelled"
            assert job.error_code == "discarded_by_user"


def test_handled_job_without_review_hides_remove_and_rejects_stale_forms_as_html(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "handled-job.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        runtime = client.app.state.runtime
        with UnitOfWork(runtime.engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            created = ExtractionJobService(
                uow.session, runtime.artifact_store(), actor=actor
            ).create_process_pdf_job(
                content=pdf,
                filename="handled.pdf",
                content_type="application/pdf",
                sha256=hashlib.sha256(pdf).hexdigest(),
                idempotency_key="handled-job",
            )
            job_uuid = str(created.snapshot.job_id)
            job = JobOperationsService(uow.session).get(job_uuid)
            job.status = "succeeded"
            job.result_summary_json = {"review_disposition": "saved"}
            uow.commit()

        page = client.get(f"/policies/process/jobs/{job_uuid}")
        assert page.status_code == 200
        assert "Remove from queue" not in page.text
        for endpoint, headers in (
            ("discard", {}),
            ("save", {}),
            ("discard", {"HX-Request": "true"}),
        ):
            response = client.post(
                f"/policies/process/jobs/{job_uuid}/{endpoint}",
                data={"_csrf": session.csrf_token, "abandon": "1"},
                headers={"X-CSRF-Token": session.csrf_token, **headers},
            )
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/html")
            assert "This extraction was already handled." in response.text
            assert "Remove from queue" not in response.text
        with UnitOfWork(runtime.engine) as uow:
            job = JobOperationsService(uow.session).get(job_uuid)
            assert job.status == "succeeded"
            assert job.result_summary_json == {"review_disposition": "saved"}


def test_cancelled_job_can_be_discarded(monkeypatch, tmp_path):
    db_path = tmp_path / "process-queue-discard-cancelled.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    with TestClient(
        create_app(_settings(extraction_jobs_inline_enabled=True), rate_limiter=MemoryRateLimiter())
    ) as client:
        client.cookies.set("coi_session", session.raw_token)
        runtime = client.app.state.runtime
        with UnitOfWork(runtime.engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            created = ExtractionJobService(
                uow.session, runtime.artifact_store(), actor=actor
            ).create_process_pdf_job(
                content=pdf,
                filename="cancel-discard.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="queue-cancel-discard-1",
            )
            job = JobOperationsService(uow.session).get(str(created.snapshot.job_id))
            job.status = "cancelled"
            job.error_code = "cancelled"
            job.error_detail = "Cancelled during execution."
            job.cancellation_requested = True
            uow.commit()
            job_uuid = str(created.snapshot.job_id)

        queue_page = client.get("/policies/process")
        assert "cancel-discard.pdf" in queue_page.text
        assert f'action="/policies/process/jobs/{job_uuid}/discard"' in queue_page.text
        assert ">Discard<" in queue_page.text

        discarded = client.post(
            f"/policies/process/jobs/{job_uuid}/discard",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert discarded.status_code == 303

        refreshed_queue = client.get("/policies/process")
        assert "cancel-discard.pdf" not in refreshed_queue.text

        with UnitOfWork(runtime.engine) as uow:
            job = JobOperationsService(uow.session).get(job_uuid)
            assert job.status == "cancelled"
            assert job.error_code == "discarded_by_user"


def test_failed_job_with_extraction_run_still_shows_failure(monkeypatch, tmp_path):
    db_path = tmp_path / "process-failed-linked-run.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        runtime = client.app.state.runtime
        with UnitOfWork(runtime.engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            created = ExtractionJobService(
                uow.session, runtime.artifact_store(), actor=actor
            ).create_process_pdf_job(
                content=pdf,
                filename="failed-memo.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="linked-failure",
            )
            uow.commit()
            job_uuid = str(created.snapshot.job_id)

        def _failed_with_run(content, api_key, **kwargs):
            run = ExtractionRun(
                correlation_id=kwargs["correlation_id"],
                document_sha256=sha,
                status="failed",
                started_at=datetime.now(UTC).replace(tzinfo=None),
                completed_at=datetime.now(UTC).replace(tzinfo=None),
                error_class="provider_error",
                steps_json=[],
            )
            kwargs["session"].add(run)
            kwargs["session"].commit()
            return {}, {"source": "test"}, "provider failed"

        executor = ExtractionJobExecutor(
            runtime.engine,
            runtime.artifact_store(),
            malware_scanner=AllowAllMalwareScanner(),
            api_key="test-key",
            process_pdf=_failed_with_run,
        )
        assert executor.execute(job_uuid) is False

        response = client.get(f"/policies/process/jobs/{job_uuid}")
        assert response.status_code == 200
        assert "The document could not be extracted." in response.text
        assert "Retry extraction" in response.text
        assert "Technical details" in response.text
        assert "Extraction finished." not in response.text


def test_retry_unavailable_renders_nonempty_htmx_guidance(monkeypatch, tmp_path):
    db_path = tmp_path / "process-retry-unavailable.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    settings = _settings(extraction_jobs_inline_enabled=True)
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        runtime = client.app.state.runtime
        with UnitOfWork(runtime.engine) as uow:
            user = uow.session.query(AppUser).filter_by(email="operator@example.com").one()
            actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
            created = ExtractionJobService(
                uow.session, runtime.artifact_store(), actor=actor
            ).create_process_pdf_job(
                content=pdf,
                filename="missing-source.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="missing-source",
            )
            uow.commit()
            job_uuid = str(created.snapshot.job_id)

        executor = ExtractionJobExecutor(
            runtime.engine,
            runtime.artifact_store(),
            malware_scanner=AllowAllMalwareScanner(),
            api_key="test-key",
            process_pdf=lambda content, api_key, **kwargs: ({}, {}, "boom"),
        )
        assert executor.execute(job_uuid) is False
        with UnitOfWork(runtime.engine) as uow:
            job = JobOperationsService(uow.session).get(job_uuid)
            source = JobOperationsService(uow.session).source_artifact_for_job(job)
            assert source is not None
            runtime.artifact_store().delete(source.storage_key)

        page = client.get(f"/policies/process/jobs/{job_uuid}")
        assert "could not be read for retry" in page.text
        assert "Retry extraction" not in page.text

        retry = client.post(
            f"/policies/process/jobs/{job_uuid}/retry",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "missing-source-retry",
            },
            headers={
                "X-CSRF-Token": session.csrf_token,
                "HX-Request": "true",
            },
        )
        assert retry.status_code == 409
        assert 'id="process-policies-job-status"' in retry.text
        assert "could not be read for retry" in retry.text


def test_review_match_panel_and_create_new_blocked(monkeypatch, tmp_path):
    db_path = tmp_path / "process-match.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        legacy_party = Party(
            tenant_id=1,
            party_type="organization",
            legal_name="Ada Lovelace LLC",
            display_name="Ada Lovelace LLC",
            status="active",
        )
        uow.session.add(legacy_party)
        uow.session.flush()
        legacy_customer = Customer(full_name="Ada Lovelace LLC", party_id=legacy_party.id)
        uow.session.add(legacy_customer)
        uow.session.flush()
        account = Account(
            tenant_id=1, account_type="commercial", display_name="Existing account", status="active"
        )
        uow.session.add(account)
        uow.session.flush()
        account_id, customer_id = account.id, legacy_customer.id
        policy = Policy(
            account_id=account_id,
            policy_number="MATCH-EXACT-1",
            insured_name="Ada Lovelace",
            carrier_name="Example Mutual",
            effective_date=datetime(2026, 1, 1).date(),
            expiration_date=datetime(2027, 1, 1).date(),
            status="active",
            customer_id=legacy_customer.id,
        )
        uow.session.add(policy)
        uow.session.flush()
        PolicyLifecycleService(uow.session).ensure_master_and_term(policy)
        uow.session.flush()
        PolicyRevisionService(uow.session).create_revision(
            tenant_id=int(policy.policy_term.tenant_id),
            policy_term_id=int(policy.policy_term_id),
            snapshot=snapshot_from_policy_projection(
                policy,
                int(policy.policy_term.tenant_id),
                SourceProvenance(
                    source_kind=SOURCE_KIND_IMPORT,
                    source_system=BACKFILL_SOURCE_SYSTEM,
                ),
                vehicles=tuple(policy.vehicles),
                drivers=tuple(policy.drivers),
                coverages=tuple(policy.coverages),
                additional_interests=tuple(policy.additional_interests),
            ),
            change_kind=BACKFILL_CHANGE_KIND,
        )
        uow.commit()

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
        sha = hashlib.sha256(file_bytes).hexdigest()
        run = ExtractionRun(
            correlation_id=correlation_id or "extract-match",
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        self.session.add(run)
        self.session.commit()
        return (
            {
                "document_type": "policy",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "policy_declaration",
                },
                "policy": {
                    "insured_name": "Ada Lovelace",
                    "policy_number": "MATCH-EXACT-1",
                    "carrier_name": "Example Mutual",
                    "naic_number": "24260",
                    "effective_date": "2026-01-01",
                    "expiration_date": "2027-01-01",
                    "premium": "1200",
                },
                "coverages": [],
                "vehicles": [],
                "drivers": [],
                "_extraction_run_id": int(run.id),
                "_source_document_sha256": sha,
            },
            {"source": "test"},
            None,
        )

    monkeypatch.setattr(
        "core.extraction_service.ExtractionService.process_pdf",
        _patched,
    )
    settings = _settings(extraction_jobs_inline_enabled=True)
    session = _session(engine, role="user", email="match-op@example.com")
    pdf = _blank_pdf()
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        upload = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files={"file": ("match.pdf", pdf, "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert upload.status_code == 303
        _loc2 = upload.headers["location"]
        if _loc2.startswith("/policies/process?uploaded="):
            _q2 = client.get("/policies/process")
            import re as _re_q2

            _mm2 = _re_q2.search(r"/policies/process/jobs/([a-f0-9\-]+)", _q2.text)
            assert _mm2, "expected job href in queue"
            job_path = f"/policies/process/jobs/{_mm2.group(1)}"
        else:
            job_path = _loc2
        completion = client.get(job_path, follow_redirects=False)
        assert completion.status_code == 303
        assert completion.headers["location"] == f"{job_path}/review"
        review = client.get(f"{job_path}/review")
        assert review.status_code == 200
        review_text = re.sub(r"\s+", " ", review.text)
        assert "Existing policy found" in review_text
        assert 'id="review-diff-popover"' in review_text
        assert "confirm_existing_update" in review_text
        assert "premium" in review_text.lower()
        assert "Update existing policy" in review_text
        assert "Create as new policy" in review_text
        assert "disabled" in review_text
        assert "Open matched policy" in review_text
        assert f"?back={job_path}/review" in review_text
        assert "Customer assignment" not in review_text
        assert "Create new customer and save" not in review_text
        assert 'name="new_customer_first_name"' not in review_text
        assert 'name="new_customer_last_name"' not in review_text

        blocked = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": _state_token_from_html(review_text),
                "idempotency_key": "match-create-new",
                "duplicate_action": "create_new",
                "insured_name": "Ada Lovelace",
                "policy_number": "MATCH-EXACT-1",
                "carrier_name": "Example Mutual",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert blocked.status_code in {400, 422}

        unconfirmed_update = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": _state_token_from_html(review_text),
                "idempotency_key": "match-update-unconfirmed",
                "duplicate_action": "update_existing",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert unconfirmed_update.status_code in {400, 422}

        confirmed_update = client.post(
            f"{job_path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": _state_token_from_html(review_text),
                "idempotency_key": "match-update-confirmed",
                "reviewed_diff_token": _diff_token(review_text),
                "duplicate_action": "update_existing",
                "confirm_existing_update": "1",
                # Submit the displayed NAIC unchanged, without refreshing Differences.
                "naic_number": "24260",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert confirmed_update.status_code == 303

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="MATCH-EXACT-1").one()
        assert policy.customer_id == customer_id
        assert policy.account_id == account_id
        assert policy.premium == "1200"
        assert policy.naic_number == "24260"
        assert uow.session.get(Account, account_id).display_name == "Existing account"
        assert uow.session.get(Customer, customer_id).full_name == "Ada Lovelace LLC"
        assert uow.session.query(Account).count() == 1
        assert uow.session.query(PolicyRevision).count() == 2


def test_review_coverage_order_preserves_row_identity_and_errors():
    from core.application.dto.extraction_review import (
        ExtractionReviewCollectionEditor,
        ExtractionReviewEditableRow,
    )
    from web.presenters.process_policies import _collection_editor_view

    rows = tuple(
        ExtractionReviewEditableRow(
            index=index,
            values={"coverage_code": code, "vehicle_vin": vin},
            errors={"deductible": "Check amount"} if index == 0 else {},
        )
        for index, (code, vin) in enumerate(
            [
                ("COMP", "VIN-B"),
                ("UM_CSL", ""),
                ("UIM_BI", ""),
                ("AUTO_LIAB_CSL", ""),
                ("RENTAL", ""),
                ("COLL", "VIN-A"),
                ("MEDPAY", ""),
                ("UIM_PD", ""),
                ("AUTO_LIAB_BI", "VIN-A"),
            ]
        )
    )
    editor = ExtractionReviewCollectionEditor(kind="coverages", rows=rows)
    presented = _collection_editor_view(editor)
    assert [row.index for row in presented.rows] == [3, 2, 7, 1, 6, 4, 5, 8, 0]
    assert presented.rows[-1].errors == {"deductible": "Check amount"}
    assert editor.rows == rows

    from types import SimpleNamespace

    from web.presenters.database import present_coverage_editor

    details = present_coverage_editor(
        SimpleNamespace(id=1, version=1, vehicles=()),
        rows=[row.values for row in rows],
        errors={0: {"deductible": "Check amount"}},
    )
    assert [row.index for row in details.rows] == [row.index for row in presented.rows]
    assert details.rows[-1].errors == {"deductible": "Check amount"}


def test_upload_path_allows_multipart_larger_than_default_request_cap(monkeypatch, tmp_path):
    """The per-path cap is files x per-file bytes, not the 1 MiB general cap."""
    db_path = tmp_path / "process-body-cap-ok.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    settings = _settings(
        extraction_jobs_inline_enabled=True,
        max_request_bytes=256,
        extraction_upload_max_bytes=64 * 1024,
    )
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    pdf = _blank_pdf()
    assert len(pdf) > 256

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=[
                ("file", ("first.pdf", pdf, "application/pdf")),
                ("file", ("second.pdf", pdf, "application/pdf")),
            ],
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/policies/process?uploaded=")


def test_upload_path_rejects_body_above_batch_cap(monkeypatch, tmp_path):
    from web.middleware.security import upload_request_limits

    db_path = tmp_path / "process-body-cap-413.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    settings = _settings(extraction_jobs_inline_enabled=True, extraction_upload_max_bytes=4096)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    cap = upload_request_limits(settings)["/policies/process/uploads"]
    assert cap == 10 * 4096 + 1024 * 1024
    pdf = _blank_pdf()

    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        # Declared oversize: refused before any byte of the body is read.
        declared = client.post(
            "/policies/process/uploads",
            content=b"--x--",
            headers={
                "X-CSRF-Token": session.csrf_token,
                "Content-Type": "multipart/form-data; boundary=x",
                "Content-Length": str(cap + 1),
            },
            follow_redirects=False,
        )
        # Streamed oversize through the route's own multipart parser.
        oversized = [
            ("file", (f"doc-{i}.pdf", pdf + b"\0" * 300_000, "application/pdf")) for i in range(4)
        ]
        streamed = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=oversized,
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        # Same body through the CSRF fallback parse (no header, token in the form).
        fallback = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=oversized,
            follow_redirects=False,
        )

    assert declared.status_code == 413
    assert declared.json()["error_code"] == "payload.too_large"
    assert streamed.status_code == 413
    assert streamed.json()["error_code"] == "payload.too_large"
    assert fallback.status_code == 413
    assert fallback.json()["error_code"] == "payload.too_large"


def test_upload_over_outstanding_cap_is_reported_as_a_rejected_file(monkeypatch, tmp_path):
    db_path = tmp_path / "process-outstanding-cap.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("EXTRACTION_MAX_OUTSTANDING_JOBS_PER_USER", "1")
    # Celery mode: jobs stay queued (dispatch is a no-op recorder), so the
    # second file in the batch meets a full queue.
    settings = _settings(extraction_jobs_celery_enabled=True)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")
    dispatched: list[str] = []

    app = create_app(settings, rate_limiter=MemoryRateLimiter())
    with TestClient(app) as client:
        monkeypatch.setattr(
            app.state.runtime, "dispatch_job", lambda job_uuid: dispatched.append(job_uuid)
        )
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/policies/process")
        _, idem = _csrf_and_idempotency(page.text)
        response = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": idem},
            files=[
                ("file", ("first.pdf", _blank_pdf(width=72, height=72), "application/pdf")),
                ("file", ("second.pdf", _blank_pdf(width=144, height=144), "application/pdf")),
            ],
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        location = response.headers["location"]
        assert "uploaded=1" in location
        assert "upload_errors=1" in location
        queue_page = client.get(location)

    assert queue_page.status_code == 200
    assert "1 file(s) were rejected" in queue_page.text
    assert len(dispatched) == 1


def test_run_history_is_scoped_to_the_operator_unless_telemetry_reader(monkeypatch, tmp_path):
    db_path = tmp_path / "process-scoped.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    operator = _session(engine, role="user", email="operator@example.com")
    other = _session(engine, role="user", email="other@example.com")
    admin = _session(engine, role="admin", email="admin@example.com")
    own_run = _seed_run(engine, correlation_id="corr-own-1", actor_email="operator@example.com")
    foreign_run = _seed_run(
        engine, correlation_id="corr-foreign-1", actor_email="other@example.com"
    )
    legacy_run = _seed_run(engine, correlation_id="corr-legacy-1")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", operator.raw_token)
        operator_list = client.get("/policies/process")
        operator_own = client.get(f"/policies/process/runs/{own_run}")
        operator_foreign = client.get(f"/policies/process/runs/{foreign_run}")
        operator_legacy = client.get(f"/policies/process/runs/{legacy_run}")

        client.cookies.set("coi_session", other.raw_token)
        other_list = client.get("/policies/process")

        client.cookies.set("coi_session", admin.raw_token)
        admin_list = client.get("/policies/process")
        admin_foreign = client.get(f"/policies/process/runs/{foreign_run}")
        admin_legacy = client.get(f"/policies/process/runs/{legacy_run}")

    assert operator_list.status_code == 200
    assert f"Run #{own_run}" in operator_list.text
    assert f"Run #{foreign_run}" not in operator_list.text
    assert f"Run #{legacy_run}" not in operator_list.text
    assert "corr-foreign-1" not in operator_list.text
    assert operator_own.status_code == 200
    assert operator_foreign.status_code == 404
    assert operator_legacy.status_code == 404

    assert other_list.status_code == 200
    assert f"Run #{foreign_run}" in other_list.text
    assert f"Run #{own_run}" not in other_list.text

    assert admin_list.status_code == 200
    for run_id in (own_run, foreign_run, legacy_run):
        assert f"Run #{run_id}" in admin_list.text
    assert admin_foreign.status_code == 200
    assert admin_legacy.status_code == 200


def test_reason_code_label_map_covers_all_registered_and_contract_codes():
    from policyextract.validation.result import review_reason_code_order
    from web.presenters.process_policies import (
        DEFAULT_SYSTEM_REASON_LABEL,
        SYSTEM_REASON_LABELS,
        format_system_reason_labels,
    )

    contract_codes = (
        "MISSING_EFFECTIVE_DATE",
        "MISSING_EXPIRATION_DATE",
        "MISSING_INSURED_NAME",
        "INVALID_DATE_FORMAT",
        "AMBIGUOUS_DOCUMENT_TYPE",
        "OUTPUT_TRUNCATED",
        "PROVIDER_REFUSED",
        "PROVIDER_FINISH_REASON_UNEXPECTED",
        "VERIFICATION_INCOMPLETE",
        "MALFORMED_EXTRACTION_ROW",
        "VEHICLE_ASSIGNMENT_REQUIRED",
        "CONFLICTING_LIABILITY_LIMITS",
        "CLASSIFIER_DISAGREEMENT",
        "MULTIPLE_POLICIES_DETECTED",
        "UNMAPPED_REJECTION_REASON",
    )
    all_required_codes = tuple(dict.fromkeys((*review_reason_code_order(), *contract_codes)))
    for code in all_required_codes:
        label = SYSTEM_REASON_LABELS.get(code)
        assert isinstance(label, str) and label.strip(), f"Missing label for {code}"
        assert code not in label, f"Label for {code} must not echo raw code"
        assert format_system_reason_labels((code,)) == (label,)

    # Unknown codes fall back to static copy and never echo arbitrary input.
    fallback = format_system_reason_labels(("UNTRUSTED_RAW_VALUE",))
    assert fallback == (DEFAULT_SYSTEM_REASON_LABEL,)
    assert "UNTRUSTED_RAW_VALUE" not in fallback[0]


def test_queue_and_review_render_human_readable_reasons_for_review_and_block_plus_rejected_coverages(
    monkeypatch, tmp_path
):
    from fastapi.templating import Jinja2Templates

    from core.application.dto.operations import ExtractionJobDetail, JobSnapshot, JobStatus
    from policyextract.products.personal_auto.validators import validate_personal_auto
    from policyextract.validation import (
        ValidationFinding,
        ValidationResult,
        build_validation_metadata,
    )
    from tests.test_extraction_jobs import (
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )
    from web.presenters.process_policies import (
        SYSTEM_REASON_LABELS,
        present_process_policies_job,
    )

    db_path = tmp_path / "review-reasons-ui.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    # 1) REVIEW job with PRODUCT_MISMATCH + MISSING_INSURED_NAME
    review_job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="ui-review-reasons")
    review_payload = _saveable_payload(policy_number="CA-REV-UI-1")
    review_payload["validation"] = build_validation_metadata(
        ValidationResult(
            (
                ValidationFinding(
                    "WARNING",
                    "PRODUCT_MISMATCH",
                    "classification.policy_type",
                    "classification[0]",
                    "RAW INTERNAL PRODUCT MSG",
                ),
                ValidationFinding(
                    "WARNING",
                    "MISSING_INSURED_NAME",
                    "policy.insured_name",
                    "policy[0]",
                    "RAW INTERNAL INSURED MSG",
                ),
            )
        )
    )
    _execute_with_payload(engine, store, review_job_uuid, review_payload)

    # 2) BLOCK job with rejected coverages stripped from prepared_candidate
    block_job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="ui-block-rejected")
    block_payload = _saveable_payload(policy_number="PA-BLK-UI-1")
    block_payload["classification"] = {
        "policy_type": "personal_auto",
        "document_type": "declarations_page",
    }
    block_payload["policy"].update(
        policy_type="personal_auto",
        document_type="declarations_page",
        carrier_name="Safe Carrier",
    )
    block_payload["extraction_audit"] = {
        "rejected_coverages": [
            {"coverage_code": "UNKNOWN_X", "reason": "Unknown Code: UNKNOWN_X"},
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "reason": "not_allowed_for_policy_type:personal_auto",
            },
        ]
    }
    block_payload["validation"] = build_validation_metadata(validate_personal_auto(block_payload))
    _execute_with_payload(engine, store, block_job_uuid, block_payload)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)

        # Queue renders human-readable reasons for BOTH REVIEW and BLOCK, and no quick Save.
        queue_page = client.get("/policies/process")
        assert queue_page.status_code == 200
        assert SYSTEM_REASON_LABELS["PRODUCT_MISMATCH"] in queue_page.text
        assert SYSTEM_REASON_LABELS["MISSING_INSURED_NAME"] in queue_page.text
        assert SYSTEM_REASON_LABELS["INVALID_COVERAGE_CODE"] in queue_page.text
        assert SYSTEM_REASON_LABELS["DISALLOWED_COVERAGE_CODE"] in queue_page.text
        assert "PRODUCT_MISMATCH" not in queue_page.text
        assert "INVALID_COVERAGE_CODE" not in queue_page.text
        assert "RAW INTERNAL PRODUCT MSG" not in queue_page.text
        assert 'name="return_to" value="queue"' not in queue_page.text

        block_page = client.get(f"/policies/process/jobs/{block_job_uuid}/review")
        # Queue fast-save refuses the BLOCK job with rejected coverages.
        blocked_queue_save = client.post(
            f"/policies/process/jobs/{block_job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "block-queue-save",
                "expected_state_token": _state_token_from_html(block_page.text),
                "return_to": "queue",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert blocked_queue_save.status_code == 400
        assert "requires review" in blocked_queue_save.text
        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0

        # REVIEW screen renders the REVIEW notice and human-readable reasons.
        review_page = client.get(f"/policies/process/jobs/{review_job_uuid}/review")
        assert review_page.status_code == 200
        assert "Check the extracted details before saving." in review_page.text
        assert SYSTEM_REASON_LABELS["PRODUCT_MISMATCH"] in review_page.text
        assert SYSTEM_REASON_LABELS["MISSING_INSURED_NAME"] in review_page.text
        assert "PRODUCT_MISMATCH" not in review_page.text
        assert "RAW INTERNAL PRODUCT MSG" not in review_page.text

        # BLOCK screen renders the BLOCK notice, reason labels, and Dropped Coverages section.
        assert block_page.status_code == 200
        assert "Correct the highlighted information before saving." in block_page.text
        assert SYSTEM_REASON_LABELS["INVALID_COVERAGE_CODE"] in block_page.text
        assert SYSTEM_REASON_LABELS["DISALLOWED_COVERAGE_CODE"] in block_page.text
        assert "Dropped coverages excluded during extraction" in block_page.text
        assert "UNKNOWN_X" not in block_page.text
        assert "Unrecognized coverage" in block_page.text
        assert "CARGO_LEGAL_LIAB" in block_page.text
        assert "not_allowed_for_policy_type:personal_auto" not in block_page.text

    # Completion fragment uses warning styling and human-readable labels for REVIEW.
    from uuid import UUID

    with UnitOfWork(engine) as uow:
        actor = AuditActor(user_id=1, email="op@example.com", role="user")
        review_dto = ExtractionJobService(uow.session, store, actor=actor).get_review_for_job(
            review_job_uuid
        )
    detail = ExtractionJobDetail(
        snapshot=JobSnapshot(
            job_id=UUID(review_job_uuid),
            job_type="extraction.process_pdf",
            status=JobStatus.SUCCEEDED,
            created_at=datetime.now(UTC).replace(tzinfo=None),
            updated_at=datetime.now(UTC).replace(tzinfo=None),
        ),
        display_filename="review.pdf",
    )
    job_view = present_process_policies_job(detail, review=review_dto)
    completion_html = (
        Jinja2Templates(directory="web/templates")
        .get_template("fragments/process_policies_completion.html")
        .render(job=job_view, csrf_token="test", compact=False)
    )
    assert "Already up to date" not in completion_html
    assert "notice-warning" in completion_html
    assert "Check extracted details" in completion_html
    assert SYSTEM_REASON_LABELS["PRODUCT_MISMATCH"] in completion_html
    assert "PRODUCT_MISMATCH" not in completion_html


def test_review_save_missing_required_fields_returns_422_not_500(monkeypatch, tmp_path):
    from tests.test_extraction_jobs import (
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )

    db_path = tmp_path / "missing-required-422.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="missing-req-http")
    payload = _saveable_payload(policy_number="")
    payload["document_type"] = "unknown"
    payload["classification"] = {"policy_type": "commercial_auto", "document_type": "unknown"}
    payload["policy"].update(policy_number="", insured_name="", document_type="unknown")
    payload["coverages"] = [
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1000000},
        }
    ]
    _execute_with_payload(engine, store, job_uuid, payload)

    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)

        token = _state_token_from_html(client.get(f"{path}/review").text)
        # Missing both policy_number and insured_name -> HTTP 422 with field errors (not 500).
        both_missing = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": token,
                "idempotency_key": "missing-both",
                "policy_number": "",
                "insured_name": "",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert both_missing.status_code == 422
        assert "Policy number and insured name are required before saving." in both_missing.text
        assert 'id="error-policy_number"' in both_missing.text
        assert 'id="error-insured_name"' in both_missing.text

        # Missing insured_name alone -> HTTP 422 with inline field error.
        insured_missing = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": token,
                "idempotency_key": "missing-insured",
                "policy_number": "POL-422-OK",
                "insured_name": "",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert insured_missing.status_code == 422
        assert "Insured name is required before saving." in insured_missing.text
        assert 'id="error-insured_name"' in insured_missing.text

        # Missing policy_number alone -> HTTP 422 with inline field error.
        number_missing = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": token,
                "idempotency_key": "missing-number",
                "policy_number": "",
                "insured_name": "Valid Insured LLC",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert number_missing.status_code == 422
        assert "Policy number is required before saving." in number_missing.text
        assert 'id="error-policy_number"' in number_missing.text

        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0

        # Supplying both required fields succeeds cleanly.
        saved = client.post(
            f"{path}/save",
            data={
                "_csrf": session.csrf_token,
                "expected_state_token": token,
                "idempotency_key": "both-present-ok",
                "policy_number": "POL-422-OK",
                "insured_name": "Valid Insured LLC",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert saved.status_code == 303

    with UnitOfWork(engine) as uow:
        saved_policy = uow.session.query(Policy).filter_by(policy_number="POL-422-OK").one()
        assert saved_policy.insured_name == "Valid Insured LLC"


def _diff_token(html):
    match = re.search(r'name="reviewed_diff_token" value="([^"]+)"', html)
    assert match, "expected a token for the displayed differences"
    return match.group(1)


def test_review_rechecks_candidate_collections_and_current_policy(monkeypatch, tmp_path):
    from core.application.policy_review import PolicyReviewService
    from tests.test_extraction_jobs import (
        _execute_with_payload,
        _saveable_payload,
        _seed_user_and_job,
    )

    db_path = tmp_path / "live-review.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine, role="user", email="op@example.com")
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid, _ = _seed_user_and_job(engine, store, idempotency_key="live-review")
    payload = _saveable_payload()
    payload["policy"]["premium"] = "7200"
    payload["coverages"] = []
    vin = "1HGCM82633A004352"
    payload["vehicles"] = [{"vin": vin, "year": 2022, "make": "Demo", "model": "Test"}]
    with UnitOfWork(engine) as uow:
        assert PolicyReviewService(uow.session).save_reviewed(payload, commit=False).success
        uow.commit()
    payload["policy"]["premium"] = "8450"
    _execute_with_payload(engine, store, job_uuid, payload)
    path = f"/policies/process/jobs/{job_uuid}"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"{path}/review")
        form = {
            "_csrf": session.csrf_token,
            "expected_state_token": _state_token_from_html(page.text),
            "duplicate_action": "update_existing",
            "idempotency_key": "save-live",
            "confirm_existing_update": "1",
            "reviewed_diff_token": _diff_token(page.text),
        }

        def reject_stale(**edits):
            form.update(edits)
            response = client.post(f"{path}/save", data=form, follow_redirects=False)
            assert response.status_code in {400, 422}
            assert "Review the differences" in response.text
            assert _state_token_from_html(response.text) == form["expected_state_token"]
            assert _diff_token(response.text) != form["reviewed_diff_token"]
            form["reviewed_diff_token"] = _diff_token(response.text)
            return response.text

        for invalid in (
            {"reviewed_diff_token": ""},
            {"duplicate_action": "create_new"},
            {"relationship_type": "renewal", "related_policy_id": "1"},
        ):
            refused = client.post(f"{path}/save", data={**form, **invalid}, follow_redirects=False)
            assert refused.status_code in {400, 422}
            assert "Review the differences" in refused.text

        scalar = reject_stale(premium="9325")
        assert 'value="9325"' in scalar
        assert ">9325</p>" in scalar
        edited = reject_stale(
            **{"vehicles_present": "1", "vehicles.0.vin": vin, "vehicles.0.year": "2025"}
        )
        assert "Year: 2025" in edited
        assert 'value="2025"' in edited
        preview = client.post(
            f"{path}/review/differences",
            data={**form, "vehicles.1.vin": "1M8GDM9AXKP042788", "vehicles.1.year": "2024"},
        )
        assert preview.status_code == 200
        assert "1 added" in preview.text and "Year: 2025" in preview.text
        assert _diff_token(preview.text) != form["reviewed_diff_token"]
        invalid_row = client.post(
            f"{path}/review/differences", data={**form, "vehicles.0.year": "not-a-year"}
        )
        assert invalid_row.status_code == 422
        assert 'name="reviewed_diff_token"' not in invalid_row.text
        del form["vehicles.0.vin"], form["vehicles.0.year"]
        removed = reject_stale()
        assert "Will be removed" in removed
        assert 'name="vehicles.0.vin"' not in removed
        with UnitOfWork(engine) as uow:
            current = uow.session.query(Policy).one()
            assert current.premium == "7200" and len(current.vehicles) == 1
            concurrent_payload = {**payload, "policy": {**payload["policy"], "premium": "8100"}}
            assert (
                PolicyReviewService(uow.session)
                .save_reviewed(concurrent_payload, commit=False)
                .success
            )
            uow.commit()
        concurrent = reject_stale()
        assert ">8100</p>" in concurrent and ">9325</p>" in concurrent
        assert "Will be removed" in concurrent
        preview = client.post(f"{path}/review/differences", data=form)
        assert preview.status_code == 200
        assert "Will be removed" in preview.text and ">9325</p>" in preview.text
        assert _diff_token(preview.text) == form["reviewed_diff_token"]
        saved = client.post(f"{path}/save", data=form, follow_redirects=False)
        assert saved.status_code == 303
    with UnitOfWork(engine) as uow:
        current = uow.session.query(Policy).one()
        assert current.premium == "9325"
        assert not current.vehicles
