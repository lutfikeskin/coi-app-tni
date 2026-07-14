from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.database import (
    AdditionalInterest,
    AppEvent,
    AppUser,
    AuditEvent,
    Coverage,
    Driver,
    Policy,
    PolicyTransaction,
    Vehicle,
    init_db,
)
from core.history_model import PolicyHistory
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _seed(engine, *, count: int = 30):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        today = date.today()
        for index in range(count):
            policy = Policy(
                policy_number=f"TNI-{index + 1:04d}",
                insured_name=f"Fleet {index + 1} LLC",
                carrier_name="Northstar Mutual" if index % 2 == 0 else "Harbor Insurance",
                underwriter_name="Jordan Lee",
                policy_type="commercial_auto",
                effective_date=today - timedelta(days=30),
                expiration_date=today + timedelta(days=335) if index != 0 else today - timedelta(days=1),
                policy_status="active",
                status="Active",
                updated_at=datetime(2026, 1, 1) + timedelta(days=index),
            )
            if index == 1:
                policy.vehicles.append(Vehicle(year=2024, make="Volvo", model="VNL", vin="4V4NC9EH0RN000001", vehicle_type="Tractor"))
                policy.drivers.append(Driver(full_name="Taylor Morgan", is_excluded=False))
                policy.coverages.append(Coverage(type="Auto Liability", coverage_code="AUTO_LIAB", combined_single_limit=1_000_000, deductible=1_000))
            uow.session.add(policy)
        uow.commit()
        return web_session


def test_database_list_is_authenticated_and_server_paginated(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/database/policies")
        client.cookies.set("coi_session", session.raw_token)
        first = client.get("/database/policies")
        second = client.get("/database/policies?page=2")

    assert anonymous.status_code == 401
    assert first.status_code == 200
    assert "Showing <strong>1–25</strong> of <strong>30</strong> policies" in first.text
    assert "TNI-0030" in first.text
    assert "TNI-0001" not in first.text
    assert "Showing <strong>26–30</strong>" in second.text
    assert "TNI-0001" in second.text
    assert "Page 2 of 2" in second.text


def test_database_search_filter_and_sort_are_url_backed(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-search.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=8)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        carrier = client.get("/database/policies?query=Northstar&sort=policy_number_asc")
        expired = client.get("/database/policies?status=expired")
        empty = client.get("/database/policies?query=does-not-exist")

    assert carrier.status_code == 200
    assert carrier.text.count("Northstar Mutual") == 4
    assert 'value="Northstar"' in carrier.text
    assert 'option value="policy_number_asc" selected' in carrier.text
    assert expired.status_code == 200
    assert "TNI-0001" in expired.text
    assert "Expired" in expired.text
    assert "No policies match this search" in empty.text
    assert "Clear search and filters" in empty.text


def test_htmx_request_returns_only_matching_results_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-htmx.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=30)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        full = client.get("/database/policies?query=Fleet")
        fragment = client.get("/database/policies?query=Fleet", headers={"HX-Request": "true"})

    assert full.status_code == fragment.status_code == 200
    assert '<section id="policy-results"' in fragment.text
    assert "/static/vendor/htmx/htmx-2.0.9.min.js" in full.text
    assert 'name="htmx-config" content=\'{"includeIndicatorStyles": false}\'' in full.text
    assert 'rel="icon" href="http://testserver/static/favicon.svg"' in full.text
    assert "/static/js/app.js" in full.text
    assert 'hx-trigger="submit, input changed delay:350ms' in full.text
    assert "<html" not in fragment.text
    assert "Application navigation" not in fragment.text
    assert "TNI-0030" in full.text and "TNI-0030" in fragment.text
    assert 'hx-target="#policy-results"' in fragment.text


def test_policy_detail_is_detached_and_exposes_controlled_edit(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-detail.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{policy_id}")
        missing = client.get("/database/policies/999999")

    assert detail.status_code == 200
    assert "TNI-0002" in detail.text
    assert "Auto Liability" in detail.text
    assert "$1,000,000" in detail.text
    assert "2024 Volvo VNL" in detail.text
    assert "Taylor Morgan" in detail.text
    assert "Controlled-write migration slice" in detail.text
    assert f'/database/policies/{policy_id}/edit' in detail.text
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "policy.not_found"


def test_pinned_htmx_asset_is_served_locally(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-htmx-asset.db"))
    asset = Path("web/static/vendor/htmx/htmx-2.0.9.min.js")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/static/vendor/htmx/htmx-2.0.9.min.js")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert hashlib.sha256(asset.read_bytes()).hexdigest() == "57d9191515339922bd1356d7b2d80b1ee3b29f1b3a2c65a078bb8b2e8fd9ae5f"


def test_policy_edit_fragment_contains_canonical_values_version_and_csrf(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get(
            f"/database/policies/{policy_id}/edit",
            headers={"HX-Request": "true"},
        )

    assert response.status_code == 200
    assert '<section id="policy-details"' in response.text
    assert '<input type="hidden" name="version" value="1">' in response.text
    assert f'name="_csrf" value="{session.csrf_token}"' in response.text
    assert 'name="insured_name" value="Fleet 2 LLC"' in response.text
    assert "Coverages, vehicles, drivers, status, and policy number are unchanged." in response.text
    assert "<html" not in response.text


def test_policy_scalar_update_is_atomic_versioned_and_audited(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-update.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    payload = {
        "_csrf": session.csrf_token,
        "version": "1",
        "insured_name": "Updated Fleet LLC",
        "business_name": "Updated Fleet DBA",
        "carrier_name": "Northstar Mutual",
        "underwriter_name": "Jordan Lee",
        "naic_number": "12345",
        "effective_date": date.today().isoformat(),
        "expiration_date": (date.today() + timedelta(days=365)).isoformat(),
        "premium": "$2,500.00",
        "financial_responsibility_name": "Updated Fleet LLC",
        "insured_address": "100 Main Street",
        "insured_city": "Austin",
        "insured_state_code": "tx",
        "insured_zip": "78701",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            f"/database/policies/{policy_id}",
            data=payload,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert "Updated Fleet LLC" in response.text
    assert "Updated (" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.insured_name == "Updated Fleet LLC"
        assert policy.insured_state_code == "TX"
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 1
        assert (
            uow.session.query(PolicyTransaction)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 1
        )
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert "insured_name" in audit.metadata_json["changed_fields"]
        assert "Updated Fleet LLC" not in str(audit.metadata_json)
        assert uow.session.query(AppEvent).filter_by(event_name="policy_manual_updated").count() == 1


def test_policy_update_preserves_draft_on_validation_and_stale_conflict(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    base = {"_csrf": session.csrf_token, "version": "1", "insured_name": "First Writer LLC"}
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        missing_csrf = client.post(f"/database/policies/{policy_id}", data={"version": "1", "insured_name": "Blocked"})
        invalid = client.post(
            f"/database/policies/{policy_id}",
            data={**base, "insured_name": "", "effective_date": "2027-01-01", "expiration_date": "2026-01-01"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}",
            data=base,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}",
            data={**base, "insured_name": "Losing Draft LLC"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert missing_csrf.status_code == 403
    assert invalid.status_code == 422
    assert "Insured name is required." in invalid.text
    assert "Expiration must not be before the effective date." in invalid.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Draft LLC" in stale.text
    assert "This policy changed after you opened it." in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.insured_name == "First Writer LLC"
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 1


def test_vehicle_collection_editor_replaces_vehicles_without_clearing_other_collections(monkeypatch, tmp_path):
    db_path = tmp_path / "web-vehicle-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.coverages[0].vehicle = policy.vehicles[0]
        uow.commit()

    form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "vehicles_present": "1",
        "vehicles.0.year": "2025",
        "vehicles.0.make": "Volvo",
        "vehicles.0.model": "VNL 860",
        "vehicles.0.vin": "4v4nc9eh0rn000001",
        "vehicles.0.gvw": "80,000 lbs",
        "vehicles.0.type": "Tractor",
        "vehicles.0.chassis": "Sleeper",
        "vehicles.0.body": "Truck tractor",
        "vehicles.4.year": "2024",
        "vehicles.4.make": "Great Dane",
        "vehicles.4.model": "Everest",
        "vehicles.4.vin": "INVALID-VIN",
        "vehicles.4.gvw": "65000",
        "vehicles.4.type": "Trailer",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(
            f"/database/policies/{policy_id}/vehicles/edit",
            headers={"HX-Request": "true"},
        )
        response = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert editor.status_code == 200
    assert 'name="vehicles.0.gvw"' in editor.text
    assert response.status_code == 200
    assert "VOLVO" in response.text and "GREAT DANE" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert len(policy.vehicles) == 2
        assert len(policy.drivers) == 1
        assert len(policy.coverages) == 1
        assert policy.vehicles[0].gvw == 80000
        assert {vehicle.vin for vehicle in policy.vehicles} == {"4V4NC9EH0RN000001", "INVALID-VIN"}
        assert policy.coverages[0].vehicle is not None
        assert policy.coverages[0].vehicle.vin == "4V4NC9EH0RN000001"
        history = uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).one()
        assert history.changes[0]["field"] == "vehicles"
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert audit.metadata_json["changed_fields"] == ["vehicles"]


def test_vehicle_editor_preserves_invalid_and_stale_drafts(monkeypatch, tmp_path):
    db_path = tmp_path / "web-vehicle-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    invalid_form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "vehicles_present": "1",
        "vehicles.7.year": "not-a-year",
        "vehicles.7.make": "Draft Make",
        "vehicles.7.gvw": "too-heavy-999999",
    }
    winner = {
        "_csrf": session.csrf_token,
        "version": "1",
        "vehicles_present": "1",
        "vehicles.0.year": "2025",
        "vehicles.0.make": "Winner Truck",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data=invalid_form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data={**winner, "vehicles.0.make": "Losing Draft Truck"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid.status_code == 422
    assert "not-a-year" in invalid.text
    assert "Draft Make" in invalid.text
    assert "Enter a valid model year." in invalid.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Draft Truck" in stale.text
    assert "vehicle draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [vehicle.make for vehicle in policy.vehicles] == ["WINNER TRUCK"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 1


def test_driver_collection_editor_updates_drivers_without_clearing_other_collections(monkeypatch, tmp_path):
    db_path = tmp_path / "web-driver-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "drivers_present": "1",
        "drivers.0.full_name": "Taylor Morgan Updated",
        "drivers.0.license_number": "TX-100",
        "drivers.1.full_name": "Excluded Driver",
        "drivers.1.license_number": "TX-200",
        "drivers.1.is_excluded": "1",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(
            f"/database/policies/{policy_id}/drivers/edit",
            headers={"HX-Request": "true"},
        )
        response = client.post(
            f"/database/policies/{policy_id}/drivers",
            data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert editor.status_code == 200
    assert 'name="drivers.0.full_name"' in editor.text
    assert response.status_code == 200
    assert "Taylor Morgan Updated" in response.text
    assert "Excluded driver" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert len(policy.drivers) == 2
        assert len(policy.vehicles) == 1
        assert len(policy.coverages) == 1
        assert policy.drivers[1].is_excluded is True
        assert policy.drivers[1].license_number == "TX-200"
        history = uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).one()
        assert history.changes[0]["field"] == "drivers"


def test_driver_editor_preserves_validation_and_stale_drafts(monkeypatch, tmp_path):
    db_path = tmp_path / "web-driver-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    invalid_form = {
        "_csrf": session.csrf_token, "version": "1", "drivers_present": "1",
        "drivers.5.full_name": "", "drivers.5.license_number": "DRAFT-LICENSE",
    }
    winner = {
        "_csrf": session.csrf_token, "version": "1", "drivers_present": "1",
        "drivers.0.full_name": "Winner Driver", "drivers.0.license_number": "WIN-1",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid = client.post(
            f"/database/policies/{policy_id}/drivers", data=invalid_form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/drivers", data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/drivers",
            data={**winner, "drivers.0.full_name": "Losing Driver Draft"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid.status_code == 422
    assert "DRAFT-LICENSE" in invalid.text
    assert "Full name is required" in invalid.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Driver Draft" in stale.text
    assert "driver draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [driver.full_name for driver in policy.drivers] == ["Winner Driver"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 1


def test_coverage_collection_editor_persists_canonical_rows_and_vehicle_links(monkeypatch, tmp_path):
    db_path = tmp_path / "web-coverage-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.coverages[0].coverage_code = "AUTO_LIAB_CSL"
        policy.coverages[0].family = "auto_liability"
        policy.coverages[0].type = "Auto Liability - Combined Single Limit - Automobile Liability"
        uow.commit()

    vin = "4V4NC9EH0RN000001"
    form = {
        "_csrf": session.csrf_token, "version": "1", "coverages_present": "1",
        "coverages.0.coverage_code": "AUTO_LIAB_CSL",
        "coverages.0.vehicle_vin": "",
        "coverages.0.combined_single_limit": "$1m",
        "coverages.0.limit_descriptor": "Primary auto liability",
        "coverages.1.coverage_code": "COMP",
        "coverages.1.vehicle_vin": vin,
        "coverages.1.deductible": "1,000",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(
            f"/database/policies/{policy_id}/coverages/edit",
            headers={"HX-Request": "true"},
        )
        response = client.post(
            f"/database/policies/{policy_id}/coverages", data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert editor.status_code == 200
    assert 'name="coverages.0.coverage_code"' in editor.text
    assert vin in editor.text
    assert response.status_code == 200
    assert "AUTO_LIAB_CSL" in response.text and "COMP" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert len(policy.coverages) == 2
        assert len(policy.vehicles) == 1 and len(policy.drivers) == 1
        liability = next(row for row in policy.coverages if row.coverage_code == "AUTO_LIAB_CSL")
        comp = next(row for row in policy.coverages if row.coverage_code == "COMP")
        assert liability.combined_single_limit == 1_000_000
        assert liability.family == "auto_liability"
        assert liability.vehicle is None
        assert comp.deductible == 1000
        assert comp.vehicle is not None and comp.vehicle.vin == vin
        history = uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).one()
        assert history.changes[0]["field"] == "coverages"
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert "coverages" in audit.metadata_json["changed_fields"]


def test_coverage_editor_rejects_invalid_limits_and_preserves_stale_draft(monkeypatch, tmp_path):
    db_path = tmp_path / "web-coverage-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.coverages[0].coverage_code = "AUTO_LIAB_CSL"
        policy.coverages[0].family = "auto_liability"
        policy.coverages[0].type = "Auto Liability - Combined Single Limit - Automobile Liability"
        uow.commit()

    invalid = {
        "_csrf": session.csrf_token, "version": "1", "coverages_present": "1",
        "coverages.4.coverage_code": "AUTO_LIAB_CSL",
        "coverages.4.per_person": "500/1000",
        "coverages.4.limit_descriptor": "DRAFT-DESCRIPTOR",
    }
    winner = {
        "_csrf": session.csrf_token, "version": "1", "coverages_present": "1",
        "coverages.0.coverage_code": "GL_OCCURRENCE",
        "coverages.0.per_occurrence": "1000000",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid_response = client.post(
            f"/database/policies/{policy_id}/coverages", data=invalid,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/coverages", data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/coverages",
            data={**winner, "coverages.0.limit_descriptor": "LOSING-COVERAGE-DRAFT"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid_response.status_code == 422
    assert "DRAFT-DESCRIPTOR" in invalid_response.text
    assert "one non-negative monetary amount" in invalid_response.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "LOSING-COVERAGE-DRAFT" in stale.text
    assert "coverage draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [coverage.coverage_code for coverage in policy.coverages] == ["GL_OCCURRENCE"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 1


def test_interest_collection_editor_updates_interests_without_clearing_other_data(monkeypatch, tmp_path):
    db_path = tmp_path / "web-interest-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.additional_interests.append(
            AdditionalInterest(name="Old Bank", address="1 Old St", interest_type="Loss Payee")
        )
        uow.commit()

    form = {
        "_csrf": session.csrf_token, "version": "1", "interests_present": "1",
        "interests.0.name": "New Bank LLC", "interests.0.address": "100 Main St",
        "interests.0.interest_type": "Loss Payee",
        "interests.1.name": "Certificate Holder LLC", "interests.1.address": "200 Oak Ave",
        "interests.1.interest_type": "Certificate Holder",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(
            f"/database/policies/{policy_id}/interests/edit", headers={"HX-Request": "true"}
        )
        response = client.post(
            f"/database/policies/{policy_id}/interests", data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert editor.status_code == 200
    assert 'name="interests.0.name"' in editor.text
    assert response.status_code == 200
    assert "New Bank LLC" in response.text and "Certificate Holder LLC" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert len(policy.additional_interests) == 2
        assert len(policy.vehicles) == len(policy.drivers) == len(policy.coverages) == 1
        assert {row.interest_type for row in policy.additional_interests} == {"Loss Payee", "Certificate Holder"}
        history = uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).one()
        assert history.changes[0]["field"] == "additional_interests"
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert "additional_interests" in audit.metadata_json["changed_fields"]


def test_interest_editor_preserves_invalid_and_stale_drafts(monkeypatch, tmp_path):
    db_path = tmp_path / "web-interest-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    invalid = {
        "_csrf": session.csrf_token, "version": "1", "interests_present": "1",
        "interests.3.name": "", "interests.3.address": "DRAFT ADDRESS",
        "interests.3.interest_type": "Loss Payee",
    }
    winner = {
        "_csrf": session.csrf_token, "version": "1", "interests_present": "1",
        "interests.0.name": "Winner Interest", "interests.0.address": "Winner Address",
        "interests.0.interest_type": "Additional Insured",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid_response = client.post(
            f"/database/policies/{policy_id}/interests", data=invalid,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/interests", data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/interests",
            data={**winner, "interests.0.name": "Losing Interest Draft"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid_response.status_code == 422
    assert "DRAFT ADDRESS" in invalid_response.text
    assert "Name is required" in invalid_response.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Interest Draft" in stale.text
    assert "additional-interest draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [row.name for row in policy.additional_interests] == ["Winner Interest"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 1


def test_policy_history_is_paginated_safe_and_htmx_addressable(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-history.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)
        now = datetime.utcnow()
        for index in range(12):
            uow.session.add(
                PolicyHistory(
                    policy_id=policy_id,
                    timestamp=now - timedelta(minutes=index),
                    source="Manual_Edit",
                    event_type="MANUAL_EDIT",
                    policy_version=index + 1,
                    changes=[
                        {
                            "field": "insured_name",
                            "old_value": "<script>alert(1)</script>" if index == 0 else f"old-{index}",
                            "new_value": {"value": "x" * 1100} if index == 0 else f"new-{index}",
                        }
                    ],
                )
            )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{policy_id}")
        fragment = client.get(
            f"/database/policies/{policy_id}/history?page=2",
            headers={"HX-Request": "true"},
        )
        missing = client.get("/database/policies/999999/history")

    assert detail.status_code == fragment.status_code == 200
    assert "Policy history" in detail.text
    assert "History version 1" in detail.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in detail.text
    assert "<script>alert(1)</script>" not in detail.text
    assert "…" in detail.text
    assert '<section id="policy-history"' in fragment.text
    assert "Page 2 of 2" in fragment.text
    assert "History version 11" in fragment.text
    assert "<html" not in fragment.text
    assert 'hx-target="#policy-history"' in fragment.text
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "policy.not_found"


def test_database_alias_redirects_to_canonical_policy_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-database-alias.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/database", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/database/policies"
