from core.application.policy_collection_sync import (
    sync_policy_collections_from_dict,
    sync_policy_collections_from_orm,
)
from core.database import Coverage, Policy, Vehicle


def test_sync_policy_collections_from_dict_normalizes_vehicle_vin(mock_db_session):
    policy = Policy(policy_number="SYNC-1", carrier_name="Carrier", insured_name="Sync Insured")
    mock_db_session.add(policy)
    mock_db_session.commit()

    payload = {
        "vehicles": [{"year": 2020, "make": "Ford", "model": "F-150", "vin": " 1ftfw1e50mfc00000 "}],
        "coverages": [
            {
                "coverage_code": "auto_liability",
                "per_occurrence": 1_000_000,
                "vehicle_vin": "1FTFW1E50MFC00000",
            }
        ],
    }
    sync_policy_collections_from_dict(
        policy,
        payload,
        {"vehicles": True, "coverages": True},
    )

    assert len(policy.vehicles) == 1
    assert policy.vehicles[0].vin == "1FTFW1E50MFC00000"
    assert len(policy.coverages) == 1
    assert policy.coverages[0].coverage_code == "auto_liability"


def test_sync_policy_collections_from_orm_clones_coverages(mock_db_session):
    target = Policy(policy_number="SYNC-2A", carrier_name="Carrier", insured_name="Sync Insured")
    source = Policy(policy_number="SYNC-2B", carrier_name="Carrier", insured_name="Sync Insured")
    vehicle = Vehicle(year=2019, make="Kenworth", model="T680", vin="VIN12345678901234")
    source.vehicles.append(vehicle)
    source.coverages.append(
        Coverage(coverage_code="cargo", per_occurrence=250_000, vehicle=vehicle),
    )
    mock_db_session.add_all([target, source])
    mock_db_session.commit()

    sync_policy_collections_from_orm(
        target,
        source,
        {"vehicles": True, "coverages": True},
    )

    assert len(target.vehicles) == 1
    assert len(target.coverages) == 1
    assert target.coverages[0].vehicle is target.vehicles[0]
