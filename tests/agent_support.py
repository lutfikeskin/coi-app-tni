"""Shared synthetic fixtures for in-app agent tests. No provider calls."""

from __future__ import annotations

from datetime import timedelta

from core import business_time
from core.application.authorization import UserRole
from core.application.context import RequestContext
from core.audit import AuditActor
from core.database import (
    AdditionalInterest,
    AppUser,
    Coverage,
    Customer,
    Driver,
    Policy,
    Vehicle,
    get_session,
    init_sqlite_db,
)
from core.platform.unit_of_work import UnitOfWork


def make_engine(tmp_path):
    """A synthetic SQLite database in ``tmp_path``; DATABASE_URL is ignored."""
    return init_sqlite_db(str(tmp_path / "agent.db"))


def unit_of_work_factory(engine):
    return lambda: UnitOfWork(engine)


def add_user(engine, email="admin@example.com", role="admin", status="approved") -> int:
    session = get_session(engine)
    try:
        user = AppUser(email=email, role=role, status=status)
        session.add(user)
        session.commit()
        return int(user.id)
    finally:
        session.close()


def context_for(user_id: int, role: UserRole = UserRole.ADMIN, **overrides) -> RequestContext:
    actor = AuditActor(user_id=user_id, email=f"user{user_id}@example.com", role=role.value)
    return RequestContext.from_actor(actor, role=role, **overrides)


def seed_policies(engine) -> dict[str, int]:
    """Two customers and three policies with coverages, vehicles and drivers."""

    session = get_session(engine)
    today = business_time.today()
    try:
        delta = Customer(full_name="Delta Freight LLC")
        rebber = Customer(full_name="Rebber United Group LLC")
        session.add_all([delta, rebber])
        session.flush()
        auto = Policy(
            customer_id=rebber.id,
            policy_number="9300217157",
            insured_name="Rebber United Group LLC",
            carrier_name="Progressive",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=200),
            expiration_date=today + timedelta(days=20),
            premium="$18,430.00",
        )
        cargo = Policy(
            customer_id=rebber.id,
            policy_number="CG-7713",
            insured_name="Rebber United Group LLC",
            carrier_name="Northland",
            policy_type="cargo",
            effective_date=today - timedelta(days=100),
            expiration_date=today + timedelta(days=265),
        )
        other = Policy(
            customer_id=delta.id,
            policy_number="DF-0001",
            insured_name="Delta Freight LLC",
            carrier_name="Progressive",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=400),
            expiration_date=today - timedelta(days=35),
        )
        session.add_all([auto, cargo, other])
        session.flush()
        truck = Vehicle(
            policy_id=auto.id,
            year=2020,
            make="Freightliner",
            model="Cascadia",
            vin="1FUJHHDR0LLLH1234",
        )
        session.add(truck)
        session.flush()
        session.add_all(
            [
                # Family and code are what the COI limit resolver reads.
                Coverage(
                    policy_id=auto.id,
                    coverage_code="AUTO_LIAB_CSL",
                    family="auto_liability",
                    type="Auto Liability",
                    combined_single_limit=1_000_000,
                ),
                Coverage(
                    policy_id=auto.id,
                    vehicle_id=truck.id,
                    family="physical_damage",
                    type="Physical Damage",
                    deductible=2_500,
                ),
                Driver(policy_id=auto.id, full_name="Ayaz Driver", license_number="D1234567"),
                AdditionalInterest(
                    policy_id=auto.id, name="HH Express Inc", interest_type="Additional Insured"
                ),
            ]
        )
        session.commit()
        return {
            "auto": auto.id,
            "cargo": cargo.id,
            "other": other.id,
            "rebber": rebber.id,
            "delta": delta.id,
        }
    finally:
        session.close()
