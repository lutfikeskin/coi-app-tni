from datetime import datetime, timedelta

import pytest

import core.history_model  # noqa: F401 — registers PolicyHistory for SQLAlchemy mappers

from core.database import Policy
from core.services import PolicyService


def test_search_policies_empty_term_returns_recent(mock_db_session):
    svc = PolicyService(mock_db_session)
    mock_db_session.add(
        Policy(
            policy_number="P-1",
            insured_name="Alpha Trucking",
            carrier_name="C1",
        )
    )
    mock_db_session.add(
        Policy(
            policy_number="P-2",
            insured_name="Beta Logistics",
            carrier_name="C2",
        )
    )
    mock_db_session.commit()

    rows = svc.search_policies(None, limit=10)
    assert len(rows) == 2
    assert rows[0].policy_number == "P-2"


def test_search_policies_orders_by_updated_at_then_id(mock_db_session):
    timestamp = datetime(2026, 1, 1)
    first = Policy(
        policy_number="ORDER-1",
        insured_name="First",
        carrier_name="C1",
        updated_at=timestamp,
    )
    second = Policy(
        policy_number="ORDER-2",
        insured_name="Second",
        carrier_name="C2",
        updated_at=timestamp,
    )
    mock_db_session.add_all([first, second])
    mock_db_session.commit()

    rows = PolicyService(mock_db_session).search_policies(None, limit=10)

    assert [row.policy_number for row in rows] == ["ORDER-2", "ORDER-1"]


def test_search_policies_filter_by_insured(mock_db_session):
    svc = PolicyService(mock_db_session)
    mock_db_session.add(
        Policy(policy_number="A-1", insured_name="UniqueNameXYZ", carrier_name="X")
    )
    mock_db_session.add(
        Policy(policy_number="B-1", insured_name="Other", carrier_name="Y"),
    )
    mock_db_session.commit()

    rows = svc.search_policies("UniqueName", limit=10)
    assert len(rows) == 1
    assert rows[0].policy_number == "A-1"


def test_search_policies_searches_beyond_default_page(mock_db_session):
    target = Policy(
        policy_number="ARCHIVE-TARGET-001",
        insured_name="Needle Transport",
        carrier_name="Archive Carrier",
        updated_at=datetime(2020, 1, 1),
    )
    mock_db_session.add(target)
    for idx in range(101):
        mock_db_session.add(
            Policy(
                policy_number=f"RECENT-{idx:03d}",
                insured_name=f"Recent Insured {idx}",
                carrier_name="Recent Carrier",
                updated_at=datetime(2026, 1, 1) + timedelta(seconds=idx),
            )
        )
    mock_db_session.commit()
    service = PolicyService(mock_db_session)

    assert target not in service.search_policies(None, limit=100)
    assert service.search_policies("archive-target", limit=100) == [target]
    assert service.search_policies("needle", limit=100) == [target]
    assert service.count_policies("needle") == 1


def test_search_policies_treats_wildcards_literally(mock_db_session):
    literal = Policy(
        policy_number="LITERAL-%_VALUE",
        insured_name="Wildcard Co",
        carrier_name="C1",
    )
    ordinary = Policy(
        policy_number="LITERAL-XXVALUE",
        insured_name="Ordinary Co",
        carrier_name="C2",
    )
    mock_db_session.add_all([literal, ordinary])
    mock_db_session.commit()
    service = PolicyService(mock_db_session)

    assert service.search_policies("%_", limit=10) == [literal]
    assert service.count_policies("%_") == 1


def test_manual_collection_update_advances_policy_recency(mock_db_session):
    old_time = datetime(2020, 1, 1)
    policy = Policy(
        policy_number="COLLECTION-1",
        insured_name="Fleet Owner",
        carrier_name="Carrier",
        updated_at=old_time,
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    success, _ = PolicyService(mock_db_session).update_policy(
        policy,
        {
            "drivers": [
                {
                    "full_name": "New Driver",
                    "license_number": "D-1",
                    "is_excluded": False,
                }
            ]
        },
    )

    assert success is True
    assert policy.updated_at > old_time


def test_endorsement_save_advances_parent_policy_recency(mock_db_session):
    old_time = datetime(2020, 1, 1)
    policy = Policy(
        policy_number="ENDORSE-1",
        insured_name="Endorsed Insured",
        carrier_name="Carrier",
        updated_at=old_time,
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    success, _ = PolicyService(mock_db_session).save_endorsement_from_extraction(
        {
            "endorsement": {
                "parent_policy_number": "ENDORSE-1",
                "endorsement_type": "vehicle_added",
                "effective_date": "2026-06-19",
            }
        }
    )

    assert success is True
    assert policy.updated_at > old_time


def test_create_policy_from_dict_links_coverage_vehicle_vin(mock_db_session):
    svc = PolicyService(mock_db_session)
    data = {
        "policy_number": "COV-1",
        "insured_name": "Test",
        "effective_date": "2024-01-01",
        "expiration_date": "2025-01-01",
        "vehicles": [
            {
                "year": 2020,
                "make": "Freightliner",
                "model": "Cascadia",
                "vin": "1XP5DB9X7LN123456",
                "type": "Tractor",
            }
        ],
        "coverages": [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 500,
                "vehicle_vin": "1xp5db9x7ln123456",
            }
        ],
        "drivers": [],
        "additional_interests": [],
    }
    pol = svc.create_policy_from_dict(data)
    assert len(pol.vehicles) == 1
    assert len(pol.coverages) == 1
    assert pol.coverages[0].vehicle is not None
    assert pol.coverages[0].vehicle.vin == "1XP5DB9X7LN123456"
