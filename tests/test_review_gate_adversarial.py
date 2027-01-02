"""Adversarial regression tests for save-gate, COI hydration, NAIC, presenter, and M5 fixes."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from io import BytesIO

import pytest
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from core.application import extraction_jobs as extraction_jobs_module
from core.application.artifact_storage import (
    ArtifactNotFoundError,
    ArtifactStoreUnavailableError,
    InMemoryArtifactStore,
)
from core.application.coi_summary_save import MALFORMED_COI_DATA_ERROR_CODE
from core.application.dto.operations import JobStatus
from core.application.errors import (
    ApplicationError,
    ApplicationValidationError,
    StaleVersionError,
    TooManyRequestsError,
)
from core.application.extraction_jobs import (
    FAST_SAVE_OVERRIDES_ERROR_CODE,
    FAST_SAVE_VERSION_REQUIRED_ERROR_CODE,
    INVALID_NAIC_ERROR_CODE,
    REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
    ExtractionJobExecutor,
    ExtractionJobService,
    JobReviewSaveCommand,
    compute_review_state_token,
)
from core.application.job_operations import JobOperationsService
from core.application.malware_scan import AllowAllMalwareScanner
from core.application.policy_factory import prepare_extraction_candidate
from core.application.web_sessions import WebSessionService
from core.audit import AuditActor
from core.database import AppUser, Artifact, ExtractionRun, Job, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from policyextract.products.commercial_auto.validators import validate_commercial_auto
from policyextract.validation import (
    ValidationResult,
    build_validation_metadata,
)
from web.app import create_app
from web.presenters.process_policies import (
    SYSTEM_REASON_LABELS,
    format_system_reason_labels,
    present_process_policies_job,
    present_process_policies_review,
)
from web.presenters.process_policies_decision import present_process_policies_decision
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _minimal_pdf(*, width: int = 72) -> bytes:
    buf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=72)
    writer.write(buf)
    return buf.getvalue()


def _settings(**overrides) -> WebSettings:
    values = {
        "environment": "development",
        "public_origin": "http://testserver",
        "allowed_hosts": ("testserver",),
        "gemini_api_key": "test-key",
    }
    values.update(overrides)
    return WebSettings(**values)


def _seed_user(
    engine, *, email: str = "op@example.com", role: str = "user"
) -> tuple[AuditActor, object]:
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email=email).one_or_none()
        if user is None:
            user = AppUser(email=email, role=role, status="approved")
            uow.session.add(user)
            uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        uow.commit()
        return actor, session


def _create_and_execute_job(
    engine,
    store,
    actor: AuditActor,
    payload: dict,
    *,
    idempotency_key: str,
) -> str:
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="policy.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key=idempotency_key,
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    def _fake_process_pdf(content, api_key, **kwargs):
        run = ExtractionRun(
            correlation_id=kwargs["correlation_id"],
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.utcnow(),
            completed_at=datetime.utcnow(),
            steps_json=[],
        )
        kwargs["session"].add(run)
        kwargs["session"].commit()
        result_payload = dict(payload)
        result_payload["_extraction_run_id"] = int(run.id)
        result_payload["_source_document_sha256"] = sha
        return (result_payload, {"source": "test"}, None)

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=_fake_process_pdf,
    )
    assert executor.execute(job_uuid) is True
    return job_uuid


def _pass_commercial_auto_payload(
    *,
    policy_number: str = "CA-PASS-1",
    carrier_name: str = "Example Mutual",
    naic_number: str | None = "12345",
    effective_date: str | None = "2026-01-01",
    expiration_date: str | None = "2027-01-01",
    document_type: str = "declarations_page",
) -> dict:
    policy: dict[str, object] = {
        "policy_number": policy_number,
        "insured_name": "Ada Lovelace LLC",
        "carrier_name": carrier_name,
        "policy_type": "commercial_auto",
        "document_type": document_type,
        "effective_date": effective_date,
        "expiration_date": expiration_date,
    }
    if naic_number is not None:
        policy["naic_number"] = naic_number
    payload: dict[str, object] = {
        "extractable": True,
        "document_type": document_type,
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": document_type,
        },
        "policy": policy,
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limit_structure": "csl",
                "limits": {"combined_single_limit": 1000000},
            }
        ],
        "vehicles": [],
        "drivers": [],
    }
    payload["validation"] = build_validation_metadata(validate_commercial_auto(payload))
    return payload


# ---------------------------------------------------------------------------
# Shared Reason Code Contract (4 new codes)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "CONFLICTING_LIABILITY_LIMITS",
        "CLASSIFIER_DISAGREEMENT",
        "MULTIPLE_POLICIES_DETECTED",
        "UNMAPPED_REJECTION_REASON",
    ],
)
def test_new_shared_reason_codes_have_static_pii_free_labels(code):
    label = SYSTEM_REASON_LABELS.get(code)
    assert isinstance(label, str) and label.strip()
    assert code not in label
    assert format_system_reason_labels((code,)) == (label,)


# ---------------------------------------------------------------------------
# B1: Fast-save single-read, fail-closed draft, override rejection, completion
#     fragment gate, and stale draft version / state token enforcement
# ---------------------------------------------------------------------------


def test_b1_transient_draft_read_error_fails_closed_never_saves_null_date(monkeypatch, tmp_path):
    """A repaired PASS draft MUST fail closed on storage error instead of saving NULL date."""
    db_path = tmp_path / "b1-draft-fail-closed.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    payload = _pass_commercial_auto_payload(
        policy_number="B1-NULL-DATE",
        effective_date=None,
    )
    job_uuid = _create_and_execute_job(
        engine, store, actor, payload, idempotency_key="b1-null-date"
    )

    # Operator repairs the missing effective date in a draft -> now PASS (v1).
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=actor)
        repaired = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"effective_date": "2026-01-01"},
        )
        assert repaired.system_review_disposition == "PASS"
        assert repaired.draft_version == 1
        job = JobOperationsService(uow.session).get(job_uuid)
        state_token = compute_review_state_token(job.result_summary_json)
        uow.commit()

    # Fail draft read with a transient storage error (only for review_draft keys).
    original_get = store.get

    def _fail_draft_get(key: str) -> bytes:
        if "review_draft" in key:
            raise ArtifactStoreUnavailableError("transient S3 read failure")
        return original_get(key)

    monkeypatch.setattr(store, "get", _fail_draft_get)

    # Service-level fast-save fails closed with controlled ApplicationError.
    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationError) as exc_info:
            ExtractionJobService(uow.session, store, actor=actor).save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="b1-fail-closed-svc",
                    require_pass=True,
                    expected_draft_version=1,
                    expected_state_token=state_token,
                )
            )
        assert exc_info.value.error_code == REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE
        assert uow.session.query(Policy).count() == 0

    # Route-level review save also fails closed (HTTP 503, never 500, never persists NULL date).
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-fail-closed-http",
                "save_mode": "review",
                "expected_draft_version": "1",
                "expected_state_token": state_token,
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert response.status_code == 503
        assert "review draft could not be loaded" in response.text.lower()

    with UnitOfWork(engine) as uow:
        assert uow.session.query(Policy).count() == 0

    # When storage recovers, fast-save reads result ONCE and draft ONCE, saving repaired date.
    monkeypatch.setattr(store, "get", original_get)
    get_counts: dict[str, int] = {}

    def _counting_get(key: str) -> bytes:
        get_counts[key] = get_counts.get(key, 0) + 1
        return original_get(key)

    monkeypatch.setattr(store, "get", _counting_get)
    with UnitOfWork(engine) as uow:
        saved = ExtractionJobService(uow.session, store, actor=actor).save_review(
            JobReviewSaveCommand(
                job_uuid=job_uuid,
                idempotency_key="b1-recovered-save",
                require_pass=True,
                expected_draft_version=1,
                expected_state_token=state_token,
            )
        )
        uow.commit()
    assert saved.disposition == "saved"
    assert all(count == 1 for count in get_counts.values()), f"Expected single read: {get_counts}"
    with UnitOfWork(engine) as uow:
        pol = uow.session.query(Policy).filter_by(policy_number="B1-NULL-DATE").one()
        assert pol.effective_date is not None
        assert pol.effective_date.isoformat() == "2026-01-01"


def test_b1_fast_save_rejects_blank_date_override_and_stale_version_and_completion_without_return_to(
    monkeypatch, tmp_path
):
    """Fast-save rejects overrides (422), stale version/token (409), and works without return_to."""
    db_path = tmp_path / "b1-fast-save-gates.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    # 1) PASS job
    pass_job_uuid = _create_and_execute_job(
        engine,
        store,
        actor,
        _pass_commercial_auto_payload(policy_number="B1-PASS-GATE"),
        idempotency_key="b1-pass-gate",
    )
    # 2) REVIEW job (missing effective date)
    review_job_uuid = _create_and_execute_job(
        engine,
        store,
        actor,
        _pass_commercial_auto_payload(policy_number="B1-REVIEW-GATE", effective_date=None),
        idempotency_key="b1-review-gate",
    )

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=actor)
        pass_detail = service.detail(pass_job_uuid)
        pass_review = service.get_review_for_job(pass_job_uuid)
        assert pass_detail is not None and pass_review is not None
        assert pass_review.system_review_disposition == "PASS"
        token_v0 = compute_review_state_token(pass_detail.snapshot.result_summary, draft_version=0)
        review_token = service.get_review_for_job(review_job_uuid).review_state_token

    # Verify completion fragment renders explicit fast_save inputs WITHOUT needing return_to.
    job_view = present_process_policies_job(pass_detail, review=pass_review)
    completion_html = (
        Jinja2Templates(directory="web/templates")
        .get_template("fragments/process_policies_completion.html")
        .render(job=job_view, csrf_token="tok", compact=False)
    )
    assert 'name="save_mode" value="fast_save"' in completion_html
    assert 'name="expected_draft_version"' not in completion_html
    assert f'name="expected_state_token" value="{token_v0}"' in completion_html
    assert 'name="return_to"' not in completion_html

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)

        # (b) Submitted blank-date override on fast-save -> HTTP 422, never saves.
        for extra in (
            {
                "save_mode": "fast_save",
                "expected_draft_version": "0",
                "expected_state_token": token_v0,
            },
            {"return_to": "queue"},
        ):
            override_resp = client.post(
                f"/policies/process/jobs/{pass_job_uuid}/save",
                data={
                    "_csrf": session.csrf_token,
                    "idempotency_key": f"b1-blank-override-{bool('return_to' in extra)}",
                    "effective_date": "",
                    **extra,
                },
                headers={"X-CSRF-Token": session.csrf_token},
            )
            assert override_resp.status_code == 422
            assert "cannot accept submitted field edits" in override_resp.text.lower()

        # (c) Completion-fragment save_mode="fast_save" WITHOUT return_to enforces gate on REVIEW job.
        completion_review_blocked = client.post(
            f"/policies/process/jobs/{review_job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-completion-review-blocked",
                "expected_state_token": review_token,
                "save_mode": "fast_save",
                "expected_draft_version": "0",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert completion_review_blocked.status_code == 400
        assert "requires review" in completion_review_blocked.text.lower()

        # Omitting both version and state token on explicit save_mode="fast_save" fails closed (422).
        missing_token = client.post(
            f"/policies/process/jobs/{pass_job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-missing-token",
                "save_mode": "fast_save",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert missing_token.status_code == 422

        # (d) Mutate draft to v1 -> stale v0 version and stale v0 token are rejected (409).
        with UnitOfWork(engine) as uow:
            service = ExtractionJobService(uow.session, store, actor=actor)
            service.upsert_review_draft(
                pass_job_uuid,
                expected_draft_version=0,
                policy_overrides={"insured_name": "Updated Insured LLC"},
            )
            job = JobOperationsService(uow.session).get(pass_job_uuid)
            token_v1 = compute_review_state_token(job.result_summary_json, draft_version=1)
            uow.commit()
        assert token_v1 != token_v0

        stale_version = client.post(
            f"/policies/process/jobs/{pass_job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-stale-version",
                "save_mode": "fast_save",
                "expected_draft_version": "0",
                "expected_state_token": token_v0,
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert stale_version.status_code == 409

        stale_token = client.post(
            f"/policies/process/jobs/{pass_job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-stale-token",
                "save_mode": "fast_save",
                "expected_draft_version": "1",
                "expected_state_token": token_v0,
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert stale_token.status_code == 409

        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0

        # Even a current queue button cannot approve a draft without review.
        blocked = client.post(
            f"/policies/process/jobs/{pass_job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-no-quick-draft",
                "save_mode": "fast_save",
                "expected_state_token": token_v1,
            },
            follow_redirects=False,
        )
        assert blocked.status_code == 409
        # Explicit review of this same draft succeeds.
        ok = client.post(
            f"/policies/process/jobs/{pass_job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-fresh-v1-ok",
                "save_mode": "review",
                "expected_draft_version": "1",
                "expected_state_token": token_v1,
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert ok.status_code == 303

    with UnitOfWork(engine) as uow:
        saved = uow.session.query(Policy).filter_by(policy_number="B1-PASS-GATE").one()
        assert saved.insured_name == "Updated Insured LLC"


def test_b1_service_fast_save_rejects_overrides_and_missing_version_token():
    """Verify error codes exported for B1 match contract."""
    assert FAST_SAVE_OVERRIDES_ERROR_CODE == "validation.fast_save_overrides_rejected"
    assert FAST_SAVE_VERSION_REQUIRED_ERROR_CODE == "validation.fast_save_version_required"


# ---------------------------------------------------------------------------
# H1: Malformed COI nested structures return HTTP 422 (never HTTP 500)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_name,payload",
    [
        (
            "string-limits-on-coi-row",
            {
                "extractable": True,
                "document_type": "certificate_of_insurance",
                "policy_data_source": "coi_summary",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "certificate_of_insurance",
                },
                "coi_summary": {
                    "insured": {"name": "Malformed Fleet LLC"},
                    "policies": [
                        {
                            "policy_number": "COI-BAD-1",
                            "carrier_name": "Carrier",
                            "policy_type": "commercial_auto",
                            "limits": "$1,000,000 CSL",
                        }
                    ],
                },
            },
        ),
        (
            "non-list-coi-policies-container",
            {
                "extractable": True,
                "document_type": "certificate_of_insurance",
                "policy_data_source": "coi_summary",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "certificate_of_insurance",
                },
                "coi_summary": {
                    "insured": {"name": "Malformed Fleet LLC"},
                    "policies": {"policy_number": "COI-BAD-2"},
                },
            },
        ),
        (
            "non-list-vehicles-and-string-producer",
            {
                "extractable": True,
                "document_type": "certificate_of_insurance",
                "policy_data_source": "coi_summary",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "certificate_of_insurance",
                },
                "vehicles": "not-a-list",
                "coi_summary": {
                    "insured": {"name": "Malformed Fleet LLC"},
                    "producer": "Producer String",
                    "policies": [
                        {
                            "policy_number": "COI-BAD-3",
                            "carrier_name": "Carrier",
                            "limits": {"liability_limit": "$1,000,000"},
                        }
                    ],
                },
            },
        ),
        (
            "string-limits-on-coverage-row",
            {
                "extractable": True,
                "document_type": "declarations_page",
                "classification": {
                    "policy_type": "commercial_auto",
                    "document_type": "declarations_page",
                },
                "policy": {
                    "policy_number": "COV-BAD-4",
                    "insured_name": "Malformed Fleet LLC",
                    "carrier_name": "Carrier",
                },
                "coverages": [{"coverage_code": "AUTO_LIAB_CSL", "limits": "$1,000,000"}],
            },
        ),
    ],
)
def test_h1_malformed_coi_and_nested_containers_return_422_never_500(
    monkeypatch, tmp_path, case_name, payload
):
    db_path = tmp_path / f"h1-{case_name}.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    job_uuid = _create_and_execute_job(
        engine, store, actor, payload, idempotency_key=f"h1-{case_name}"
    )

    with TestClient(
        create_app(_settings(), rate_limiter=MemoryRateLimiter()),
        raise_server_exceptions=False,
    ) as client:
        client.cookies.set("coi_session", session.raw_token)

        # Hydration on review page renders safe unavailable notice (HTTP 200, never 500).
        review_page = client.get(f"/policies/process/jobs/{job_uuid}/review")
        assert review_page.status_code == 200
        assert "Review unavailable" in review_page.text

        # Queue stays healthy too (never 500).
        queue_page = client.get("/policies/process")
        assert queue_page.status_code == 200

        with UnitOfWork(engine) as uow:
            token = compute_review_state_token(
                JobOperationsService(uow.session).get(job_uuid).result_summary_json
            )
        # Save endpoint returns controlled HTTP 422 (never HTTP 500).
        save_resp = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": f"h1-save-{case_name}",
                "expected_state_token": token,
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert save_resp.status_code == 422

    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError) as exc_info:
            ExtractionJobService(uow.session, store, actor=actor).save_review(
                JobReviewSaveCommand(job_uuid=job_uuid, idempotency_key=f"h1-svc-{case_name}")
            )
        assert exc_info.value.error_code == MALFORMED_COI_DATA_ERROR_CODE
        assert exc_info.value.field_errors
        assert uow.session.query(Policy).count() == 0


# ---------------------------------------------------------------------------
# H2: Malformed NAIC edits MUST NOT reach PASS, save NULL, or fuzzy-substitute
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "carrier_name,document_type",
    [
        ("Example Mutual", "declarations_page"),
        ("Progressive", "declarations_page"),
        ("Progressive", "policy_declaration"),
    ],
)
def test_h2_malformed_naic_edit_blocks_pass_and_never_saves_null_or_fuzzy_carrier(
    monkeypatch, tmp_path, carrier_name, document_type
):
    db_path = tmp_path / f"h2-{carrier_name}-{document_type}.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    payload = _pass_commercial_auto_payload(
        policy_number="H2-NAIC-1",
        carrier_name=carrier_name,
        naic_number="12345",
        document_type=document_type,
    )
    job_uuid = _create_and_execute_job(
        engine, store, actor, payload, idempotency_key=f"h2-{carrier_name}-{document_type}"
    )

    # prepare_extraction_candidate directly preserves malformed explicit NAIC (no NULL, no 24260).
    edited_candidate = prepare_extraction_candidate(
        {**payload, "policy": {**payload["policy"], "naic_number": "123"}}
    )
    assert edited_candidate["policy"]["naic_number"] == "123"

    # Editing valid "12345" -> "123" in draft MUST be BLOCK with INVALID_NAIC (never PASS).
    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=actor)
        initial = service.get_review_for_job(job_uuid)
        assert initial is not None
        assert initial.system_review_disposition == "PASS"

        bad_draft = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"naic_number": "123"},
        )
        assert bad_draft.system_review_disposition == "BLOCK"
        assert "INVALID_NAIC" in bad_draft.system_reason_codes
        naic_field = next(f for f in bad_draft.editable_policy_fields if f.name == "naic_number")
        assert naic_field.value == "123"
        assert naic_field.error
        uow.commit()

    # Route save with "123" MUST fail with HTTP 422 and persist ZERO policies.
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        bad_save = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "h2-bad-save",
                "expected_state_token": bad_draft.review_state_token,
                "naic_number": "123",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert bad_save.status_code == 422
        assert "five-digit" in bad_save.text.lower() or "naic" in bad_save.text.lower()

        # Fast-save on the malformed-NAIC draft is also blocked.
        bad_fast_save = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "h2-bad-fast-save",
                "expected_state_token": bad_draft.review_state_token,
                "save_mode": "fast_save",
                "expected_draft_version": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert bad_fast_save.status_code == 409

    with UnitOfWork(engine) as uow:
        with pytest.raises(ApplicationValidationError) as exc_info:
            ExtractionJobService(uow.session, store, actor=actor).save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="h2-bad-svc",
                    policy_overrides={"naic_number": "123"},
                )
            )
        assert exc_info.value.error_code == INVALID_NAIC_ERROR_CODE
        assert uow.session.query(Policy).count() == 0


def test_h2_intentional_naic_clear_is_distinct_from_malformed_input(monkeypatch, tmp_path):
    """Clearing NAIC to '' / whitespace stays PASS and saves cleanly without INVALID_NAIC."""
    db_path = tmp_path / "h2-clear-naic.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, _session = _seed_user(engine)
    store = InMemoryArtifactStore()

    payload = _pass_commercial_auto_payload(
        policy_number="H2-CLEAR-1",
        carrier_name="Example Mutual",
        naic_number="12345",
    )
    job_uuid = _create_and_execute_job(engine, store, actor, payload, idempotency_key="h2-clear")

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=actor)
        cleared = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"naic_number": "   "},
        )
        assert cleared.system_review_disposition == "PASS"
        assert "INVALID_NAIC" not in cleared.system_reason_codes
        saved = service.save_review(
            JobReviewSaveCommand(
                job_uuid=job_uuid,
                idempotency_key="h2-clear-save",
            )
        )
        assert saved.disposition == "saved"
        uow.commit()

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="H2-CLEAR-1").one()
        assert policy.naic_number is None


# ---------------------------------------------------------------------------
# H5: Untrusted unknown coverage codes NEVER echoed in UI presenter / HTML
# ---------------------------------------------------------------------------


def test_h5_unknown_rejected_coverage_code_never_appears_in_presenter_or_html(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "h5-no-echo.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    marker = "SENSITIVE-MARKER-12345"
    payload = _pass_commercial_auto_payload(policy_number="H5-NO-ECHO-1")
    payload["extraction_audit"] = {
        "rejected_coverages": [
            {"coverage_code": marker, "reason": f"Unknown Code: {marker}"},
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "reason": "not_allowed_for_policy_type:personal_auto",
            },
        ]
    }
    payload["validation"] = build_validation_metadata(validate_commercial_auto(payload))
    job_uuid = _create_and_execute_job(engine, store, actor, payload, idempotency_key="h5-no-echo")

    with UnitOfWork(engine) as uow:
        review = ExtractionJobService(uow.session, store, actor=actor).get_review_for_job(job_uuid)
        assert review is not None
        view = present_process_policies_review(review)
        labels = [item.label for item in view.rejected_coverages]
        assert "Unrecognized coverage" in labels
        assert any("CARGO_LEGAL_LIAB" in label for label in labels)
        assert all(marker not in label for label in labels)
        assert all(marker not in item.reason for item in view.rejected_coverages)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        html = client.get(f"/policies/process/jobs/{job_uuid}/review").text
        assert marker not in html
        assert "Unrecognized coverage" in html
        assert "CARGO_LEGAL_LIAB" in html


# ---------------------------------------------------------------------------
# M1: Display limit (40) is NOT used as save-safety boundary
# ---------------------------------------------------------------------------


def test_m1_40_resolved_plus_1_unresolved_malformed_coverage_blocks_pass_and_fast_save(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "m1-past-40.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    payload = _pass_commercial_auto_payload(policy_number="M1-41ST-1")
    payload["extraction_audit"] = {
        "rejected_coverages": [
            *[
                {
                    "coverage_code": "COMP",
                    "reason": "COMP: Deductible is required",
                    "resolved_by_verification": True,
                }
                for _ in range(40)
            ],
            {"coverage_code": "", "reason": "malformed_coverage_row"},
        ]
    }
    # Simulate empty source validation metadata (e.g., before rules.py catches unmapped reasons).
    payload["validation"] = build_validation_metadata(ValidationResult(()))
    job_uuid = _create_and_execute_job(engine, store, actor, payload, idempotency_key="m1-41st")

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=actor)
        review = service.get_review_for_job(job_uuid)
        assert review is not None
        assert review.system_review_disposition == "REVIEW"
        assert "UNMAPPED_REJECTION_REASON" in review.system_reason_codes
        assert len(review.rejected_coverages) == 1
        assert review.rejected_coverages[0].reason_code == "MALFORMED_COVERAGE_ROW"

        detail = service.detail(job_uuid)
        assert detail is not None
        decision = present_process_policies_decision(detail, review=review)
        assert decision.can_save_extracted is False

        with pytest.raises(ApplicationValidationError, match="requires review"):
            service.save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="m1-fast-save-blocked",
                    require_pass=True,
                )
            )
        assert uow.session.query(Policy).count() == 0

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        review_html = client.get(f"/policies/process/jobs/{job_uuid}/review").text
        assert "Dropped coverages excluded during extraction" in review_html
        resp = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "m1-http-fast-save",
                "expected_state_token": review.review_state_token,
                "save_mode": "fast_save",
                "expected_draft_version": "0",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert resp.status_code == 400
        assert "requires review" in resp.text.lower()

    with UnitOfWork(engine) as uow:
        assert uow.session.query(Policy).count() == 0


# ---------------------------------------------------------------------------
# M5: Artifact store network I/O stays outside open DB transactions
# ---------------------------------------------------------------------------


def test_m5_worker_result_upload_runs_outside_db_transaction_and_fences_cancellation(
    tmp_path, monkeypatch
):
    engine = init_db(str(tmp_path / "m5-worker.db"))
    actor, _ = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    active_uows = 0
    put_uow_counts: list[int] = []

    class _TrackingUoW(UnitOfWork):
        def __enter__(self):
            nonlocal active_uows
            res = super().__enter__()
            active_uows += 1
            return res

        def __exit__(self, exc_type, exc_value, traceback):
            nonlocal active_uows
            try:
                return super().__exit__(exc_type, exc_value, traceback)
            finally:
                active_uows -= 1

    class _TrackingStore:
        backend_name = "memory"

        def put(self, key, data, *, content_type=None):
            if key.endswith("result.json") or "/result_" in key:
                put_uow_counts.append(active_uows)
            return base_store.put(key, data, content_type=content_type)

        def get(self, key):
            return base_store.get(key)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    tracking_store = _TrackingStore()
    monkeypatch.setattr(extraction_jobs_module, "UnitOfWork", _TrackingUoW)

    # 1) Normal worker execution: result upload happens with 0 active UoWs.
    job_uuid = _create_and_execute_job(
        engine,
        tracking_store,
        actor,
        _pass_commercial_auto_payload(policy_number="M5-WORKER-1"),
        idempotency_key="m5-worker-1",
    )
    assert put_uow_counts == [0]
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.SUCCEEDED.value

    # 2) Cancellation arrives during result upload -> job becomes CANCELLED and orphan deleted.
    pdf = _minimal_pdf(width=96)
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        created = ExtractionJobService(uow.session, base_store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="cancel-during-upload.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m5-worker-cancel",
        )
        uow.commit()
        cancel_job_uuid = str(created.snapshot.job_id)

    uploaded_keys: list[str] = []

    class _CancelDuringUploadStore:
        backend_name = "memory"

        def put(self, key, data, *, content_type=None):
            stored = base_store.put(key, data, content_type=content_type)
            if key.startswith(f"extractions/{cancel_job_uuid}/result"):
                uploaded_keys.append(key)
                # Simulate operator cancelling job while S3 upload is in flight.
                with UnitOfWork(engine) as cancel_uow:
                    JobOperationsService(cancel_uow.session, actor=actor).request_cancel(
                        cancel_job_uuid
                    )
                    cancel_uow.commit()
            return stored

        def get(self, key):
            return base_store.get(key)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    executor = ExtractionJobExecutor(
        engine,
        _CancelDuringUploadStore(),
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda content, api_key, **kwargs: (
            _pass_commercial_auto_payload(policy_number="M5-CANCELLED"),
            {"source": "test"},
            None,
        ),
    )
    assert executor.execute(cancel_job_uuid) is True
    assert uploaded_keys
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(cancel_job_uuid)
        assert job.status == JobStatus.CANCELLED.value
    with pytest.raises(ArtifactNotFoundError):
        base_store.get(uploaded_keys[0])


def test_m5_review_reads_draft_writes_and_upload_quarantine_run_outside_open_db_transactions(
    tmp_path,
):
    """Verify artifact_store I/O runs with session.in_transaction() == False across all paths."""
    engine = init_db(str(tmp_path / "m5-service-io.db"))
    actor, _ = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    active_session_ref: list = [None]
    observed_tx_states: list[tuple[str, str, bool]] = []

    class _TxCheckingStore:
        backend_name = "memory"

        def _record(self, op: str, key: str) -> None:
            sess = active_session_ref[0]
            if sess is not None:
                observed_tx_states.append((op, key, bool(sess.in_transaction())))

        def put(self, key, data, *, content_type=None):
            self._record("put", key)
            return base_store.put(key, data, content_type=content_type)

        def get(self, key):
            self._record("get", key)
            return base_store.get(key)

        def delete(self, key):
            self._record("delete", key)
            return base_store.delete(key)

        def stat(self, key):
            self._record("stat", key)
            return base_store.stat(key)

    store = _TxCheckingStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()

    # 1) Upload quarantine storage: put() runs outside DB transaction.
    with UnitOfWork(engine) as uow:
        active_session_ref[0] = uow.session
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="m5-upload.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m5-upload-1",
        )
        uow.commit()
        active_session_ref[0] = None
    job_uuid = str(created.snapshot.job_id)
    assert any(op == "put" and not in_tx for op, _key, in_tx in observed_tx_states)
    assert all(not in_tx for _op, _key, in_tx in observed_tx_states), observed_tx_states

    # Execute extraction so result artifact exists.
    executor = ExtractionJobExecutor(
        engine,
        base_store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda content, api_key, **kwargs: (
            _pass_commercial_auto_payload(policy_number="M5-IO-1"),
            {"source": "test"},
            None,
        ),
    )
    assert executor.execute(job_uuid) is True

    # 2) Review read + source document read: get() runs outside DB transaction.
    observed_tx_states.clear()
    with UnitOfWork(engine) as uow:
        active_session_ref[0] = uow.session
        review = ExtractionJobService(uow.session, store, actor=actor).get_review_for_job(job_uuid)
        assert review is not None and review.available
        active_session_ref[0] = None
    assert observed_tx_states
    assert all(not in_tx for _op, _key, in_tx in observed_tx_states), observed_tx_states

    observed_tx_states.clear()
    with UnitOfWork(engine) as uow:
        active_session_ref[0] = uow.session
        doc = ExtractionJobService(uow.session, store, actor=actor).get_source_document(job_uuid)
        assert doc is not None
        active_session_ref[0] = None
    assert observed_tx_states
    assert all(not in_tx for _op, _key, in_tx in observed_tx_states), observed_tx_states

    # 3) Draft write: get() AND put() run outside DB transaction.
    observed_tx_states.clear()
    with UnitOfWork(engine) as uow:
        active_session_ref[0] = uow.session
        drafted = ExtractionJobService(uow.session, store, actor=actor).upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "M5 Draft Insured LLC"},
        )
        assert drafted.draft_version == 1
        uow.commit()
        active_session_ref[0] = None
    assert any(op == "put" and "review_draft" in key for op, key, _ in observed_tx_states)
    assert all(not in_tx for _op, _key, in_tx in observed_tx_states), observed_tx_states

    # 4) Save review: result get() and draft get() run outside DB transaction;
    #    delete() runs post-commit (also outside DB transaction!).
    observed_tx_states.clear()
    with UnitOfWork(engine) as uow:
        active_session_ref[0] = uow.session
        saved = ExtractionJobService(uow.session, store, actor=actor).save_review(
            JobReviewSaveCommand(
                job_uuid=job_uuid,
                idempotency_key="m5-save-1",
                require_pass=True,
                expected_draft_version=1,
            )
        )
        assert saved.disposition == "saved"
        uow.commit()
        active_session_ref[0] = None
    assert any(op == "get" and "review_draft" in key for op, key, _ in observed_tx_states)
    assert all(not in_tx for _op, _key, in_tx in observed_tx_states), observed_tx_states


def test_m5_concurrent_draft_version_change_during_upload_raises_stale_and_cleans_orphan(tmp_path):
    """Fenced DB recheck after draft PUT catches concurrent updates and deletes orphan blob."""
    engine = init_db(str(tmp_path / "m5-draft-race.db"))
    actor, _ = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    job_uuid = _create_and_execute_job(
        engine,
        base_store,
        actor,
        _pass_commercial_auto_payload(policy_number="M5-RACE-1"),
        idempotency_key="m5-race-1",
    )

    orphan_keys: list[str] = []

    class _RaceStore:
        backend_name = "memory"

        def put(self, key, data, *, content_type=None):
            stored = base_store.put(key, data, content_type=content_type)
            if "review_draft" in key:
                orphan_keys.append(key)
                # Another session advances review_draft_version while PUT was in flight.
                with UnitOfWork(engine) as race_uow:
                    job = JobOperationsService(race_uow.session).get(job_uuid)
                    summary = dict(job.result_summary_json or {})
                    summary["review_draft_version"] = 9
                    job.result_summary_json = summary
                    race_uow.commit()
            return stored

        def get(self, key):
            return base_store.get(key)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    with UnitOfWork(engine) as uow:
        with pytest.raises(StaleVersionError):
            ExtractionJobService(uow.session, _RaceStore(), actor=actor).upsert_review_draft(
                job_uuid,
                expected_draft_version=0,
                policy_overrides={"insured_name": "Loser Edit"},
            )
    assert orphan_keys
    with pytest.raises(ArtifactNotFoundError):
        base_store.get(orphan_keys[0])


def test_m5_concurrent_upload_cap_race_during_quarantine_put_cleans_orphan(tmp_path):
    """Fenced FOR UPDATE cap recheck after quarantine PUT cleans up orphan PDF."""
    engine = init_db(str(tmp_path / "m5-upload-race.db"))
    actor, _ = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    orphan_keys: list[str] = []

    class _CapRaceStore:
        backend_name = "memory"

        def put(self, key, data, *, content_type=None):
            stored = base_store.put(key, data, content_type=content_type)
            orphan_keys.append(key)
            # Simulate a concurrent upload filling the actor's cap while S3 PUT was in flight.
            with UnitOfWork(engine) as race_uow:
                ExtractionJobService(
                    race_uow.session,
                    base_store,
                    actor=actor,
                    max_outstanding_jobs_per_user=1,
                ).create_process_pdf_job(
                    content=_minimal_pdf(width=144),
                    filename="winner.pdf",
                    content_type="application/pdf",
                    sha256=hashlib.sha256(_minimal_pdf(width=144)).hexdigest(),
                    idempotency_key="m5-cap-winner",
                )
                race_uow.commit()
            return stored

        def get(self, key):
            return base_store.get(key)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    with UnitOfWork(engine) as uow:
        with pytest.raises(TooManyRequestsError):
            ExtractionJobService(
                uow.session,
                _CapRaceStore(),
                actor=actor,
                max_outstanding_jobs_per_user=1,
            ).create_process_pdf_job(
                content=pdf,
                filename="loser.pdf",
                content_type="application/pdf",
                sha256=sha,
                idempotency_key="m5-cap-loser",
            )
    assert orphan_keys
    with pytest.raises(ArtifactNotFoundError):
        base_store.get(orphan_keys[0])
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Job).count() == 1
        assert uow.session.query(Artifact).count() == 1


def test_b1_concurrent_draft_change_during_save_read_raises_stale_version(tmp_path):
    """If draft version changes while save_review reads S3, Phase 3 fence rejects with StaleVersionError."""
    engine = init_db(str(tmp_path / "b1-save-race.db"))
    actor, _ = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    job_uuid = _create_and_execute_job(
        engine,
        base_store,
        actor,
        _pass_commercial_auto_payload(policy_number="B1-RACE-1"),
        idempotency_key="b1-race-1",
    )

    with UnitOfWork(engine) as uow:
        ExtractionJobService(uow.session, base_store, actor=actor).upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Version One LLC"},
        )
        uow.commit()

    mutated = False

    class _DraftMutatingStore:
        backend_name = "memory"

        def get(self, key):
            nonlocal mutated
            data = base_store.get(key)
            if "review_draft" in key and not mutated:
                mutated = True
                with UnitOfWork(engine) as other_uow:
                    ExtractionJobService(
                        other_uow.session, base_store, actor=actor
                    ).upsert_review_draft(
                        job_uuid,
                        expected_draft_version=1,
                        policy_overrides={"insured_name": "Version Two LLC"},
                    )
                    other_uow.commit()
            return data

        def put(self, key, data, *, content_type=None):
            return base_store.put(key, data, content_type=content_type)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    with UnitOfWork(engine) as uow:
        with pytest.raises(StaleVersionError):
            ExtractionJobService(uow.session, _DraftMutatingStore(), actor=actor).save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="b1-race-save",
                    require_pass=True,
                    expected_draft_version=1,
                )
            )
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Policy).count() == 0


def test_m1_45_unresolved_rejections_cap_display_at_40_while_blocking_fast_save(tmp_path):
    """Display preview stays capped at 40 items while save-safety still blocks PASS and fast-save."""
    engine = init_db(str(tmp_path / "m1-45-unresolved.db"))
    actor, _ = _seed_user(engine)
    store = InMemoryArtifactStore()

    payload = _pass_commercial_auto_payload(policy_number="M1-45-1")
    payload["extraction_audit"] = {
        "rejected_coverages": [
            {"coverage_code": "", "reason": "malformed_coverage_row"} for _ in range(45)
        ]
    }
    payload["validation"] = build_validation_metadata(ValidationResult(()))
    job_uuid = _create_and_execute_job(engine, store, actor, payload, idempotency_key="m1-45")

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, store, actor=actor)
        review = service.get_review_for_job(job_uuid)
        assert review is not None
        assert len(review.rejected_coverages) == 40
        assert review.system_review_disposition != "PASS"
        with pytest.raises(ApplicationValidationError, match="requires review"):
            service.save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="m1-45-fast-save",
                    require_pass=True,
                )
            )
        assert uow.session.query(Policy).count() == 0


def test_m5_http_upload_route_runs_quarantine_put_with_zero_open_uows(monkeypatch, tmp_path):
    """HTTP upload route keeps S3 quarantine PUT completely outside any open DB UnitOfWork."""
    db_path = tmp_path / "m5-http-upload.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    _actor, session = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    active_uows = 0
    put_uow_counts: list[int] = []

    class _TrackingStore:
        backend_name = "memory"

        def put(self, key, data, *, content_type=None):
            if key.startswith("uploads/"):
                put_uow_counts.append(active_uows)
            return base_store.put(key, data, content_type=content_type)

        def get(self, key):
            return base_store.get(key)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    tracking_store = _TrackingStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: tracking_store)

    app = create_app(
        _settings(extraction_jobs_celery_enabled=True), rate_limiter=MemoryRateLimiter()
    )

    class _TrackedUoWWrapper:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            nonlocal active_uows
            res = self._inner.__enter__()
            active_uows += 1
            return res

        def __exit__(self, exc_type, exc_value, traceback):
            nonlocal active_uows
            try:
                return self._inner.__exit__(exc_type, exc_value, traceback)
            finally:
                active_uows -= 1

    with TestClient(app) as client:
        orig_uow_factory = app.state.runtime.unit_of_work
        monkeypatch.setattr(
            app.state.runtime,
            "unit_of_work",
            lambda: _TrackedUoWWrapper(orig_uow_factory()),
        )
        monkeypatch.setattr(app.state.runtime, "dispatch_job", lambda job_uuid: True)
        client.cookies.set("coi_session", session.raw_token)
        resp = client.post(
            "/policies/process/uploads",
            data={"_csrf": session.csrf_token, "idempotency_key": "m5-http-upload-key"},
            files={"file": ("policy.pdf", _minimal_pdf(), "application/pdf")},
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        assert "uploaded=1" in resp.headers["location"]

    assert put_uow_counts == [0]


def test_m5_worker_lease_lost_during_result_upload_cleans_orphan(tmp_path):
    """If worker lease is stolen while result upload is in flight, orphan blob is deleted cleanly."""
    engine = init_db(str(tmp_path / "m5-worker-lease-lost.db"))
    actor, _ = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    with UnitOfWork(engine) as uow:
        created = ExtractionJobService(uow.session, base_store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="lease-lost.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m5-lease-lost",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    uploaded_keys: list[str] = []

    class _LeaseStealingStore:
        backend_name = "memory"

        def put(self, key, data, *, content_type=None):
            stored = base_store.put(key, data, content_type=content_type)
            if key.startswith(f"extractions/{job_uuid}/result"):
                uploaded_keys.append(key)
                with UnitOfWork(engine) as steal_uow:
                    job = JobOperationsService(steal_uow.session).get(job_uuid)
                    job.lease_token = "stolen-by-other-worker"
                    steal_uow.commit()
            return stored

        def get(self, key):
            return base_store.get(key)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    executor = ExtractionJobExecutor(
        engine,
        _LeaseStealingStore(),
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda content, api_key, **kwargs: (
            _pass_commercial_auto_payload(policy_number="M5-STOLEN"),
            {"source": "test"},
            None,
        ),
    )
    assert executor.execute(job_uuid) is False
    assert uploaded_keys
    with pytest.raises(ArtifactNotFoundError):
        base_store.get(uploaded_keys[0])
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.status == JobStatus.RUNNING.value
        assert job.lease_token == "stolen-by-other-worker"


def test_b1_aba_draft_bypass_rejected_when_state_token_omitted(monkeypatch, tmp_path):
    """ABA draft replacement (v1 A -> discard -> v1 B) cannot bypass state token on fast-save."""
    db_path = tmp_path / "b1-aba.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    job_uuid = _create_and_execute_job(
        engine,
        store,
        actor,
        _pass_commercial_auto_payload(policy_number="B1-ABA-1"),
        idempotency_key="b1-aba-init",
    )

    # Save Draft A at v1 -> capture tok_a -> discard to v0 -> save Draft B at v1 (tok_b != tok_a).
    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Draft A Insured LLC"},
        )
        job = JobOperationsService(uow.session).get(job_uuid)
        tok_a = compute_review_state_token(job.result_summary_json, draft_version=1)
        uow.commit()

    with UnitOfWork(engine) as uow:
        ExtractionJobService(uow.session, store, actor=actor).discard_review_draft(job_uuid)
        uow.commit()

    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Draft B Insured LLC"},
        )
        job = JobOperationsService(uow.session).get(job_uuid)
        tok_b = compute_review_state_token(job.result_summary_json, draft_version=1)
        uow.commit()
    assert tok_a != tok_b

    # Service-level ABA bypass with expected_draft_version=1 and expected_state_token=None fails.
    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        with pytest.raises(ApplicationValidationError) as exc_info:
            svc.save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="b1-aba-svc-no-token",
                    require_pass=True,
                    expected_draft_version=1,
                    expected_state_token=None,
                    require_state_token=True,
                )
            )
        assert exc_info.value.error_code == FAST_SAVE_VERSION_REQUIRED_ERROR_CODE
        assert uow.session.query(Policy).count() == 0

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        # HTTP fast-save omitting expected_state_token (even with expected_draft_version="1") -> 422.
        no_tok = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-aba-http-no-token",
                "save_mode": "fast_save",
                "expected_draft_version": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert no_tok.status_code == 422

        # HTTP fast-save with stale tok_a -> 409.
        stale_tok = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-aba-http-stale-token",
                "save_mode": "fast_save",
                "expected_draft_version": "1",
                "expected_state_token": tok_a,
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert stale_tok.status_code == 409

        # Only current tok_b succeeds and persists Draft B.
        ok = client.post(
            f"/policies/process/jobs/{job_uuid}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "b1-aba-http-ok",
                "save_mode": "review",
                "expected_draft_version": "1",
                "expected_state_token": tok_b,
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert ok.status_code == 303

    with UnitOfWork(engine) as uow:
        saved = uow.session.query(Policy).filter_by(policy_number="B1-ABA-1").one()
        assert saved.insured_name == "Draft B Insured LLC"


def test_m5_discard_review_draft_and_corpus_methods_run_store_io_outside_db_transactions(
    monkeypatch, tmp_path
):
    """discard_review_draft and all corpus service/route methods keep artifact_store I/O outside DB tx."""
    from core.application.evaluation_corpus import validate_corpus_intake

    db_path = tmp_path / "m5-discard-corpus.db"
    private_root = tmp_path / "private-corpus"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(private_root))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine, role="admin", email="m5-admin@example.com")
    base_store = InMemoryArtifactStore()
    active_session_ref: list = [None]
    observed_tx_states: list[tuple[str, str, bool]] = []

    class _TxCheckingStore:
        backend_name = "memory"

        def _record(self, op: str, key: str) -> None:
            sess = active_session_ref[0]
            if sess is not None:
                observed_tx_states.append((op, key, bool(sess.in_transaction())))

        def put(self, key, data, *, content_type=None):
            self._record("put", key)
            return base_store.put(key, data, content_type=content_type)

        def get(self, key):
            self._record("get", key)
            return base_store.get(key)

        def delete(self, key):
            self._record("delete", key)
            return base_store.delete(key)

        def stat(self, key):
            self._record("stat", key)
            return base_store.stat(key)

    store = _TxCheckingStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)

    # 1) discard_review_draft: both result get() and post-commit draft delete() run outside tx.
    review_job_uuid = _create_and_execute_job(
        engine,
        base_store,
        actor,
        _pass_commercial_auto_payload(policy_number="M5-DISC-1"),
        idempotency_key="m5-discard-job",
    )
    with UnitOfWork(engine) as uow:
        ExtractionJobService(uow.session, base_store, actor=actor).upsert_review_draft(
            review_job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Temporary Draft LLC"},
        )
        uow.commit()

    observed_tx_states.clear()
    with UnitOfWork(engine) as uow:
        active_session_ref[0] = uow.session
        discarded = ExtractionJobService(uow.session, store, actor=actor).discard_review_draft(
            review_job_uuid
        )
        assert discarded.available is True
        assert discarded.has_draft is False
        uow.commit()
        active_session_ref[0] = None
    assert any(op == "get" for op, _key, _in_tx in observed_tx_states)
    assert any(op == "delete" for op, _key, _in_tx in observed_tx_states)
    assert all(not in_tx for _op, _key, in_tx in observed_tx_states), observed_tx_states

    # 2) Evaluation corpus methods: detail, review, saved_label, compare, save, and compare route.
    pdf = _minimal_pdf()
    sha = hashlib.sha256(pdf).hexdigest()
    intake = validate_corpus_intake(
        policy_type="commercial_auto",
        document_type="declarations_page",
        carrier="progressive",
        tier="private",
        scanned=False,
        compare_mode="structured",
        source_filename="corpus-m5.pdf",
    )
    with UnitOfWork(engine) as uow:
        created = ExtractionJobService(uow.session, base_store, actor=actor).create_corpus_pdf_job(
            content=pdf,
            filename="corpus-m5.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m5-corpus-upload",
            intake=intake,
        )
        uow.commit()
        corpus_job_uuid = str(created.snapshot.job_id)

    executor = ExtractionJobExecutor(
        engine,
        base_store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="test-key",
        process_pdf=lambda content, api_key, **kwargs: (
            _pass_commercial_auto_payload(policy_number="M5-CORPUS-1"),
            {"source": "test"},
            None,
        ),
    )
    assert executor.execute(corpus_job_uuid) is True

    label_items = [
        ("insured_name", "M5 Corpus Insured LLC"),
        ("policy_number", "M5-CORPUS-1"),
        ("section_policy", "listed"),
        ("section_vehicles", "none"),
        ("section_coverages", "none"),
        ("expected_disposition", "PASS"),
    ]

    for step_name, fn in (
        ("corpus_detail", lambda svc: svc.corpus_detail(corpus_job_uuid)),
        ("get_corpus_review_for_job", lambda svc: svc.get_corpus_review_for_job(corpus_job_uuid)),
        ("saved_corpus_label", lambda svc: svc.saved_corpus_label(corpus_job_uuid)),
        (
            "compare_corpus_label",
            lambda svc: svc.compare_corpus_label(corpus_job_uuid, items=label_items),
        ),
        (
            "save_corpus_case_for_job",
            lambda svc: svc.save_corpus_case_for_job(
                corpus_job_uuid,
                items=label_items,
                env={"EXTRACTION_PRIVATE_ACCURACY_ROOT": str(private_root)},
            ),
        ),
    ):
        observed_tx_states.clear()
        with UnitOfWork(engine) as uow:
            active_session_ref[0] = uow.session
            svc = ExtractionJobService(uow.session, store, actor=actor)
            fn(svc)
            if step_name in {"compare_corpus_label", "save_corpus_case_for_job"}:
                uow.commit()
            active_session_ref[0] = None
        assert all(not in_tx for _op, _key, in_tx in observed_tx_states), (
            step_name,
            observed_tx_states,
        )

    # Also prove corpus_detail runs artifact_store.stat() outside DB tx on a FAILED corpus job.
    with UnitOfWork(engine) as uow:
        failed_created = ExtractionJobService(
            uow.session, base_store, actor=actor
        ).create_corpus_pdf_job(
            content=pdf,
            filename="corpus-m5-failed.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m5-corpus-upload-failed",
            intake=intake,
        )
        uow.commit()
        failed_corpus_uuid = str(failed_created.snapshot.job_id)
    with UnitOfWork(engine) as uow:
        failed_job = JobOperationsService(uow.session).get(failed_corpus_uuid)
        failed_job.status = JobStatus.FAILED.value
        uow.commit()
    observed_tx_states.clear()
    with UnitOfWork(engine) as uow:
        active_session_ref[0] = uow.session
        failed_detail = ExtractionJobService(uow.session, store, actor=actor).corpus_detail(
            failed_corpus_uuid
        )
        assert failed_detail is not None and failed_detail.can_retry is True
        active_session_ref[0] = None
    assert any(op == "stat" for op, _key, _in_tx in observed_tx_states), observed_tx_states
    assert all(not in_tx for _op, _key, in_tx in observed_tx_states), observed_tx_states

    # Verify HTTP POST /admin/evaluation-corpus/jobs/{uuid}/compare commits before corpus_detail.
    # Use a fresh unsaved corpus job so compare_corpus_label writes corpus_pipeline_shown=True
    # and corpus_detail still exercises artifact_store.stat().
    with UnitOfWork(engine) as uow:
        created_2 = ExtractionJobService(
            uow.session, base_store, actor=actor
        ).create_corpus_pdf_job(
            content=pdf,
            filename="corpus-m5-compare.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="m5-corpus-upload-compare",
            intake=intake,
        )
        uow.commit()
        compare_job_uuid = str(created_2.snapshot.job_id)
    assert executor.execute(compare_job_uuid) is True

    route_tx_states: list[tuple[str, str, bool]] = []

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        app = client.app

        class _TxInspectingStore:
            backend_name = "memory"

            def _record(self, op: str, key: str) -> None:
                sess = active_session_ref[0]
                route_tx_states.append((op, key, bool(sess.in_transaction()) if sess else False))

            def put(self, key, data, *, content_type=None):
                self._record("put", key)
                return base_store.put(key, data, content_type=content_type)

            def get(self, key):
                self._record("get", key)
                return base_store.get(key)

            def delete(self, key):
                self._record("delete", key)
                return base_store.delete(key)

            def stat(self, key):
                self._record("stat", key)
                return base_store.stat(key)

        tracked_store = _TxInspectingStore()
        orig_jobs = app.state.runtime.extraction_jobs

        def _tracked_jobs(db_session, *, actor=None):
            svc = orig_jobs(db_session, actor=actor)
            svc.artifact_store = tracked_store
            active_session_ref[0] = db_session
            return svc

        monkeypatch.setattr(app.state.runtime, "extraction_jobs", _tracked_jobs)
        client.cookies.set("coi_session", session.raw_token)
        resp = client.post(
            f"/admin/evaluation-corpus/jobs/{compare_job_uuid}/compare",
            data={"_csrf": session.csrf_token, **dict(label_items)},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert resp.status_code == 200

    assert any(op == "get" for op, _key, _in_tx in route_tx_states), route_tx_states
    assert all(not in_tx for _op, _key, in_tx in route_tx_states), route_tx_states


# --- CA-1 regressions: two-tab discard, ABA state tokens, draft integrity, NAIC clear ---


def test_ca1_stale_http_discard_returns_409_and_preserves_newer_draft(monkeypatch, tmp_path):
    """Stale tab discard (v1 vs v2) and missing freshness token must return 409 and keep v2."""
    db_path = tmp_path / "ca1-stale-discard.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid = _create_and_execute_job(
        engine,
        store,
        actor,
        _pass_commercial_auto_payload(policy_number="CA1-DISC-1"),
        idempotency_key="ca1-stale-discard",
    )

    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        v1 = svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Tab One First Edit"},
        )
        v1_token = v1.review_state_token
        v2 = svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=1,
            expected_state_token=v1_token,
            require_state_token=True,
            policy_overrides={"insured_name": "Tab Two Newer Edit"},
        )
        assert v2.draft_version == 2
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        # Removing the entire review is subject to the same snapshot check.
        skipped = client.post(
            f"/policies/process/jobs/{job_uuid}/skip",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": v1.skip_idempotency_key,
                "expected_state_token": v1_token,
            },
            follow_redirects=False,
        )
        assert skipped.status_code == 409
        assert 'value="Tab Two Newer Edit"' in skipped.text
        removed = client.post(
            f"/policies/process/jobs/{job_uuid}/discard",
            data={"_csrf": session.csrf_token, "expected_state_token": v1_token},
            headers={"HX-Request": "true", "HX-Target": "section#process-policies-queue"},
        )
        assert removed.status_code == 409
        assert "The latest version is still in the queue." in removed.text
        assert "Continue review" in removed.text
        assert 'name="save_mode" value="fast_save"' not in removed.text
        # 1) Stale v1 discard from Tab 1 returns 409 with clear warning and fresh v2 data.
        stale = client.post(
            f"/policies/process/jobs/{job_uuid}/review/draft/discard",
            data={
                "_csrf": session.csrf_token,
                "expected_draft_version": "1",
                "expected_state_token": v1_token,
            },
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )
        assert stale.status_code == 409
        assert "The latest saved draft is now shown. Review it before discarding." in stale.text
        assert 'value="Tab Two Newer Edit"' in stale.text
        assert f'name="expected_state_token" value="{v2.review_state_token}"' in stale.text

        # 2) Missing freshness fields also fail closed with 409 and preserve v2.
        missing = client.post(
            f"/policies/process/jobs/{job_uuid}/review/draft/discard",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )
        assert missing.status_code == 409

    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.result_summary_json["review_draft_version"] == 2
        review = ExtractionJobService(uow.session, store, actor=actor).get_review_for_job(job_uuid)
        fields = {field.name: field.value for field in review.editable_policy_fields}
        assert fields["insured_name"] == "Tab Two Newer Edit"


@pytest.mark.parametrize("action", ["discard", "open_then_edit"])
def test_ca1_storage_read_race_preserves_newer_draft(tmp_path, action):
    """A slow read must not attach the new token to the old draft's content."""
    engine = init_db(str(tmp_path / "ca1-discard-race.db"))
    actor, _ = _seed_user(engine)
    base_store = InMemoryArtifactStore()
    job_uuid = _create_and_execute_job(
        engine,
        base_store,
        actor,
        _pass_commercial_auto_payload(policy_number="CA1-RACE-1"),
        idempotency_key="ca1-discard-race",
    )
    with UnitOfWork(engine) as uow:
        initial = ExtractionJobService(uow.session, base_store, actor=actor).upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"insured_name": "Initial Draft"},
        )
        uow.commit()

    raced = []

    class _RaceStore:
        backend_name = "memory"

        def get(self, key):
            data = base_store.get(key)
            if not raced and (action == "discard" or "review_draft" in key):
                raced.append(key)
                with UnitOfWork(engine) as race_uow:
                    ExtractionJobService(
                        race_uow.session, base_store, actor=actor
                    ).upsert_review_draft(
                        job_uuid,
                        expected_draft_version=1,
                        policy_overrides={"insured_name": "Concurrent Newer Draft"},
                    )
                    race_uow.commit()
            return data

        def put(self, key, data, *, content_type=None):
            return base_store.put(key, data, content_type=content_type)

        def delete(self, key):
            return base_store.delete(key)

        def stat(self, key):
            return base_store.stat(key)

    with UnitOfWork(engine) as uow:
        service = ExtractionJobService(uow.session, _RaceStore(), actor=actor)
        if action == "discard":
            with pytest.raises(StaleVersionError):
                service.discard_review_draft(job_uuid)
        else:
            opened = service.get_review_for_job(job_uuid)
            assert opened.review_state_token == initial.review_state_token
            assert opened.draft_version == initial.draft_version
            with pytest.raises(StaleVersionError):
                service.upsert_review_draft(
                    job_uuid,
                    expected_state_token=opened.review_state_token,
                    policy_overrides={"insured_name": "Stale edits"},
                )

    assert raced
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        assert job.result_summary_json["review_draft_version"] == 2
        review = ExtractionJobService(uow.session, base_store, actor=actor).get_review_for_job(
            job_uuid
        )
        fields = {field.name: field.value for field in review.editable_policy_fields}
        assert fields["insured_name"] == "Concurrent Newer Draft"


def test_ca1_aba_replaced_draft_blocked_across_all_http_paths_and_fresh_replay_works(
    monkeypatch, tmp_path
):
    """ABA v1(A)->discard->v1(B) rejects stale review/queue/fast_save/autosave/discard forms."""
    db_path = tmp_path / "ca1-aba.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    actor, session = _seed_user(engine)
    store = InMemoryArtifactStore()
    monkeypatch.setattr("web.app._build_artifact_store", lambda settings: store)
    job_uuid = _create_and_execute_job(
        engine,
        store,
        actor,
        _pass_commercial_auto_payload(policy_number="CA1-ABA-1"),
        idempotency_key="ca1-aba",
    )

    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        draft_a = svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"effective_date": "2026-02-01"},
        )
        token_a = draft_a.review_state_token
        svc.discard_review_draft(
            job_uuid,
            expected_draft_version=1,
            expected_state_token=token_a,
            require_freshness=True,
        )
        draft_b = svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"effective_date": "2026-03-01"},
        )
        token_b = draft_b.review_state_token
        uow.commit()

    assert draft_a.draft_version == 1 and draft_b.draft_version == 1
    assert token_a != token_b

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        headers = {"X-CSRF-Token": session.csrf_token}
        base = f"/policies/process/jobs/{job_uuid}"

        # Stale review save with old token or missing token -> 409
        for payload in (
            {
                "_csrf": session.csrf_token,
                "idempotency_key": "aba-review-old",
                "save_mode": "review",
                "expected_draft_version": "1",
                "expected_state_token": token_a,
                "effective_date": "2026-02-01",
            },
            {
                "_csrf": session.csrf_token,
                "idempotency_key": "aba-no-form-metadata",
                "effective_date": "2026-02-01",
            },
            {
                "_csrf": session.csrf_token,
                "idempotency_key": "aba-review-missing",
                "save_mode": "review",
                "expected_draft_version": "1",
                "effective_date": "2026-02-01",
            },
        ):
            resp = client.post(f"{base}/save", data=payload, headers=headers)
            assert resp.status_code == 409

        # Legacy return_to=queue without token -> 422; with old token -> 409
        queue_missing = client.post(
            f"{base}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "aba-queue-missing",
                "return_to": "queue",
                "expected_draft_version": "1",
            },
            headers=headers,
        )
        assert queue_missing.status_code == 422

        queue_old = client.post(
            f"{base}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "aba-queue-old",
                "return_to": "queue",
                "expected_draft_version": "1",
                "expected_state_token": token_a,
            },
            headers=headers,
        )
        assert queue_old.status_code == 409

        # Fast-save with old token -> 409
        fast_old = client.post(
            f"{base}/save",
            data={
                "_csrf": session.csrf_token,
                "idempotency_key": "aba-fast-old",
                "save_mode": "fast_save",
                "expected_draft_version": "1",
                "expected_state_token": token_a,
            },
            headers=headers,
        )
        assert fast_old.status_code == 409

        # Autosave and discard with old token -> 409
        autosave_old = client.post(
            f"{base}/review/draft",
            data={
                "_csrf": session.csrf_token,
                "expected_draft_version": "1",
                "expected_state_token": token_a,
                "effective_date": "2026-02-01",
            },
            headers={**headers, "HX-Request": "true"},
        )
        assert autosave_old.status_code == 409

        discard_old = client.post(
            f"{base}/review/draft/discard",
            data={
                "_csrf": session.csrf_token,
                "expected_draft_version": "1",
                "expected_state_token": token_a,
            },
            headers={**headers, "HX-Request": "true"},
        )
        assert discard_old.status_code == 409

        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0

        # Current v1(B) save succeeds, and idempotent replay with same key still succeeds.
        fresh_data = {
            "_csrf": session.csrf_token,
            "idempotency_key": "aba-fresh-save",
            "save_mode": "review",
            "expected_draft_version": "1",
            "expected_state_token": token_b,
            "effective_date": "2026-03-01",
        }
        saved = client.post(
            f"{base}/save", data=fresh_data, headers=headers, follow_redirects=False
        )
        assert saved.status_code == 303
        replay = client.post(
            f"{base}/save", data=fresh_data, headers=headers, follow_redirects=False
        )
        assert replay.status_code == 303

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        assert str(policy.effective_date)[:10] == "2026-03-01"


def test_ca1_missing_collection_is_not_an_intentional_deletion():
    edited = {"collection_flags": {"drivers": True}}
    with pytest.raises(ApplicationError) as exc:
        extraction_jobs_module._validate_review_draft_payload(edited)
    assert exc.value.error_code == REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE
    cleared = {**edited, "driver_drafts": []}
    assert extraction_jobs_module._validate_review_draft_payload(cleared) == cleared


def test_ca1_draft_byte_integrity_and_legacy_fallback(tmp_path):
    """Stored draft bytes must match recorded SHA-256 and expected schema; legacy drafts still work."""
    engine = init_db(str(tmp_path / "ca1-integrity.db"))
    actor, _ = _seed_user(engine)
    store = InMemoryArtifactStore()
    job_uuid = _create_and_execute_job(
        engine,
        store,
        actor,
        _pass_commercial_auto_payload(policy_number="CA1-INT-1"),
        idempotency_key="ca1-integrity",
    )

    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        view = svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"effective_date": "2026-02-01"},
        )
        token = view.review_state_token
        job = JobOperationsService(uow.session).get(job_uuid)
        draft_key = str(JobOperationsService(uow.session).draft_artifact_for_job(job).storage_key)
        original_bytes = store.get(draft_key)
        uow.commit()

    # 1) Valid JSON '{}' fails both digest and structure checks -> unavailable, never saves original.
    store.delete(draft_key)
    store.put(draft_key, b"{}", content_type="application/json")
    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        with pytest.raises(ApplicationError) as exc_info:
            svc.save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="ca1-int-empty",
                    require_pass=True,
                    expected_draft_version=1,
                    expected_state_token=token,
                    require_state_token=True,
                )
            )
        assert exc_info.value.error_code == REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE
        unavailable = svc.get_review_for_job(job_uuid)
        assert unavailable is not None and unavailable.available is False

    # 2) Valid-structure tampered JSON (digest mismatch) also fails closed.
    tampered = json.dumps(
        {
            "policy_overrides": {"effective_date": "2026-09-09"},
            "collection_flags": {
                "vehicles": False,
                "drivers": False,
                "coverages": False,
                "interests": False,
            },
            "vehicle_drafts": [],
            "driver_drafts": [],
            "coverage_drafts": [],
            "interest_drafts": [],
            "match_meta": {},
        }
    ).encode("utf-8")
    store.delete(draft_key)
    store.put(draft_key, tampered, content_type="application/json")
    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        with pytest.raises(ApplicationError) as exc_info:
            svc.save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key="ca1-int-tampered",
                    require_pass=True,
                    expected_draft_version=1,
                    expected_state_token=token,
                    require_state_token=True,
                )
            )
        assert exc_info.value.error_code == REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE
        assert uow.session.query(Policy).count() == 0

    # 3) Legacy draft compatibility: summary lacks review_draft_sha256, Artifact.sha256 matches
    #    partial legacy dict {"policy_overrides": ...} -> loads and saves cleanly.
    legacy_bytes = json.dumps({"policy_overrides": {"insured_city": "Legacy City"}}).encode("utf-8")
    store.delete(draft_key)
    store.put(draft_key, legacy_bytes, content_type="application/json")
    with UnitOfWork(engine) as uow:
        job = JobOperationsService(uow.session).get(job_uuid)
        artifact = JobOperationsService(uow.session).draft_artifact_for_job(job)
        artifact.sha256 = hashlib.sha256(legacy_bytes).hexdigest()
        summary = dict(job.result_summary_json or {})
        summary.pop("review_draft_sha256", None)
        job.result_summary_json = summary
        uow.commit()

    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        review = svc.get_review_for_job(job_uuid)
        assert review is not None and review.available is True
        fields = {field.name: field.value for field in review.editable_policy_fields}
        assert fields["insured_city"] == "Legacy City"
        saved = svc.save_review(
            JobReviewSaveCommand(
                job_uuid=job_uuid,
                idempotency_key="ca1-int-legacy-ok",
                expected_draft_version=1,
                expected_state_token=review.review_state_token,
                require_state_token=True,
            )
        )
        assert saved.disposition == "saved"
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert uow.session.query(Policy).one().insured_city == "Legacy City"
    assert original_bytes


@pytest.mark.parametrize(
    ("carrier_name", "override_naic", "expect_saved"),
    [
        ("Insurance Company", "", True),
        ("Progressive", "", True),
        ("Example Mutual", "", True),
        ("Progressive", "123", False),
    ],
)
def test_ca1_explicit_naic_clear_preserved_through_save_and_canonical_update(
    tmp_path, carrier_name, override_naic, expect_saved
):
    """Explicit NAIC clear keeps naic_number=None across initial save and canonical updates."""
    engine = init_db(str(tmp_path / f"ca1-naic-{carrier_name.replace(' ', '_')}.db"))
    actor, _ = _seed_user(engine)
    store = InMemoryArtifactStore()
    payload = _pass_commercial_auto_payload(
        policy_number="CA1-NAIC-1",
        carrier_name=carrier_name,
        naic_number="24260",
    )
    job_uuid = _create_and_execute_job(
        engine, store, actor, payload, idempotency_key="ca1-naic-init"
    )

    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        draft = svc.upsert_review_draft(
            job_uuid,
            expected_draft_version=0,
            policy_overrides={"naic_number": override_naic},
        )
        token = draft.review_state_token
        uow.commit()

    if not expect_saved:
        assert draft.system_review_disposition == "BLOCK"
        with UnitOfWork(engine) as uow:
            with pytest.raises(ApplicationError):
                ExtractionJobService(uow.session, store, actor=actor).save_review(
                    JobReviewSaveCommand(
                        job_uuid=job_uuid,
                        idempotency_key="ca1-naic-malformed",
                        require_pass=True,
                        expected_draft_version=1,
                        expected_state_token=token,
                        require_state_token=True,
                    )
                )
        with UnitOfWork(engine) as uow:
            assert uow.session.query(Policy).count() == 0
        return

    assert draft.system_review_disposition == "PASS"
    with UnitOfWork(engine) as uow:
        saved = ExtractionJobService(uow.session, store, actor=actor).save_review(
            JobReviewSaveCommand(
                job_uuid=job_uuid,
                idempotency_key="ca1-naic-save-1",
                require_pass=True,
                expected_draft_version=1,
                expected_state_token=token,
                require_state_token=True,
            )
        )
        assert saved.disposition == "saved"
        uow.commit()

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        assert policy.naic_number is None
        from core.application.coi_query import CoiQueryService
        from core.coi_payload import COIService

        assert COIService.build_generation_payload(policy)["naic_number"] == ""
        assert CoiQueryService(uow.session, actor=actor).compose_defaults(policy).naic_number == ""

    # Also verify updating an existing policy that canonically HAS a NAIC with an explicit clear.
    job_uuid_restore = _create_and_execute_job(
        engine, store, actor, payload, idempotency_key="ca1-naic-restore"
    )
    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        review_restore = svc.get_review_for_job(job_uuid_restore)
        assert review_restore is not None
        saved_restore = svc.save_review(
            JobReviewSaveCommand(
                job_uuid=job_uuid_restore,
                idempotency_key="ca1-naic-save-restore",
                duplicate_action="update_existing",
                confirm_existing_update=True,
                reviewed_diff_token=review_restore.reviewed_diff_token,
                expected_draft_version=review_restore.draft_version,
                expected_state_token=review_restore.review_state_token,
                require_state_token=True,
            )
        )
        assert saved_restore.disposition == "saved"
        uow.commit()

    with UnitOfWork(engine) as uow:
        assert uow.session.query(Policy).one().naic_number == "24260"

    job_uuid_2 = _create_and_execute_job(
        engine, store, actor, payload, idempotency_key="ca1-naic-update"
    )
    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        draft_2 = svc.upsert_review_draft(
            job_uuid_2,
            expected_draft_version=0,
            policy_overrides={"naic_number": ""},
        )
        saved_2 = svc.save_review(
            JobReviewSaveCommand(
                job_uuid=job_uuid_2,
                idempotency_key="ca1-naic-save-2",
                duplicate_action="update_existing",
                confirm_existing_update=True,
                expected_draft_version=1,
                reviewed_diff_token=draft_2.reviewed_diff_token,
                expected_state_token=draft_2.review_state_token,
                require_state_token=True,
            )
        )
        assert saved_2.disposition == "saved"
        uow.commit()

    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        assert policy.naic_number is None


@pytest.mark.parametrize(
    ("case_id", "alt_overrides", "expect_fast_save"),
    [
        ("diff_carrier", {"carrier_name": "Other Mutual", "naic_number": "23456"}, False),
        ("diff_dates", {"effective_date": "2027-01-01", "expiration_date": "2028-01-01"}, False),
        ("exact_echo", {}, True),
    ],
)
def test_ca1_same_number_additional_policy_conflicts_block_fast_save(
    tmp_path, case_id, alt_overrides, expect_fast_save
):
    """Pipeline -> job execution -> fast-save blocks conflicting same-number additional policies."""
    from tests import test_pipeline_adversarial as p

    raw = p._clean_ca_dec_payload()
    alt = dict(raw["policy"])
    alt.update(alt_overrides)
    raw["additional_policies"] = [alt]

    provider = p._ScriptedProvider(
        [p.StructuredGenerationResult(text=json.dumps(raw), finish_reason="STOP")]
    )
    extracted, _, err = p.ExtractionPipeline(
        provider, cache=p.FileResultCache(tmp_path / f"cache-{case_id}")
    ).run(p._ca_dec_pdf())
    assert err is None and extracted is not None

    engine = init_db(str(tmp_path / f"ca1-multi-{case_id}.db"))
    actor, _ = _seed_user(engine)
    store = InMemoryArtifactStore()
    job_uuid = _create_and_execute_job(
        engine, store, actor, extracted, idempotency_key=f"ca1-multi-{case_id}"
    )

    with UnitOfWork(engine) as uow:
        svc = ExtractionJobService(uow.session, store, actor=actor)
        review = svc.get_review_for_job(job_uuid)
        assert review is not None
        if expect_fast_save:
            assert review.system_review_disposition == "PASS"
            saved = svc.save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key=f"ca1-multi-save-{case_id}",
                    require_pass=True,
                    expected_draft_version=review.draft_version,
                    expected_state_token=review.review_state_token,
                    require_state_token=True,
                )
            )
            assert saved.disposition == "saved"
            uow.commit()
        else:
            assert review.system_review_disposition == "REVIEW"
            with pytest.raises(ApplicationValidationError):
                svc.save_review(
                    JobReviewSaveCommand(
                        job_uuid=job_uuid,
                        idempotency_key=f"ca1-multi-save-{case_id}",
                        require_pass=True,
                        expected_draft_version=review.draft_version,
                        expected_state_token=review.review_state_token,
                        require_state_token=True,
                    )
                )

    with UnitOfWork(engine) as uow:
        assert (uow.session.query(Policy).count() == 1) is expect_fast_save
