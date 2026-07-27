from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient

from core.application.web_sessions import WebSessionService
from core.application.authorization import Capability
from core.database import (
    ApiMutationReceipt,
    AppUser,
    Customer,
    Policy,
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
        react_enabled_workflows=("foundation", "database"),
    )


def _seed(engine):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="operator", status="approved")
        customer = Customer(full_name="Original Owner", primary_email="owner@example.com")
        uow.session.add_all([user, customer])
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        policy = Policy(
            customer_id=customer.id,
            policy_number="WRITE-001",
            insured_name="Original Freight",
            carrier_name="Original Carrier",
            policy_type="commercial_auto",
            effective_date=date.today(),
            expiration_date=date.today() + timedelta(days=365),
            status="Active",
            policy_status="active",
        )
        uow.session.add(policy)
        uow.session.flush()
        result = (web_session, int(policy.id), int(customer.id))
        uow.commit()
    return result


def _headers(session, key: str) -> dict[str, str]:
    return {"X-CSRF-Token": session.csrf_token, "Idempotency-Key": key}


def _scalar_payload(version: int, *, insured_name: str = "Updated Freight") -> dict:
    return {
        "expected_version": version,
        "insured_name": insured_name,
        "business_name": "Updated Logistics",
        "carrier_name": "Updated Carrier",
        "underwriter_name": "Jordan Lee",
        "naic_number": "12345",
        "effective_date": str(date.today()),
        "expiration_date": str(date.today() + timedelta(days=365)),
        "premium": "$1,200.00",
        "financial_responsibility_name": "Finance Co",
        "insured_address": "100 Main Street",
        "insured_city": "Austin",
        "insured_state_code": "TX",
        "insured_zip": "78701",
    }


def test_policy_scalar_update_requires_csrf_idempotency_and_current_version(monkeypatch, tmp_path):
    db_path = tmp_path / "scalar-write.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, policy_id, _ = _seed(engine)
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        missing_csrf = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1),
            headers={"Idempotency-Key": "scalar-missing-csrf"},
        )
        missing_key = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1),
            headers={"X-CSRF-Token": session.csrf_token},
        )
        invalid = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1, insured_name=""),
            headers=_headers(session, "scalar-invalid"),
        )
        saved = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1),
            headers=_headers(session, "scalar-save-001"),
        )
        replay = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1),
            headers=_headers(session, "scalar-save-001"),
        )
        key_conflict = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(2, insured_name="Different Freight"),
            headers=_headers(session, "scalar-save-001"),
        )
        stale = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1, insured_name="Stale Freight"),
            headers=_headers(session, "scalar-save-stale"),
        )

    assert missing_csrf.status_code == 403
    assert missing_key.status_code == 422
    assert invalid.status_code == 400
    assert invalid.json()["field_errors"][0]["field"] == "insured_name"
    assert saved.status_code == 200
    assert saved.json()["data"]["policy"]["version"] == 2
    assert saved.json()["data"]["policy"]["insured_name"] == "Updated Freight"
    assert saved.json()["data"]["replayed"] is False
    assert replay.status_code == 200
    assert replay.json()["data"]["replayed"] is True
    assert key_conflict.status_code == 409
    assert key_conflict.json()["error_code"] == "idempotency.conflict"
    assert stale.status_code == 409
    assert stale.json()["error_code"] == "resource.stale_version"
    with UnitOfWork(engine) as uow:
        assert uow.session.query(ApiMutationReceipt).count() == 1
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 1


def test_policy_collection_updates_and_history_are_canonical(monkeypatch, tmp_path):
    db_path = tmp_path / "collection-write.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, policy_id, _ = _seed(engine)
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor_options = client.get("/api/v1/database/editor-options")
        vehicles = client.put(
            f"/api/v1/database/policies/{policy_id}/vehicles",
            json={"expected_version": 1, "items": [{
                "year": "2025", "make": "Volvo", "model": "VNL",
                "vin": "4v4nc9eh0rn000001", "gvw": "80000", "type": "Tractor",
            }]},
            headers=_headers(session, "vehicles-save-001"),
        )
        drivers = client.put(
            f"/api/v1/database/policies/{policy_id}/drivers",
            json={"expected_version": 2, "items": [{
                "full_name": "Taylor Morgan", "license_number": "TX-100", "is_excluded": False,
            }]},
            headers=_headers(session, "drivers-save-001"),
        )
        coverages = client.put(
            f"/api/v1/database/policies/{policy_id}/coverages",
            json={"expected_version": 3, "items": [{
                "coverage_code": "AUTO_LIAB_CSL", "vehicle_vin": "",
                "combined_single_limit": "1000000", "deductible": "1000",
            }]},
            headers=_headers(session, "coverages-save-001"),
        )
        interests = client.put(
            f"/api/v1/database/policies/{policy_id}/interests",
            json={"expected_version": 4, "items": [{
                "name": "Certificate Holder", "address": "200 Main Street",
                "interest_type": "Certificate Holder",
            }]},
            headers=_headers(session, "interests-save-001"),
        )
        invalid_vehicle = client.put(
            f"/api/v1/database/policies/{policy_id}/vehicles",
            json={"expected_version": 5, "items": [{"year": "not-a-year", "vin": "VIN"}]},
            headers=_headers(session, "vehicles-invalid-001"),
        )
        history = client.get(f"/api/v1/database/policies/{policy_id}/history?page_size=2")

    assert editor_options.status_code == 200
    assert any(
        option["value"] == "AUTO_LIAB_CSL"
        for option in editor_options.json()["data"]["coverage_codes"]
    )
    assert vehicles.status_code == 200
    assert vehicles.json()["data"]["policy"]["vehicles"][0]["vin"] == "4V4NC9EH0RN000001"
    assert drivers.status_code == 200
    assert drivers.json()["data"]["policy"]["drivers"][0]["full_name"] == "Taylor Morgan"
    assert coverages.status_code == 200
    assert coverages.json()["data"]["policy"]["coverages"][0]["combined_single_limit"] == 1_000_000
    assert interests.status_code == 200
    assert interests.json()["data"]["policy"]["additional_interests"][0]["name"] == "Certificate Holder"
    assert invalid_vehicle.status_code == 400
    assert invalid_vehicle.json()["field_errors"][0]["field"] == "vehicles.0.year"
    assert history.status_code == 200
    assert history.json()["data"]["total_items"] == 4
    assert len(history.json()["data"]["items"]) == 2


def test_customer_mutations_preserve_conflicts_and_replay(monkeypatch, tmp_path):
    db_path = tmp_path / "customer-write.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, _, customer_id = _seed(engine)
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        name = client.post(
            f"/api/v1/database/customers/{customer_id}/personal-name",
            json={"expected_version": 1, "full_name": "Correct Owner"},
            headers=_headers(session, "customer-name-001"),
        )
        replay = client.post(
            f"/api/v1/database/customers/{customer_id}/personal-name",
            json={"expected_version": 1, "full_name": "Correct Owner"},
            headers=_headers(session, "customer-name-001"),
        )
        stale = client.post(
            f"/api/v1/database/customers/{customer_id}/entities",
            json={"expected_version": 1, "entity_name": "Stale Entity", "entity_type": "business"},
            headers=_headers(session, "customer-entity-stale"),
        )
        entity = client.post(
            f"/api/v1/database/customers/{customer_id}/entities",
            json={"expected_version": 2, "entity_name": "Alternate Logistics", "entity_type": "business"},
            headers=_headers(session, "customer-entity-001"),
        )

    assert name.status_code == 200
    assert name.json()["data"]["customer"]["full_name"] == "Correct Owner"
    assert name.json()["data"]["customer"]["version"] == 2
    assert replay.json()["data"]["replayed"] is True
    assert stale.status_code == 409
    assert entity.status_code == 200
    assert entity.json()["data"]["customer"]["version"] == 3
    assert entity.json()["data"]["customer"]["entities"][0]["name"] == "Alternate Logistics"


def test_policy_delete_impact_confirmation_and_idempotent_replay(monkeypatch, tmp_path):
    db_path = tmp_path / "delete-write.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, policy_id, _ = _seed(engine)
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        impact = client.get(f"/api/v1/database/policies/{policy_id}/deletion-impact")
        wrong = client.request(
            "DELETE", f"/api/v1/database/policies/{policy_id}",
            json={"expected_version": 1, "confirmation": "wrong"},
            headers=_headers(session, "policy-delete-wrong"),
        )
        deleted = client.request(
            "DELETE", f"/api/v1/database/policies/{policy_id}",
            json={"expected_version": 1, "confirmation": "WRITE-001"},
            headers=_headers(session, "policy-delete-001"),
        )
        replay = client.request(
            "DELETE", f"/api/v1/database/policies/{policy_id}",
            json={"expected_version": 1, "confirmation": "WRITE-001"},
            headers=_headers(session, "policy-delete-001"),
        )
        missing = client.get(f"/api/v1/database/policies/{policy_id}")

    assert impact.status_code == 200
    assert impact.json()["data"]["policy_number"] == "WRITE-001"
    assert wrong.status_code == 400
    assert deleted.status_code == 200
    assert deleted.json()["data"]["policy_id"] == policy_id
    assert replay.status_code == 200
    assert replay.json()["data"]["replayed"] is True
    assert missing.status_code == 404


def test_database_mutations_reject_unauthenticated_and_unprivileged_users(monkeypatch, tmp_path):
    db_path = tmp_path / "mutation-access.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    operator_session, policy_id, _ = _seed(engine)
    app = create_app(_settings(), rate_limiter=MemoryRateLimiter())
    with TestClient(app) as client:
        unauthenticated = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1),
            headers={"Idempotency-Key": "unauthenticated-write"},
        )
        monkeypatch.setattr(
            "core.application.context.capabilities_for_role",
            lambda _role: frozenset({Capability.POLICY_READ}),
        )
        client.cookies.set("coi_session", operator_session.raw_token)
        forbidden_options = client.get("/api/v1/database/editor-options")
        forbidden_write = client.put(
            f"/api/v1/database/policies/{policy_id}",
            json=_scalar_payload(1),
            headers=_headers(operator_session, "operator-read-only-write"),
        )
        forbidden_delete = client.get(
            f"/api/v1/database/policies/{policy_id}/deletion-impact"
        )

    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["error_code"] == "auth.unauthorized"
    assert forbidden_options.status_code == 403
    assert forbidden_write.status_code == 403
    assert forbidden_delete.status_code == 403
    for response in (forbidden_options, forbidden_write, forbidden_delete):
        assert response.json()["error_code"] == "auth.missing_capability"
        assert response.json()["correlation_id"]
