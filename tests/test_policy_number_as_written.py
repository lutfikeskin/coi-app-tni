"""Saving a policy keeps its number as written.

The canonical snapshot keeps the policy number in its matching form (letters
and digits only). Writes rebuilt from it (web edits, Bitrix premium imports,
COI-generated interests) used to store that form on the policy, turning
"CA-7713042-05" into "CA771304205" on the next save.
"""

from __future__ import annotations

from datetime import datetime

from fastapi.testclient import TestClient

import core.history_model  # noqa: F401 - register PolicyHistory mapping
from core.application.policy_persistence import PolicyPersistenceService
from core.database import Policy, PolicyRevision, Vehicle, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from tests.test_web_database import _seed, _settings
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter

NUMBER = "CA-7713042-05"


def _create_policy(engine) -> int:
    with UnitOfWork(engine) as uow:
        policy = Policy(
            policy_number=NUMBER,
            insured_name="Harbor Line Logistics LLC",
            carrier_name="Carrier A",
            policy_type="commercial_auto",
            premium="$46,900.00",
        )
        policy.vehicles.append(
            Vehicle(year=2020, make="Ford", model="F150", vin="1FTFW1E50LFA00001")
        )
        uow.session.add(policy)
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()
        return int(policy.id)


def _stored(engine, policy_id: int) -> Policy:
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        uow.session.expunge(policy)
        return policy


def test_editing_a_field_keeps_the_policy_number_as_written(tmp_path):
    engine = init_db(str(tmp_path / "number-edit.db"))
    policy_id = _create_policy(engine)

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        ok, message = PolicyPersistenceService(uow.session).update_policy(
            policy, {"carrier_name": "Carrier B"}, expected_version=1, commit=False
        )[:2]
        assert ok, message
        uow.commit()

    stored = _stored(engine, policy_id)
    assert stored.carrier_name == "Carrier B"
    assert stored.policy_number == NUMBER
    assert stored.version == 2


def test_editing_a_collection_keeps_the_policy_number_as_written(tmp_path):
    engine = init_db(str(tmp_path / "number-collection.db"))
    policy_id = _create_policy(engine)

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        vehicles = [
            {"year": 2020, "make": "Ford", "model": "F150", "vin": "1FTFW1E50LFA00001"},
            {"year": 2022, "make": "Volvo", "model": "VNL", "vin": "4V4NC9EH5NN000001"},
        ]
        ok, message = PolicyPersistenceService(uow.session).update_policy(
            policy, {"vehicles": vehicles}, expected_version=1, commit=False
        )[:2]
        assert ok, message
        uow.commit()

    stored = _stored(engine, policy_id)
    assert stored.policy_number == NUMBER
    assert stored.version == 2


def test_bitrix_premium_import_keeps_the_policy_number_as_written(tmp_path):
    engine = init_db(str(tmp_path / "number-bitrix.db"))
    policy_id = _create_policy(engine)

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        result = PolicyPersistenceService(uow.session).apply_bitrix_premium_update(
            policy,
            None,
            {
                "premium": "$48,210.00",
                "premium_amount": "48210.00",
                "premium_currency": "USD",
                "premium_source": "bitrix",
            },
            datetime(2026, 9, 30, 12, 0),
        )
        assert result.success, result.message
        uow.commit()

    stored = _stored(engine, policy_id)
    assert stored.premium == "$48,210.00"
    assert stored.policy_number == NUMBER


def test_a_coi_interest_keeps_the_policy_number_as_written(tmp_path):
    engine = init_db(str(tmp_path / "number-coi.db"))
    policy_id = _create_policy(engine)

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        ok, message, _interest_id = PolicyPersistenceService(
            uow.session
        ).record_coi_generated_interest(
            policy,
            {"name": "Port of Oakland", "address": "530 Water St, Oakland, CA 94607"},
            interest_type="Certificate Holder",
        )
        assert ok, message
        uow.commit()

    assert _stored(engine, policy_id).policy_number == NUMBER


def test_the_revision_still_keys_the_policy_by_its_matching_number(tmp_path):
    engine = init_db(str(tmp_path / "number-revision.db"))
    policy_id = _create_policy(engine)

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        PolicyPersistenceService(uow.session).update_policy(
            policy, {"carrier_name": "Carrier B"}, expected_version=1, commit=False
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        latest = (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=uow.session.get(Policy, policy_id).policy_term_id)
            .order_by(PolicyRevision.revision_number.desc())
            .first()
        )
        # Only the policy record keeps the formatting; revision content is unchanged.
        assert NUMBER not in str(latest.canonical_snapshot)
        assert "CA771304205" in str(latest.canonical_snapshot)


def test_only_the_same_number_is_kept_as_written():
    keep = PolicyPersistenceService._policy_number_as_written
    assert keep({"policy_number": "CA-7713042-05"}, "CA771304205") == "CA-7713042-05"
    assert keep({"policy_number": "ca 7713042 05"}, "CA771304205") == "ca 7713042 05"
    # A different number, or none, never comes from the sidecar.
    assert keep({"policy_number": "CA-7713042-06"}, "CA771304205") == "CA771304205"
    assert keep({"policy_number": ""}, "CA771304205") == "CA771304205"
    assert keep({"policy_number": None}, "CA771304205") == "CA771304205"
    assert keep({}, "CA771304205") == "CA771304205"


def test_saving_details_in_the_browser_keeps_the_policy_number(monkeypatch, tmp_path):
    db_path = tmp_path / "number-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.policy_number = NUMBER
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()
        form = {
            "_csrf": session.csrf_token,
            "version": str(policy.version),
            "insured_name": policy.insured_name or "",
            "business_name": policy.business_name or "",
            "carrier_name": "Changed Carrier Co",
            "underwriter_name": policy.underwriter_name or "",
            "naic_number": policy.naic_number or "",
            "effective_date": policy.effective_date.isoformat() if policy.effective_date else "",
            "expiration_date": policy.expiration_date.isoformat() if policy.expiration_date else "",
            "premium": policy.premium or "",
            "financial_responsibility_name": policy.financial_responsibility_name or "",
            "insured_address": policy.insured_address or "",
            "insured_city": policy.insured_city or "",
            "insured_state_code": policy.insured_state_code or "",
            "insured_zip": policy.insured_zip or "",
        }

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        saved = client.post(
            f"/database/policies/{policy_id}",
            data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert saved.status_code == 200
    stored = _stored(engine, policy_id)
    assert stored.carrier_name == "Changed Carrier Co"
    assert stored.policy_number == NUMBER
