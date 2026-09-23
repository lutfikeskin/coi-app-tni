from __future__ import annotations

import pytest

import core.history_model  # noqa: F401 - register PolicyHistory mapping
from core.application.errors import StaleVersionError
from core.application.policy_persistence import PolicyPersistenceService
from core.application.portfolio import PortfolioService
from core.database import (
    AppEvent,
    AuditEvent,
    Policy,
    PolicyRevision,
    PolicyTransaction,
    Vehicle,
    init_db,
)
from core.history_model import PolicyHistory
from core.platform.unit_of_work import UnitOfWork
from tests.baseline_fixtures import seed_policy_master_term_and_baseline


def _create_policy(engine, *, policy_number: str = "VERSION-1") -> int:
    with UnitOfWork(engine) as uow:
        policy = Policy(
            policy_number=policy_number,
            insured_name="Original Fleet LLC",
            carrier_name="Carrier A",
            policy_type="commercial_auto",
        )
        policy.vehicles.append(
            Vehicle(
                year=2020,
                make="Ford",
                model="F150",
                vin="1FTFW1E50LFA00001",
                vehicle_type="Pickup",
            )
        )
        uow.session.add(policy)
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()
        return int(policy.id)


def test_policy_update_with_expected_version_increments_once(tmp_path):
    engine = init_db(str(tmp_path / "version-success.db"))
    policy_id = _create_policy(engine)

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy is not None
        assert policy.version == 1
        result = PolicyPersistenceService(uow.session).update_policy(
            policy,
            {"insured_name": "Updated Fleet LLC"},
            expected_version=1,
            commit=False,
        )
        assert result[0] is True
        assert policy.version == 2
        uow.commit()

    with UnitOfWork(engine) as verification:
        policy = verification.session.get(Policy, policy_id)
        assert policy is not None
        assert policy.insured_name == "Updated Fleet LLC"
        assert policy.version == 2
        assert verification.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            verification.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )
        assert (
            verification.session.query(PolicyTransaction)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 0
        )
        assert (
            verification.session.query(AuditEvent)
            .filter_by(action="policy.manual_updated", object_id=str(policy_id))
            .count()
            == 1
        )
        assert (
            verification.session.query(AppEvent)
            .filter_by(event_name="policy_manual_updated", object_id=str(policy_id))
            .count()
            == 1
        )


def test_stale_policy_update_rolls_back_losing_writer(tmp_path):
    engine = init_db(str(tmp_path / "version-stale.db"))
    policy_id = _create_policy(engine)

    winner = UnitOfWork(engine)
    loser = UnitOfWork(engine)
    with winner as winner_uow, loser as loser_uow:
        winner_policy = winner_uow.session.get(Policy, policy_id)
        loser_policy = loser_uow.session.get(Policy, policy_id)
        assert winner_policy is not None
        assert loser_policy is not None
        assert winner_policy.version == loser_policy.version == 1

        PolicyPersistenceService(winner_uow.session).update_policy(
            winner_policy,
            {"insured_name": "Winning Fleet LLC"},
            expected_version=1,
            commit=False,
        )
        winner_uow.commit()

        with pytest.raises(StaleVersionError):
            PolicyPersistenceService(loser_uow.session).update_policy(
                loser_policy,
                {"insured_name": "Losing Fleet LLC"},
                expected_version=1,
                commit=False,
            )

    with UnitOfWork(engine) as verification:
        policy = verification.session.get(Policy, policy_id)
        assert policy is not None
        assert policy.insured_name == "Winning Fleet LLC"
        assert policy.version == 2
        assert verification.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            verification.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )


def test_stale_policy_delete_translates_sqlalchemy_conflict(tmp_path):
    engine = init_db(str(tmp_path / "version-delete-stale.db"))
    policy_id = _create_policy(engine)

    winner = UnitOfWork(engine)
    loser = UnitOfWork(engine)
    with winner as winner_uow, loser as loser_uow:
        winner_policy = winner_uow.session.get(Policy, policy_id)
        loser_policy = loser_uow.session.get(Policy, policy_id)
        assert winner_policy is not None
        assert loser_policy is not None

        PolicyPersistenceService(winner_uow.session).update_policy(
            winner_policy,
            {"insured_name": "Winning Fleet LLC"},
            expected_version=1,
            commit=False,
        )
        winner_uow.commit()

        with pytest.raises(StaleVersionError, match="changed while deletion was in progress"):
            PolicyPersistenceService(loser_uow.session).delete_policy(
                loser_policy,
                expected_version=1,
                commit=False,
            )

    with UnitOfWork(engine) as verification:
        policy = verification.session.get(Policy, policy_id)
        assert policy is not None
        assert policy.insured_name == "Winning Fleet LLC"
        assert policy.version == 2


def test_bulk_policy_delete_rolls_back_when_any_policy_is_blocked(tmp_path):
    engine = init_db(str(tmp_path / "version-delete-bulk.db"))
    first_id = _create_policy(engine, policy_number="BULK-1")
    blocked_id = _create_policy(engine, policy_number="BULK-2")
    with UnitOfWork(engine) as uow:
        replacement = Policy(
            policy_number="BULK-3",
            insured_name="Replacement Fleet LLC",
            carrier_name="Carrier B",
            policy_type="commercial_auto",
            replaced_by_policy_id=blocked_id,
        )
        uow.session.add(replacement)
        uow.commit()

    with pytest.raises(StaleVersionError), UnitOfWork(engine) as uow:
        policies = [
            uow.session.get(Policy, first_id),
            uow.session.get(Policy, blocked_id),
        ]
        assert all(policy is not None for policy in policies)
        PortfolioService(uow.session).delete_policies(policies)

    with UnitOfWork(engine) as verification:
        assert verification.session.get(Policy, first_id) is not None
        assert verification.session.get(Policy, blocked_id) is not None


def test_policy_noop_preserves_version_and_history(tmp_path):
    engine = init_db(str(tmp_path / "version-noop.db"))
    policy_id = _create_policy(engine)

    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy is not None
        result = PolicyPersistenceService(uow.session).update_policy(
            policy,
            {"insured_name": "Original Fleet LLC"},
            expected_version=1,
            commit=False,
        )
        assert result == (True, "No changes detected.")
        assert policy.version == 1
        uow.commit()

    with UnitOfWork(engine) as verification:
        policy = verification.session.get(Policy, policy_id)
        assert policy is not None
        assert policy.version == 1
        assert verification.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            verification.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 1
        )
        assert (
            verification.session.query(PolicyTransaction)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 0
        )
        assert (
            verification.session.query(AuditEvent)
            .filter_by(action="policy.manual_update_noop", object_id=str(policy_id))
            .count()
            == 1
        )


def test_policy_update_rolls_back_all_staged_changes_on_late_failure(tmp_path, monkeypatch):
    engine = init_db(str(tmp_path / "version-rollback.db"))
    policy_id = _create_policy(engine)
    original_sync = PolicyPersistenceService._sync_identity_bridge

    def sync_then_fail(self, *args, **kwargs):
        original_sync(self, *args, **kwargs)
        raise RuntimeError("injected finalization failure")

    monkeypatch.setattr(
        PolicyPersistenceService,
        "_sync_identity_bridge",
        sync_then_fail,
    )

    with pytest.raises(RuntimeError, match="injected finalization failure"):
        with UnitOfWork(engine) as uow:
            policy = uow.session.get(Policy, policy_id)
            assert policy is not None
            PolicyPersistenceService(uow.session).update_policy(
                policy,
                {
                    "policy": {"insured_name": "Should Roll Back LLC"},
                    "vehicles": [
                        {
                            "year": 2024,
                            "make": "Volvo",
                            "model": "VNL",
                            "vin": "4V4NC9EH0RN000001",
                            "type": "Tractor",
                        }
                    ],
                },
                expected_version=1,
                commit=False,
            )
            uow.commit()

    with UnitOfWork(engine) as verification:
        policy = verification.session.get(Policy, policy_id)
        assert policy is not None
        assert policy.insured_name == "Original Fleet LLC"
        assert policy.version == 1
        assert [(vehicle.make, vehicle.model) for vehicle in policy.vehicles] == [("Ford", "F150")]
        assert verification.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            verification.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 1
        )
        assert (
            verification.session.query(PolicyTransaction)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 0
        )
        assert (
            verification.session.query(AuditEvent)
            .filter_by(action="policy.manual_updated", object_id=str(policy_id))
            .count()
            == 0
        )
        assert (
            verification.session.query(AppEvent)
            .filter_by(event_name="policy_manual_updated", object_id=str(policy_id))
            .count()
            == 0
        )
