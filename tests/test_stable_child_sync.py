"""Regression tests for stable-PK upsert sync of policy child collections."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import core.application.policy_collection_sync as sync_module
import core.coverage_persistence as cov_persist_module
from core.application.policy_collection_sync import (
    sync_policy_collections_from_dict,
    sync_policy_collections_from_orm,
)
from core.application.policy_persistence import PolicyPersistenceService
from core.coverage_persistence import append_coverage_from_dict
from core.database import (
    AdditionalInterest,
    Base,
    Coverage,
    DocumentIssuance,
    Driver,
    Policy,
    Vehicle,
)
from core.policy_limits import derive_coverage_flags
from tests.policy_app import PolicyService

ALL_COLLECTIONS = {
    "vehicles": True,
    "drivers": True,
    "coverages": True,
    "additional_interests": True,
}


@pytest.fixture
def fk_db_session():
    """In-memory SQLite session with PRAGMA foreign_keys=ON (PostgreSQL FK semantics)."""
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_sync_preserves_all_child_pks_across_in_place_edits(fk_db_session):
    policy = Policy(policy_number="STABLE-1", carrier_name="Acme", insured_name="Alpha LLC")
    v_vin = Vehicle(
        year=2021,
        make="Freightliner",
        model="Cascadia",
        vin="1FUJGLDR5CSBM1234",
        gvw=80000,
        vehicle_type="Tractor",
        chassis="Tractor",
    )
    v_novin = Vehicle(
        year=2020,
        make="Wabash",
        model="Dry Van",
        vin=None,
        gvw=None,
        vehicle_type="Trailer",
        chassis="Trailer",
    )
    d_lic = Driver(full_name="John Doe", license_number="DL-1001", is_excluded=False)
    d_nolic = Driver(full_name="Jane Smith", license_number=None, is_excluded=False)
    cov_liab = Coverage(
        coverage_code="AUTO_LIAB_CSL",
        family="auto_liability",
        type="Auto Liability",
        combined_single_limit=750_000,
    )
    cov_comp = Coverage(
        coverage_code="COMP",
        family="physical_damage",
        type="Comprehensive",
        per_occurrence=65_000,
        deductible=1_000,
        vehicle=v_vin,
    )
    cov_med = Coverage(
        coverage_code="MED_PAY",
        family="medical_payments",
        type="Medical Payments",
        limit_descriptor="5000",
    )
    ai_1 = AdditionalInterest(
        name="Broker One LLC",
        address="100 Main St, Chicago, IL",
        interest_type="Certificate Holder",
    )
    ai_2 = AdditionalInterest(
        name="Bank Capital",
        address="200 Finance Ave, Dallas, TX",
        interest_type="Loss Payee",
    )
    policy.vehicles.extend([v_vin, v_novin])
    policy.drivers.extend([d_lic, d_nolic])
    policy.coverages.extend([cov_liab, cov_comp, cov_med])
    policy.additional_interests.extend([ai_1, ai_2])
    fk_db_session.add(policy)
    fk_db_session.commit()

    orig_v_vin_id = v_vin.id
    orig_v_novin_id = v_novin.id
    orig_d_lic_id = d_lic.id
    orig_d_nolic_id = d_nolic.id
    orig_cov_liab_id = cov_liab.id
    orig_cov_comp_id = cov_comp.id
    orig_cov_med_id = cov_med.id
    orig_ai_1_id = ai_1.id
    orig_ai_2_id = ai_2.id

    # Edit attributes and intentionally reorder all 4 collections.
    payload = {
        "vehicles": [
            {
                "year": 2020,
                "make": "Wabash",
                "model": "Dry Van",
                "vin": None,
                "gvw": None,
                "vehicle_type": "Trailer",
                "chassis": "Trailer",
            },
            {
                "year": 2022,
                "make": "Freightliner",
                "model": "Cascadia 126",
                "vin": " 1fujgldr5csbm1234 ",
                "gvw": 80000,
                "vehicle_type": "Tractor",
                "chassis": "Tractor",
            },
        ],
        "drivers": [
            {"full_name": "Jane Smith", "license_number": "DL-2002", "is_excluded": True},
            {"full_name": "John A. Doe", "license_number": "dl-1001", "is_excluded": False},
        ],
        "coverages": [
            {
                "coverage_code": "MED_PAY",
                "family": "medical_payments",
                "type": "Medical Payments",
                "limit_descriptor": "Included",
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "type": "Comprehensive",
                "per_occurrence": 75_000,
                "deductible": 2_500,
                "vehicle_vin": "1fujgldr5csbm1234",
            },
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "type": "Auto Liability",
                "combined_single_limit": 1_000_000,
            },
        ],
        "additional_interests": [
            {
                "name": "Bank Capital",
                "address": "200 Finance Ave Suite 500, Dallas, TX",
                "interest_type": "Loss Payee",
            },
            {
                "name": "Broker One LLC",
                "address": "999 New Plaza, Chicago, IL",
                "interest_type": "Certificate Holder",
            },
        ],
    }

    sync_policy_collections_from_dict(policy, payload, ALL_COLLECTIONS, normalize_vehicles=False)
    fk_db_session.commit()
    fk_db_session.expire_all()

    reloaded = fk_db_session.get(Policy, policy.id)
    assert reloaded is not None

    vehicles_by_id = {v.id: v for v in reloaded.vehicles}
    assert set(vehicles_by_id) == {orig_v_vin_id, orig_v_novin_id}
    assert vehicles_by_id[orig_v_vin_id].year == 2022
    assert vehicles_by_id[orig_v_vin_id].model == "Cascadia 126"

    drivers_by_id = {d.id: d for d in reloaded.drivers}
    assert set(drivers_by_id) == {orig_d_lic_id, orig_d_nolic_id}
    assert drivers_by_id[orig_d_lic_id].full_name == "John A. Doe"
    assert drivers_by_id[orig_d_nolic_id].license_number == "DL-2002"
    assert drivers_by_id[orig_d_nolic_id].is_excluded is True

    coverages_by_id = {c.id: c for c in reloaded.coverages}
    assert set(coverages_by_id) == {orig_cov_liab_id, orig_cov_comp_id, orig_cov_med_id}
    assert coverages_by_id[orig_cov_liab_id].combined_single_limit == 1_000_000
    assert coverages_by_id[orig_cov_comp_id].per_occurrence == 75_000
    assert coverages_by_id[orig_cov_comp_id].deductible == 2_500
    assert coverages_by_id[orig_cov_comp_id].vehicle_id == orig_v_vin_id
    assert coverages_by_id[orig_cov_med_id].limit_descriptor == "Included"

    interests_by_id = {a.id: a for a in reloaded.additional_interests}
    assert set(interests_by_id) == {orig_ai_1_id, orig_ai_2_id}
    assert interests_by_id[orig_ai_1_id].address == "999 New Plaza, Chicago, IL"
    assert interests_by_id[orig_ai_2_id].address == "200 Finance Ave Suite 500, Dallas, TX"


def test_canonical_policy_updates_preserve_pks_and_document_issuance_fk(fk_db_session):
    persistence = PolicyPersistenceService(fk_db_session)
    policy_service = PolicyService(fk_db_session)
    ok, _msg = policy_service.save_policy_from_extraction(
        {
            "classification": {
                "policy_type": "commercial_auto",
                "document_type": "policy_declaration",
            },
            "policy": {
                "policy_number": "STABLE-CANON-1",
                "carrier_name": "Progressive",
                "insured_name": "Freight Runner LLC",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
                "premium": "$12,000.00",
            },
            "vehicles": [
                {
                    "year": 2021,
                    "make": "Volvo",
                    "model": "VNL",
                    "vin": "4V4NC9EH5MN123456",
                    "vehicle_type": "Tractor",
                }
            ],
            "drivers": [
                {"full_name": "Alex Driver", "license_number": "TX998877", "is_excluded": False}
            ],
            "coverages": [
                {
                    "coverage_code": "AUTO_LIAB_CSL",
                    "family": "auto_liability",
                    "combined_single_limit": 1_000_000,
                },
                {
                    "coverage_code": "COMP",
                    "family": "physical_damage",
                    "per_occurrence": 80_000,
                    "deductible": 1_000,
                    "vehicle_vin": "4V4NC9EH5MN123456",
                },
            ],
            "additional_interests": [
                {
                    "name": "Shipper Alpha Inc",
                    "address": "10 Harbor Way, Miami, FL",
                    "interest_type": "Certificate Holder",
                },
                {
                    "name": "Lender Beta Corp",
                    "address": "20 Bank Plaza, Miami, FL",
                    "interest_type": "Loss Payee",
                },
            ],
        }
    )
    assert ok is True

    policy = fk_db_session.query(Policy).filter_by(policy_number="STABLE-CANON-1").one()
    orig_vehicle_id = policy.vehicles[0].id
    orig_driver_id = policy.drivers[0].id
    orig_cov_ids = {c.coverage_code: c.id for c in policy.coverages}
    ai_by_name = {a.name: a for a in policy.additional_interests}
    orig_ai_alpha_id = ai_by_name["Shipper Alpha Inc"].id
    orig_ai_beta_id = ai_by_name["Lender Beta Corp"].id

    issuance = DocumentIssuance(
        tenant_id=1,
        policy_id=policy.id,
        additional_interest_id=orig_ai_alpha_id,
        holder_name="Shipper Alpha Inc",
        holder_name_key="shipper alpha inc",
        holder_address="10 Harbor Way, Miami, FL",
        interest_type="Certificate Holder",
        document_kind="certificate_of_insurance",
        delivery_channel="download",
    )
    fk_db_session.add(issuance)
    fk_db_session.commit()
    issuance_id = issuance.id

    # 1. Edit an unrelated scalar field on the policy: all child PKs & issuance FK stay intact.
    ok, _msg = persistence.update_policy(
        policy,
        {"premium": "$13,500.00"},
        expected_version=policy.version,
    )
    assert ok is True
    fk_db_session.expire_all()

    policy = fk_db_session.get(Policy, policy.id)
    assert policy.vehicles[0].id == orig_vehicle_id
    assert policy.drivers[0].id == orig_driver_id
    assert {c.coverage_code: c.id for c in policy.coverages} == orig_cov_ids
    comp_cov = next(c for c in policy.coverages if c.coverage_code == "COMP")
    assert comp_cov.vehicle_id == orig_vehicle_id
    assert {a.name: a.id for a in policy.additional_interests} == {
        "Shipper Alpha Inc": orig_ai_alpha_id,
        "Lender Beta Corp": orig_ai_beta_id,
    }
    assert (
        fk_db_session.get(DocumentIssuance, issuance_id).additional_interest_id == orig_ai_alpha_id
    )

    # 2. Edit the referenced additional interest's address: PK & issuance FK stay intact.
    ok, _msg = persistence.update_additional_interest_collection(
        policy,
        [
            {
                "name": "Shipper Alpha Inc",
                "address": "55 Port Blvd Suite 400, Miami, FL",
                "interest_type": "Certificate Holder",
            },
            {
                "name": "Lender Beta Corp",
                "address": "20 Bank Plaza, Miami, FL",
                "interest_type": "Loss Payee",
            },
        ],
        expected_version=policy.version,
    )
    assert ok is True
    fk_db_session.expire_all()

    policy = fk_db_session.get(Policy, policy.id)
    alpha_after = next(a for a in policy.additional_interests if a.name == "Shipper Alpha Inc")
    assert alpha_after.id == orig_ai_alpha_id
    assert alpha_after.address == "55 Port Blvd Suite 400, Miami, FL"
    assert (
        fk_db_session.get(DocumentIssuance, issuance_id).additional_interest_id == orig_ai_alpha_id
    )

    # 3. Remove sibling Lender Beta and add Broker Gamma: Shipper Alpha PK & issuance FK stay intact.
    ok, _msg = persistence.update_additional_interest_collection(
        policy,
        [
            {
                "name": "Shipper Alpha Inc",
                "address": "55 Port Blvd Suite 400, Miami, FL",
                "interest_type": "Certificate Holder",
            },
            {
                "name": "Broker Gamma LLC",
                "address": "30 Freight Rd, Tampa, FL",
                "interest_type": "Certificate Holder",
            },
        ],
        expected_version=policy.version,
    )
    assert ok is True
    fk_db_session.expire_all()

    policy = fk_db_session.get(Policy, policy.id)
    names_to_ids = {a.name: a.id for a in policy.additional_interests}
    assert set(names_to_ids) == {"Shipper Alpha Inc", "Broker Gamma LLC"}
    assert names_to_ids["Shipper Alpha Inc"] == orig_ai_alpha_id
    assert names_to_ids["Broker Gamma LLC"] != orig_ai_beta_id
    assert (
        fk_db_session.get(DocumentIssuance, issuance_id).additional_interest_id == orig_ai_alpha_id
    )

    # 4. Actually removing Shipper Alpha fires ON DELETE SET NULL (proving FK enforcement is active).
    ok, _msg = persistence.update_additional_interest_collection(
        policy,
        [
            {
                "name": "Broker Gamma LLC",
                "address": "30 Freight Rd, Tampa, FL",
                "interest_type": "Certificate Holder",
            }
        ],
        expected_version=policy.version,
    )
    assert ok is True
    fk_db_session.expire_all()

    assert fk_db_session.get(DocumentIssuance, issuance_id).additional_interest_id is None


def test_coverages_vehicle_id_stays_linked_across_vehicle_and_coverage_edits(fk_db_session):
    policy = Policy(policy_number="STABLE-VEH-COV", carrier_name="Carrier", insured_name="Insured")
    v1 = Vehicle(year=2020, make="Volvo", model="VNL", vin="1HGCM82633A004352")
    v2 = Vehicle(year=2021, make="Kenworth", model="T680", vin="2HGCM82633A004353")
    c_pol = Coverage(coverage_code="COMP", family="physical_damage", deductible=500, vehicle=None)
    c_v1 = Coverage(
        coverage_code="COMP",
        family="physical_damage",
        per_occurrence=50_000,
        deductible=1_000,
        vehicle=v1,
    )
    c_v2 = Coverage(
        coverage_code="COMP",
        family="physical_damage",
        per_occurrence=60_000,
        deductible=1_000,
        vehicle=v2,
    )
    policy.vehicles.extend([v1, v2])
    policy.coverages.extend([c_pol, c_v1, c_v2])
    fk_db_session.add(policy)
    fk_db_session.commit()

    v1_id, v2_id = v1.id, v2.id
    c_pol_id, c_v1_id, c_v2_id = c_pol.id, c_v1.id, c_v2.id

    # Edit both vehicles and both vehicle-scoped coverages (same coverage_code across vehicles).
    sync_policy_collections_from_dict(
        policy,
        {
            "vehicles": [
                {
                    "year": 2021,
                    "make": "Kenworth",
                    "model": "T680 NextGen",
                    "vin": "2HGCM82633A004353",
                },
                {"year": 2020, "make": "Volvo", "model": "VNL860", "vin": "1HGCM82633A004352"},
            ],
            "coverages": [
                {
                    "coverage_code": "COMP",
                    "family": "physical_damage",
                    "per_occurrence": 62_000,
                    "deductible": 2_000,
                    "vehicle_vin": "2HGCM82633A004353",
                },
                {
                    "coverage_code": "COMP",
                    "family": "physical_damage",
                    "per_occurrence": 55_000,
                    "deductible": 2_500,
                    "vehicle_vin": "1HGCM82633A004352",
                },
                {"coverage_code": "COMP", "family": "physical_damage", "deductible": 500},
            ],
        },
        {"vehicles": True, "coverages": True},
        normalize_vehicles=False,
    )
    fk_db_session.commit()
    fk_db_session.expire_all()

    reloaded = fk_db_session.get(Policy, policy.id)
    assert {v.vin: v.id for v in reloaded.vehicles} == {
        "1HGCM82633A004352": v1_id,
        "2HGCM82633A004353": v2_id,
    }
    cov_by_veh = {c.vehicle_id: c for c in reloaded.coverages}
    assert cov_by_veh[None].id == c_pol_id
    assert cov_by_veh[v1_id].id == c_v1_id
    assert cov_by_veh[v1_id].deductible == 2_500
    assert cov_by_veh[v2_id].id == c_v2_id
    assert cov_by_veh[v2_id].per_occurrence == 62_000

    # Remove v2 + c_v2, add new v3 + c_v3 in the same sync, while keeping policy-level COMP.
    sync_policy_collections_from_dict(
        policy,
        {
            "vehicles": [
                {"year": 2020, "make": "Volvo", "model": "VNL860", "vin": "1HGCM82633A004352"},
                {"year": 2024, "make": "Peterbilt", "model": "579", "vin": "3HGCM82633A004354"},
            ],
            "coverages": [
                {
                    "coverage_code": "COMP",
                    "family": "physical_damage",
                    "per_occurrence": 55_000,
                    "deductible": 2_500,
                    "vehicle_vin": "1HGCM82633A004352",
                },
                {
                    "coverage_code": "COMP",
                    "family": "physical_damage",
                    "per_occurrence": 90_000,
                    "deductible": 1_500,
                    "vehicle_vin": "3HGCM82633A004354",
                },
                {"coverage_code": "COMP", "family": "physical_damage", "deductible": 500},
            ],
        },
        {"vehicles": True, "coverages": True},
        normalize_vehicles=False,
    )
    fk_db_session.commit()
    fk_db_session.expire_all()

    reloaded = fk_db_session.get(Policy, policy.id)
    veh_by_vin = {v.vin: v for v in reloaded.vehicles}
    assert set(veh_by_vin) == {"1HGCM82633A004352", "3HGCM82633A004354"}
    assert veh_by_vin["1HGCM82633A004352"].id == v1_id
    v3_id = veh_by_vin["3HGCM82633A004354"].id
    assert v3_id not in {v1_id, v2_id}

    cov_by_veh = {c.vehicle_id: c for c in reloaded.coverages}
    assert set(cov_by_veh) == {None, v1_id, v3_id}
    assert cov_by_veh[None].id == c_pol_id
    assert cov_by_veh[v1_id].id == c_v1_id
    assert cov_by_veh[v3_id].id not in {c_pol_id, c_v1_id, c_v2_id}
    assert cov_by_veh[v3_id].per_occurrence == 90_000


def test_add_and_remove_children_preserves_sibling_pks(fk_db_session):
    policy = Policy(policy_number="STABLE-ADD-REM", carrier_name="Carrier", insured_name="Insured")
    v1 = Vehicle(year=2020, make="Ford", model="F-350", vin="1FTFW1E50MFC00000")
    d1 = Driver(full_name="Driver One", license_number="L-1", is_excluded=False)
    c1 = Coverage(coverage_code="AUTO_LIAB_CSL", combined_single_limit=1_000_000)
    a1 = AdditionalInterest(
        name="Holder One", address="1 First St", interest_type="Certificate Holder"
    )
    policy.vehicles.append(v1)
    policy.drivers.append(d1)
    policy.coverages.append(c1)
    policy.additional_interests.append(a1)
    fk_db_session.add(policy)
    fk_db_session.commit()

    orig_ids = (v1.id, d1.id, c1.id, a1.id)

    # Add one new sibling to each collection.
    sync_policy_collections_from_dict(
        policy,
        {
            "vehicles": [
                {"year": 2020, "make": "Ford", "model": "F-350", "vin": "1FTFW1E50MFC00000"},
                {"year": 2022, "make": "Ram", "model": "3500", "vin": "3C63RRGL5NG123456"},
            ],
            "drivers": [
                {"full_name": "Driver One", "license_number": "L-1", "is_excluded": False},
                {"full_name": "Driver Two", "license_number": "L-2", "is_excluded": True},
            ],
            "coverages": [
                {"coverage_code": "AUTO_LIAB_CSL", "combined_single_limit": 1_000_000},
                {
                    "coverage_code": "CARGO_LEGAL_LIAB",
                    "per_occurrence": 100_000,
                    "deductible": 1_000,
                },
            ],
            "additional_interests": [
                {
                    "name": "Holder One",
                    "address": "1 First St",
                    "interest_type": "Certificate Holder",
                },
                {
                    "name": "Holder Two",
                    "address": "2 Second St",
                    "interest_type": "Additional Insured",
                },
            ],
        },
        ALL_COLLECTIONS,
        normalize_vehicles=False,
    )
    fk_db_session.commit()

    assert len(policy.vehicles) == 2
    assert len(policy.drivers) == 2
    assert len(policy.coverages) == 2
    assert len(policy.additional_interests) == 2
    v2 = next(v for v in policy.vehicles if v.vin == "3C63RRGL5NG123456")
    d2 = next(d for d in policy.drivers if d.license_number == "L-2")
    c2 = next(c for c in policy.coverages if c.coverage_code == "CARGO_LEGAL_LIAB")
    a2 = next(a for a in policy.additional_interests if a.name == "Holder Two")
    assert orig_ids == (
        next(v.id for v in policy.vehicles if v.vin == "1FTFW1E50MFC00000"),
        next(d.id for d in policy.drivers if d.license_number == "L-1"),
        next(c.id for c in policy.coverages if c.coverage_code == "AUTO_LIAB_CSL"),
        next(a.id for a in policy.additional_interests if a.name == "Holder One"),
    )
    added_ids = (v2.id, d2.id, c2.id, a2.id)

    # Remove the original rows; only the newly added siblings survive with their PKs intact.
    sync_policy_collections_from_dict(
        policy,
        {
            "vehicles": [
                {"year": 2022, "make": "Ram", "model": "3500", "vin": "3C63RRGL5NG123456"},
            ],
            "drivers": [
                {"full_name": "Driver Two", "license_number": "L-2", "is_excluded": True},
            ],
            "coverages": [
                {
                    "coverage_code": "CARGO_LEGAL_LIAB",
                    "per_occurrence": 100_000,
                    "deductible": 1_000,
                },
            ],
            "additional_interests": [
                {
                    "name": "Holder Two",
                    "address": "2 Second St",
                    "interest_type": "Additional Insured",
                },
            ],
        },
        ALL_COLLECTIONS,
        normalize_vehicles=False,
    )
    fk_db_session.commit()

    assert [v.id for v in policy.vehicles] == [added_ids[0]]
    assert [d.id for d in policy.drivers] == [added_ids[1]]
    assert [c.id for c in policy.coverages] == [added_ids[2]]
    assert [a.id for a in policy.additional_interests] == [added_ids[3]]


def test_duplicate_vinless_vehicles_fifo_and_determinism(fk_db_session):
    policy = Policy(policy_number="STABLE-VINLESS", carrier_name="Carrier", insured_name="Insured")
    t1 = Vehicle(year=2022, make="Wabash", model="Dry Van", vin=None, vehicle_type="Trailer")
    t2 = Vehicle(year=2022, make="Wabash", model="Dry Van", vin=None, vehicle_type="Trailer")
    policy.vehicles.extend([t1, t2])
    fk_db_session.add(policy)
    fk_db_session.commit()

    id_1, id_2 = sorted([t1.id, t2.id])
    trailer_dict = {
        "year": 2022,
        "make": "Wabash",
        "model": "Dry Van",
        "vin": None,
        "vehicle_type": "Trailer",
    }

    # Identical 2 trailers -> both PKs preserved.
    sync_policy_collections_from_dict(
        policy,
        {"vehicles": [dict(trailer_dict), dict(trailer_dict)]},
        {"vehicles": True},
        normalize_vehicles=False,
    )
    fk_db_session.commit()
    assert sorted(v.id for v in policy.vehicles) == [id_1, id_2]

    # Add a 3rd identical trailer -> first 2 keep PKs, 3rd appended.
    sync_policy_collections_from_dict(
        policy,
        {"vehicles": [dict(trailer_dict), dict(trailer_dict), dict(trailer_dict)]},
        {"vehicles": True},
        normalize_vehicles=False,
    )
    fk_db_session.commit()
    ids_three = sorted(v.id for v in policy.vehicles)
    assert ids_three[:2] == [id_1, id_2]
    assert len(ids_three) == 3

    # Drop back to 1 trailer -> lowest PK (FIFO) survives.
    sync_policy_collections_from_dict(
        policy,
        {"vehicles": [dict(trailer_dict)]},
        {"vehicles": True},
        normalize_vehicles=False,
    )
    fk_db_session.commit()
    assert [v.id for v in policy.vehicles] == [id_1]


def test_duplicate_additional_interests_disambiguated_by_address_and_fifo(fk_db_session):
    policy = Policy(policy_number="STABLE-AI-DUP", carrier_name="Carrier", insured_name="Insured")
    ai_north = AdditionalInterest(
        name="Acme Logistics",
        address="100 North St",
        interest_type="Certificate Holder",
    )
    ai_south = AdditionalInterest(
        name="Acme Logistics",
        address="200 South Ave",
        interest_type="Certificate Holder",
    )
    policy.additional_interests.extend([ai_north, ai_south])
    fk_db_session.add(policy)
    fk_db_session.commit()

    north_id, south_id = ai_north.id, ai_south.id

    # Reversed order + edit north's address while south's address stays exact.
    sync_policy_collections_from_dict(
        policy,
        {
            "additional_interests": [
                {
                    "name": "Acme Logistics",
                    "address": "200 South Ave",
                    "interest_type": "Certificate Holder",
                },
                {
                    "name": "Acme Logistics",
                    "address": "100 North St Suite B",
                    "interest_type": "Certificate Holder",
                },
            ]
        },
        {"additional_interests": True},
    )
    fk_db_session.commit()

    by_id = {a.id: a for a in policy.additional_interests}
    assert set(by_id) == {north_id, south_id}
    assert by_id[south_id].address == "200 South Ave"
    assert by_id[north_id].address == "100 North St Suite B"


def test_drivers_license_priority_over_name_and_duplicate_names(fk_db_session):
    policy = Policy(policy_number="STABLE-DRV", carrier_name="Carrier", insured_name="Insured")
    d1 = Driver(full_name="Jose Garcia", license_number="CA-111", is_excluded=False)
    d2 = Driver(full_name="Jose Garcia", license_number="CA-222", is_excluded=False)
    d3 = Driver(full_name="Unlicensed Driver", license_number=None, is_excluded=False)
    d4 = Driver(full_name="Unlicensed Driver", license_number=None, is_excluded=False)
    policy.drivers.extend([d1, d2, d3, d4])
    fk_db_session.add(policy)
    fk_db_session.commit()

    d1_id, d2_id = d1.id, d2.id
    u1_id, u2_id = sorted([d3.id, d4.id])

    # Reorder the two Jose Garcias; each must match its own license_number PK.
    sync_policy_collections_from_dict(
        policy,
        {
            "drivers": [
                {"full_name": "Jose Garcia", "license_number": "ca-222", "is_excluded": True},
                {"full_name": "Jose Garcia", "license_number": "CA-111", "is_excluded": False},
                {"full_name": "Unlicensed Driver", "license_number": None, "is_excluded": False},
            ]
        },
        {"drivers": True},
    )
    fk_db_session.commit()

    by_id = {d.id: d for d in policy.drivers}
    assert set(by_id) == {d1_id, d2_id, u1_id}
    assert by_id[d1_id].license_number == "CA-111"
    assert by_id[d1_id].is_excluded is False
    assert by_id[d2_id].license_number == "ca-222"
    assert by_id[d2_id].is_excluded is True
    assert u2_id not in by_id


def test_coverages_descriptor_disambiguation_and_legacy_limit_sync(fk_db_session):
    policy = Policy(policy_number="STABLE-COV", carrier_name="Carrier", insured_name="Insured")
    m_inc = Coverage(coverage_code="MED_PAY", limit_descriptor="Included", per_person=5_000)
    m_exc = Coverage(coverage_code="MED_PAY", limit_descriptor="Excess", per_person=10_000)
    u_low = Coverage(coverage_code="UM_UIM", per_person=100_000, per_accident=300_000)
    u_high = Coverage(
        coverage_code="UM_UIM",
        per_person=250_000,
        per_accident=500_000,
        limit_per_person=250_000,
        limit_per_accident=500_000,
    )
    policy.coverages.extend([m_inc, m_exc, u_low, u_high])
    fk_db_session.add(policy)
    fk_db_session.commit()

    inc_id, exc_id, low_id, high_id = m_inc.id, m_exc.id, u_low.id, u_high.id

    # Reorder MED_PAY rows, edit Excess limit, delete u_low, and keep u_high with legacy limits.
    sync_policy_collections_from_dict(
        policy,
        {
            "coverages": [
                {"coverage_code": "MED_PAY", "limit_descriptor": "Excess", "per_person": 15_000},
                {"coverage_code": "MED_PAY", "limit_descriptor": "Included", "per_person": 5_000},
                {
                    "coverage_code": "UM_UIM",
                    "per_person": 250_000,
                    "per_accident": 500_000,
                    "limit_per_person": 250_000,
                    "limit_per_accident": 500_000,
                    "limit_property_damage": 100_000,
                },
            ]
        },
        {"coverages": True},
    )
    fk_db_session.commit()

    by_id = {c.id: c for c in policy.coverages}
    assert set(by_id) == {inc_id, exc_id, high_id}
    assert low_id not in by_id
    assert by_id[inc_id].limit_descriptor == "Included"
    assert by_id[exc_id].limit_descriptor == "Excess"
    assert by_id[exc_id].per_person == 15_000
    assert by_id[high_id].limit_per_person == 250_000
    assert by_id[high_id].limit_per_accident == 500_000
    assert by_id[high_id].limit_property_damage == 100_000


def test_idempotent_noop_sync_emits_zero_child_dml(fk_db_session):
    policy = Policy(policy_number="STABLE-NOOP", carrier_name="Carrier", insured_name="Insured")
    v1 = Vehicle(year=2021, make="Volvo", model="VNL", vin="4V4NC9EH5MN123456")
    d1 = Driver(full_name="Pat Driver", license_number="TX12345", is_excluded=False)
    c1 = Coverage(
        coverage_code="AUTO_LIAB_CSL",
        family="auto_liability",
        type="Auto Liability",
        combined_single_limit=1_000_000,
    )
    c2 = Coverage(
        coverage_code="COMP",
        family="physical_damage",
        type="Comprehensive",
        per_occurrence=75_000,
        deductible=1_000,
        vehicle=v1,
    )
    a1 = AdditionalInterest(
        name="Holder A", address="1 Main St", interest_type="Certificate Holder"
    )
    policy.vehicles.append(v1)
    policy.drivers.append(d1)
    policy.coverages.extend([c1, c2])
    policy.additional_interests.append(a1)
    derive_coverage_flags(policy)
    fk_db_session.add(policy)
    fk_db_session.commit()

    snapshot_ids = (
        [v.id for v in policy.vehicles],
        [d.id for d in policy.drivers],
        [c.id for c in policy.coverages],
        [a.id for a in policy.additional_interests],
    )

    # Ensure relationships are loaded before tracing SQL writes.
    _ = (policy.vehicles, policy.drivers, policy.coverages, policy.additional_interests)
    dml_statements: list[str] = []

    def _capture_dml(_conn, _cursor, statement, _parameters, _context, _executemany):
        upper = statement.lstrip().upper()
        if upper.startswith(("INSERT", "UPDATE", "DELETE")):
            dml_statements.append(statement)

    engine = fk_db_session.get_bind()
    event.listen(engine, "before_cursor_execute", _capture_dml)
    try:
        identical_payload = {
            "vehicles": [
                {
                    "year": 2021,
                    "make": "Volvo",
                    "model": "VNL",
                    "vin": "4V4NC9EH5MN123456",
                    "gvw": None,
                    "vehicle_type": None,
                    "chassis": None,
                    "body": None,
                }
            ],
            "drivers": [
                {"full_name": "Pat Driver", "license_number": "TX12345", "is_excluded": False}
            ],
            "coverages": [
                {
                    "coverage_code": "COMP",
                    "family": "physical_damage",
                    "type": "Comprehensive",
                    "per_occurrence": 75_000,
                    "deductible": 1_000,
                    "vehicle_vin": "4V4NC9EH5MN123456",
                },
                {
                    "coverage_code": "AUTO_LIAB_CSL",
                    "family": "auto_liability",
                    "type": "Auto Liability",
                    "combined_single_limit": 1_000_000,
                },
            ],
            "additional_interests": [
                {"name": "Holder A", "address": "1 Main St", "interest_type": "Certificate Holder"}
            ],
        }
        sync_policy_collections_from_dict(
            policy,
            identical_payload,
            ALL_COLLECTIONS,
            normalize_vehicles=False,
        )
        fk_db_session.flush()
    finally:
        event.remove(engine, "before_cursor_execute", _capture_dml)

    assert dml_statements == []
    assert (
        [v.id for v in policy.vehicles],
        [d.id for d in policy.drivers],
        [c.id for c in policy.coverages],
        [a.id for a in policy.additional_interests],
    ) == snapshot_ids


def test_vehicles_only_sync_preserves_vinless_coverage_and_detaches_removed(fk_db_session):
    policy = Policy(policy_number="STABLE-VEH-ONLY", carrier_name="Carrier", insured_name="Insured")
    v_keep = Vehicle(year=2022, make="Wabash", model="Dry Van", vin=None, vehicle_type="Trailer")
    v_drop = Vehicle(year=2020, make="Volvo", model="VNL", vin="4V4NC9EH5MN123456")
    c_keep = Coverage(coverage_code="COMP", deductible=1_000, vehicle=v_keep)
    c_drop = Coverage(coverage_code="COLL", deductible=1_000, vehicle=v_drop)
    policy.vehicles.extend([v_keep, v_drop])
    policy.coverages.extend([c_keep, c_drop])
    fk_db_session.add(policy)
    fk_db_session.commit()

    v_keep_id = v_keep.id
    c_keep_id, c_drop_id = c_keep.id, c_drop.id

    sync_policy_collections_from_dict(
        policy,
        {
            "vehicles": [
                {
                    "year": 2022,
                    "make": "Wabash",
                    "model": "Dry Van",
                    "vin": None,
                    "vehicle_type": "Trailer",
                }
            ]
        },
        {"vehicles": True},
        normalize_vehicles=False,
    )
    fk_db_session.commit()
    fk_db_session.expire_all()

    reloaded = fk_db_session.get(Policy, policy.id)
    assert [v.id for v in reloaded.vehicles] == [v_keep_id]
    cov_by_id = {c.id: c for c in reloaded.coverages}
    assert cov_by_id[c_keep_id].vehicle_id == v_keep_id
    assert cov_by_id[c_drop_id].vehicle_id is None


def test_sync_policy_collections_from_orm_preserves_pks(fk_db_session):
    target = Policy(policy_number="ORM-TARGET", carrier_name="Carrier", insured_name="Insured")
    v_t = Vehicle(year=2019, make="Kenworth", model="T680", vin="VIN12345678901234")
    d_t = Driver(full_name="Sam Driver", license_number="L-99", is_excluded=False)
    c_t = Coverage(coverage_code="CARGO_LEGAL_LIAB", per_occurrence=100_000, vehicle=v_t)
    a_t = AdditionalInterest(
        name="Broker X", address="Old Addr", interest_type="Certificate Holder"
    )
    target.vehicles.append(v_t)
    target.drivers.append(d_t)
    target.coverages.append(c_t)
    target.additional_interests.append(a_t)

    source = Policy(policy_number="ORM-SOURCE", carrier_name="Carrier", insured_name="Insured")
    v_s = Vehicle(year=2020, make="Kenworth", model="T680", vin="VIN12345678901234")
    d_s = Driver(full_name="Sam Updated", license_number="L-99", is_excluded=True)
    c_s = Coverage(coverage_code="CARGO_LEGAL_LIAB", per_occurrence=250_000, vehicle=v_s)
    a_s = AdditionalInterest(
        name="Broker X", address="New Addr", interest_type="Certificate Holder"
    )
    source.vehicles.append(v_s)
    source.drivers.append(d_s)
    source.coverages.append(c_s)
    source.additional_interests.append(a_s)

    fk_db_session.add_all([target, source])
    fk_db_session.commit()

    orig_ids = (v_t.id, d_t.id, c_t.id, a_t.id)

    sync_policy_collections_from_orm(target, source, ALL_COLLECTIONS)
    fk_db_session.commit()
    fk_db_session.expire_all()

    reloaded = fk_db_session.get(Policy, target.id)
    assert reloaded.vehicles[0].id == orig_ids[0]
    assert reloaded.vehicles[0].year == 2020
    assert reloaded.drivers[0].id == orig_ids[1]
    assert reloaded.drivers[0].full_name == "Sam Updated"
    assert reloaded.drivers[0].is_excluded is True
    assert reloaded.coverages[0].id == orig_ids[2]
    assert reloaded.coverages[0].per_occurrence == 250_000
    assert reloaded.coverages[0].vehicle_id == orig_ids[0]
    assert reloaded.additional_interests[0].id == orig_ids[3]
    assert reloaded.additional_interests[0].address == "New Addr"


def test_tenant_id_propagated_to_new_child_rows(monkeypatch):
    class _TenantRow:
        def __init__(self, **kwargs):
            self.id = None
            self.tenant_id = None
            for key, value in kwargs.items():
                setattr(self, key, value)

    monkeypatch.setattr(sync_module, "Vehicle", _TenantRow)
    monkeypatch.setattr(sync_module, "Driver", _TenantRow)
    monkeypatch.setattr(sync_module, "Coverage", _TenantRow)
    monkeypatch.setattr(sync_module, "AdditionalInterest", _TenantRow)
    monkeypatch.setattr(cov_persist_module, "Coverage", _TenantRow)

    policy = SimpleNamespace(
        tenant_id=42,
        vehicles=[],
        drivers=[],
        coverages=[],
        additional_interests=[],
        has_auto_liability=False,
        has_general_liability=False,
        has_full_collision=False,
    )

    sync_policy_collections_from_dict(
        policy,
        {
            "vehicles": [
                {"year": 2023, "make": "Volvo", "model": "VNL", "vin": "4V4NC9EH5MN123456"}
            ],
            "drivers": [{"full_name": "Tenant Driver", "license_number": "D-42"}],
            "coverages": [
                {
                    "coverage_code": "AUTO_LIAB_CSL",
                    "family": "auto_liability",
                    "combined_single_limit": 1_000_000,
                }
            ],
            "additional_interests": [
                {
                    "name": "Tenant Holder",
                    "address": "42 Tenant Way",
                    "interest_type": "Certificate Holder",
                }
            ],
        },
        ALL_COLLECTIONS,
        normalize_vehicles=False,
    )

    assert policy.vehicles[0].tenant_id == 42
    assert policy.drivers[0].tenant_id == 42
    assert policy.coverages[0].tenant_id == 42
    assert policy.additional_interests[0].tenant_id == 42

    appended = append_coverage_from_dict(
        policy,
        {"coverage_code": "CARGO_LEGAL_LIAB", "per_occurrence": 100_000},
        {},
    )
    assert appended.tenant_id == 42
