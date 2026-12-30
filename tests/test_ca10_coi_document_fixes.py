"""Provider-free regression tests for CA-10 (CA-4 B01, B02, B04, B06)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from core import business_time
from core.application.coi_coverage_overrides import (
    GL_LIMITS_DEFAULT,
    GL_LIMITS_OPTION_1M,
    GL_LIMITS_OPTION_2M,
    coverage_include_default,
    default_gl_limits_choice,
)
from core.application.coi_query import CoiQueryService
from core.application.web_sessions import WebSessionService
from core.database import AppUser, Coverage, DocumentIssuance, Policy, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

REPO_ROOT = Path(__file__).resolve().parent.parent


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _session(engine, *, role: str = "user", email: str = "operator@example.com"):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _write_holders(path: Path) -> None:
    path.write_text(
        '[{"name":"Acme Logistics","address":"100 Dock St","city":"Seattle","state":"WA","zip":"98101","email":"coi@acme.example"}]',
        encoding="utf-8",
    )


def _patch_holders(monkeypatch, path: Path) -> None:
    monkeypatch.setattr("core.application.coi_query.DEFAULT_HOLDERS_PATH", path)
    monkeypatch.setattr("core.application.coi_composition.DEFAULT_HOLDERS_PATH", path)


# ---------------------------------------------------------------------------
# B01: COI GL default contradicts policy coverages & Auto limit bleeds into GL
# ---------------------------------------------------------------------------


def test_b01_coverage_include_default_requires_meaningful_limit():
    """Legacy True boolean without an actual extracted limit must not default on."""
    assert coverage_include_default(True, "") is False
    assert coverage_include_default(True, None) is False
    assert coverage_include_default(True, "N/A") is False
    assert coverage_include_default(True, "$1,000,000") is True
    assert coverage_include_default(False, "$1,000,000") is False


def test_b01_default_gl_limits_choice_never_borrows_auto_liability_limit(monkeypatch):
    """Auto liability_limit must never drive the GL Limits preset."""
    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.resolve_policy_limits",
        lambda policy: object(),
    )
    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.format_policy_limits",
        lambda limits: {
            "general_liability_limit": "",
            "gl_occurrence_limit": "",
            "gl_general_aggregate": "",
            "liability_limit": "$1,000,000",
        },
    )
    assert default_gl_limits_choice(SimpleNamespace()) == GL_LIMITS_DEFAULT

    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.format_policy_limits",
        lambda limits: {
            "general_liability_limit": "$1,000,000",
            "gl_occurrence_limit": "$1,000,000",
            "gl_general_aggregate": "$2,000,000",
            "liability_limit": "$750,000",
        },
    )
    assert default_gl_limits_choice(SimpleNamespace()) == GL_LIMITS_OPTION_2M

    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.format_policy_limits",
        lambda limits: {
            "general_liability_limit": "$1,000,000",
            "gl_occurrence_limit": "$1,000,000",
            "gl_general_aggregate": "",
            "liability_limit": "$2,000,000",
        },
    )
    assert default_gl_limits_choice(SimpleNamespace()) == GL_LIMITS_OPTION_1M

    # $10M / $12M limits must never substring-match 1M or 2M presets.
    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.format_policy_limits",
        lambda limits: {
            "general_liability_limit": "",
            "gl_occurrence_limit": "",
            "gl_general_aggregate": "$10,000,000",
            "liability_limit": "",
        },
    )
    assert default_gl_limits_choice(SimpleNamespace()) == GL_LIMITS_DEFAULT

    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.format_policy_limits",
        lambda limits: {
            "general_liability_limit": "",
            "gl_occurrence_limit": "",
            "gl_general_aggregate": "$12,000,000",
            "liability_limit": "",
        },
    )
    assert default_gl_limits_choice(SimpleNamespace()) == GL_LIMITS_DEFAULT


def test_b01_auto_only_policy_does_not_default_general_liability_on(monkeypatch, tmp_path):
    """Auto-only policy (even with ORM default has_general_liability=True) keeps GL unchecked."""
    db_path = tmp_path / "b01-auto-only.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    engine = init_db(str(db_path))
    session = _session(engine)

    with UnitOfWork(engine) as uow:
        today = business_time.today()
        auto_policy = Policy(
            policy_number="AUTO-ONLY-1",
            insured_name="Highway Freight LLC",
            carrier_name="Example Mutual",
            policy_type="commercial_auto",
            status="active",
            effective_date=today - timedelta(days=10),
            expiration_date=today + timedelta(days=355),
            # Deliberately leave ORM defaults (has_general_liability=True, has_auto_liability=True)
            # and NO physical-damage schedule so damage.scheduled is False.
        )
        auto_policy.coverages.append(
            Coverage(
                coverage_code="AUTO_LIAB_CSL",
                family="auto_liability",
                combined_single_limit=1_000_000,
            )
        )
        gl_policy = Policy(
            policy_number="AUTO-PLUS-GL-1",
            insured_name="Combo Freight LLC",
            carrier_name="Example Mutual",
            policy_type="commercial_auto",
            status="active",
            effective_date=today - timedelta(days=10),
            expiration_date=today + timedelta(days=355),
        )
        gl_policy.coverages.extend(
            [
                Coverage(
                    coverage_code="AUTO_LIAB_CSL",
                    family="auto_liability",
                    combined_single_limit=1_000_000,
                ),
                Coverage(
                    coverage_code="GL_OCCURRENCE",
                    family="general_liability",
                    per_occurrence=1_000_000,
                ),
                Coverage(
                    coverage_code="GL_AGGREGATE",
                    family="general_liability",
                    aggregate=2_000_000,
                ),
            ]
        )
        uow.session.add_all([auto_policy, gl_policy])
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, auto_policy)
        seed_policy_master_term_and_baseline(uow.session, gl_policy)
        auto_id = int(auto_policy.id)
        gl_id = int(gl_policy.id)
        uow.commit()

    with UnitOfWork(engine) as uow:
        query_svc = CoiQueryService(uow.session, holders_path=holders)
        auto_defaults = query_svc.compose_defaults(uow.session.get(Policy, auto_id))
        assert auto_defaults.has_general_liability is False
        assert auto_defaults.extracted_has_general_liability is False
        assert auto_defaults.has_auto_liability is True
        assert auto_defaults.extracted_has_auto_liability is True
        assert auto_defaults.liability_limit == "$1,000,000 CSL"

        gl_defaults = query_svc.compose_defaults(uow.session.get(Policy, gl_id))
        assert gl_defaults.has_general_liability is True
        assert gl_defaults.extracted_has_general_liability is True
        assert gl_defaults.gl_limits_preset == GL_LIMITS_OPTION_2M
        assert gl_defaults.has_auto_liability is True

        # Aggregate-only GL (missing GL_OCCURRENCE) must NOT auto-enable GL and
        # expand into an unextracted $1M occurrence preset.
        agg_only_policy = Policy(
            policy_number="GL-AGG-ONLY-1",
            insured_name="Aggregate Only LLC",
            carrier_name="Example Mutual",
            policy_type="commercial_auto",
            status="active",
            effective_date=business_time.today() - timedelta(days=10),
            expiration_date=business_time.today() + timedelta(days=355),
        )
        agg_only_policy.coverages.append(
            Coverage(
                coverage_code="GL_AGGREGATE",
                family="general_liability",
                aggregate=2_000_000,
            )
        )
        agg_defaults = query_svc.compose_defaults(agg_only_policy)
        assert agg_defaults.has_general_liability is False
        assert agg_defaults.extracted_has_general_liability is False

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"/coi/create?policy_id={auto_id}&holder=Acme%20Logistics&mode=single")
        assert page.status_code == 200
        # GL checkbox exists, is NOT checked, and shows "Not extracted for this policy."
        assert 'name="has_general_liability" value="on"' in page.text
        gl_block = page.text.split('name="has_general_liability"')[1].split(
            'name="has_auto_liability"'
        )[0]
        assert "checked" not in gl_block
        assert "Not extracted for this policy." in gl_block
        assert 'id="gl-limits-preset"' not in gl_block

        # Manually checking GL shows the explicit warning.
        manual_gl = client.post(
            "/coi/create/compose-defaults",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(auto_id),
                "holder": "Acme Logistics",
                "mode": "single",
                "coi_type": "Certificate Holder",
                "has_general_liability": "on",
                "has_auto_liability": "on",
                "liability_limit": "$1,000,000",
                "description": "",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert manual_gl.status_code == 200
        assert (
            "General Liability was not extracted for this policy — only enable if adding manually."
            in manual_gl.text
        )


# ---------------------------------------------------------------------------
# B02: Missing policy fields must render blank, never literal "None"
# ---------------------------------------------------------------------------


def test_b02_cancellation_and_no_loss_forms_never_render_literal_none(monkeypatch, tmp_path):
    db_path = tmp_path / "b02-null-fields.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)

    with UnitOfWork(engine) as uow:
        today = business_time.today()
        policy = Policy(
            policy_number="NULL-FIELDS-1",
            insured_name="Sparse Carrier LLC",
            carrier_name=None,
            underwriter_name=None,
            naic_number=None,
            insured_address=None,
            insured_city=None,
            insured_state_code=None,
            insured_zip=None,
            policy_type="commercial_auto",
            status="active",
            effective_date=today - timedelta(days=5),
            expiration_date=today + timedelta(days=360),
        )
        uow.session.add(policy)
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        policy_id = int(policy.id)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        for path in (
            f"/cancellation/create?policy_id={policy_id}",
            f"/no-loss/create?policy_id={policy_id}",
        ):
            response = client.get(path)
            assert response.status_code == 200
            assert 'value="None"' not in response.text
            assert 'name="insured_state_code"' in response.text
            assert 'name="insured_address"' in response.text
            assert 'name="insured_zip"' in response.text
            assert 'name="insured_city"' in response.text
            assert 'name="naic_number"' in response.text
            assert 'name="carrier_name"' in response.text


# ---------------------------------------------------------------------------
# B04: Cancellation PDF prepared/downloaded vs "Letter sent" + policy links
# ---------------------------------------------------------------------------


def test_b04_pending_cancellations_distinguishes_prepared_pdf_from_sent(monkeypatch, tmp_path):
    db_path = tmp_path / "b04-pending-label.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _session(engine)

    with UnitOfWork(engine) as uow:
        today = business_time.today()
        policy = Policy(
            policy_number="CXL-LABEL-1",
            insured_name="Label Test LLC",
            carrier_name="Example Mutual",
            policy_type="commercial_auto",
            status="active",
            effective_date=today - timedelta(days=10),
            expiration_date=today + timedelta(days=355),
        )
        uow.session.add(policy)
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        policy_id = int(policy.id)
        uow.session.add(
            DocumentIssuance(
                tenant_id=1,
                issued_at=datetime.utcnow(),
                policy_id=policy_id,
                holder_name="Carrier",
                holder_name_key="carrier",
                document_kind="cancellation_request",
                delivery_channel="download",
            )
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        pending = client.get("/database/pending-cancellations")
        assert pending.status_code == 200
        assert "Letter sent" not in pending.text
        assert "Letter prepared" in pending.text

        detail = client.get(f"/database/policies/{policy_id}")
        assert detail.status_code == 200
        assert f"/coi/create?policy_id={policy_id}" in detail.text
        assert f"/no-loss/create?policy_id={policy_id}" in detail.text
        assert f"/cancellation/create?policy_id={policy_id}" in detail.text

        preview = client.post(
            "/cancellation/create/preview",
            data={
                "_csrf": session.csrf_token,
                "policy_id": str(policy_id),
                "insured_name": "Label Test LLC",
                "carrier_name": "Example Mutual",
                "policy_type": "Commercial",
                "cancellation_date": business_time.today().isoformat(),
            },
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )
        assert preview.status_code == 200
        assert "Pending cancellations" in preview.text
        assert "does not send" in preview.text.lower() or "does not cancel" in preview.text.lower()


# ---------------------------------------------------------------------------
# B06: Mobile topbar/header keeps bell backed by fixed opaque mobile bar
# ---------------------------------------------------------------------------


def test_b06_mobile_bar_stays_fixed_with_workspace_offset():
    components_css = (REPO_ROOT / "web" / "static" / "css" / "components.css").read_text(
        encoding="utf-8"
    )
    media_block = components_css.split("@media (max-width: 820px)")[2]
    assert ".mobile-bar" in media_block
    assert "position: fixed;" in media_block
    assert ".workspace" in media_block
    assert "padding-top: 52px;" in media_block
