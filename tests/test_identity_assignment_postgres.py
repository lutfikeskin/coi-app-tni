"""PostgreSQL contention tests for explicit identity assignment."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from core.application.errors import StaleVersionError
from core.application.policy_persistence import PolicyPersistenceService
from core.database import (
    Account,
    AccountAssignmentDecision,
    AccountPartyRole,
    AuditEvent,
    Base,
    Customer,
    Party,
    Policy,
)
from core.db_config import engine_kwargs, is_postgres_url, resolve_database_url
from core.platform.unit_of_work import UnitOfWork


pytestmark = [pytest.mark.postgres, pytest.mark.concurrency]


@dataclass(frozen=True)
class AssignmentSeed:
    policy_id: int
    policy_version: int
    account_id: int
    customer_ids: tuple[int, ...]
    party_ids: tuple[int, ...]


@pytest.fixture
def postgres_engine():
    url = resolve_database_url()
    if not is_postgres_url(url):
        pytest.skip("DATABASE_URL not set to PostgreSQL")
    engine = create_engine(url, **engine_kwargs(url))
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _seed_assignment(postgres_engine, *, customer_count: int) -> AssignmentSeed:
    token = uuid4().hex
    with UnitOfWork(postgres_engine) as uow:
        organization = Party(
            tenant_id=1,
            party_type="organization",
            legal_name=f"Assignment Organization {token}",
            display_name=f"Assignment Organization {token}",
            status="active",
        )
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name=f"Assignment Account {token}",
            status="active",
        )
        account.roles.append(
            AccountPartyRole(
                tenant_id=1,
                party=organization,
                role_code="named_insured",
                is_primary=True,
            )
        )
        customers = []
        customer_parties = []
        for index in range(customer_count):
            party = Party(
                tenant_id=1,
                party_type="person",
                legal_name=f"Assignment Person {index} {token}",
                display_name=f"Assignment Person {index} {token}",
                status="active",
            )
            customer = Customer(
                full_name=f"Assignment Person {index} {token}",
                party=party,
            )
            customers.append(customer)
            customer_parties.append(party)
        policy = Policy(
            policy_number=f"PG-ASSIGN-{token}",
            insured_name=f"Assignment Organization {token}",
            business_name=f"Assignment Organization {token}",
            carrier_name="Concurrency Carrier",
            policy_type="commercial_auto",
            account_type="commercial",
            account=account,
            customer_id=None,
        )
        uow.session.add_all([policy, *customers])
        uow.session.flush()
        seed = AssignmentSeed(
            policy_id=int(policy.id),
            policy_version=int(policy.version),
            account_id=int(account.id),
            customer_ids=tuple(int(customer.id) for customer in customers),
            party_ids=(
                int(organization.id),
                *(int(party.id) for party in customer_parties),
            ),
        )
        uow.commit()
        return seed


def _cleanup_assignment(postgres_engine, seed: AssignmentSeed) -> None:
    with UnitOfWork(postgres_engine) as uow:
        uow.session.query(AccountAssignmentDecision).filter_by(
            policy_id=seed.policy_id
        ).delete(synchronize_session=False)
        uow.session.query(AuditEvent).filter(
            AuditEvent.object_type == "policy",
            AuditEvent.object_id == str(seed.policy_id),
        ).delete(synchronize_session=False)
        uow.session.query(Policy).filter_by(id=seed.policy_id).delete(
            synchronize_session=False
        )
        uow.session.query(AccountPartyRole).filter_by(
            account_id=seed.account_id
        ).delete(synchronize_session=False)
        uow.session.query(Customer).filter(Customer.id.in_(seed.customer_ids)).delete(
            synchronize_session=False
        )
        uow.session.query(Account).filter_by(id=seed.account_id).delete(
            synchronize_session=False
        )
        uow.session.query(Party).filter(Party.id.in_(seed.party_ids)).delete(
            synchronize_session=False
        )
        uow.commit()


def _assign(
    postgres_engine,
    *,
    barrier: Barrier,
    seed: AssignmentSeed,
    customer_id: int,
    idempotency_key: str,
) -> tuple[str, int | None]:
    barrier.wait(timeout=20)
    try:
        with UnitOfWork(postgres_engine) as uow:
            decision = PolicyPersistenceService(
                uow.session
            ).resolve_customer_assignment(
                policy_id=seed.policy_id,
                customer_id=customer_id,
                account_id=seed.account_id,
                expected_version=seed.policy_version,
                idempotency_key=idempotency_key,
                tenant_id=1,
            )
            decision_id = int(decision.id)
            uow.commit()
            return "ok", decision_id
    except StaleVersionError:
        return "stale", None


def test_postgres_identical_assignment_race_commits_once(postgres_engine):
    seed = _seed_assignment(postgres_engine, customer_count=1)
    key = f"pg-assignment-replay-{uuid4().hex}"
    barrier = Barrier(2)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    _assign,
                    postgres_engine,
                    barrier=barrier,
                    seed=seed,
                    customer_id=seed.customer_ids[0],
                    idempotency_key=key,
                )
                for _ in range(2)
            ]
            results = [future.result(timeout=30) for future in futures]

        assert [status for status, _ in results] == ["ok", "ok"]
        decision_ids = {decision_id for _, decision_id in results}
        assert len(decision_ids) == 1
        with UnitOfWork(postgres_engine) as uow:
            policy = uow.session.get(Policy, seed.policy_id)
            assert policy.customer_id == seed.customer_ids[0]
            assert policy.version == seed.policy_version + 1
            assert uow.session.query(AccountAssignmentDecision).filter_by(
                policy_id=seed.policy_id,
                idempotency_key=key,
            ).count() == 1
            assert uow.session.query(AccountPartyRole).filter_by(
                account_id=seed.account_id,
                party_id=seed.party_ids[1],
                role_code="servicing_contact",
                ended_at=None,
            ).count() == 1
    finally:
        _cleanup_assignment(postgres_engine, seed)


def test_postgres_conflicting_assignment_race_has_one_winner(postgres_engine):
    seed = _seed_assignment(postgres_engine, customer_count=2)
    barrier = Barrier(2)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    _assign,
                    postgres_engine,
                    barrier=barrier,
                    seed=seed,
                    customer_id=customer_id,
                    idempotency_key=f"pg-assignment-conflict-{uuid4().hex}",
                )
                for customer_id in seed.customer_ids
            ]
            results = [future.result(timeout=30) for future in futures]

        assert sorted(status for status, _ in results) == ["ok", "stale"]
        with UnitOfWork(postgres_engine) as uow:
            policy = uow.session.get(Policy, seed.policy_id)
            assert policy.customer_id in seed.customer_ids
            assert policy.version == seed.policy_version + 1
            assert uow.session.query(AccountAssignmentDecision).filter_by(
                policy_id=seed.policy_id
            ).count() == 1
            assert uow.session.query(AccountPartyRole).filter_by(
                account_id=seed.account_id,
                role_code="servicing_contact",
                ended_at=None,
            ).count() == 1
    finally:
        _cleanup_assignment(postgres_engine, seed)
