from datetime import datetime, timedelta

import pytest

import core.history_model  # noqa: F401 — registers PolicyHistory for SQLAlchemy mappers
from core.application.dto.policies import PolicySearchQuery
from core.application.errors import ApplicationValidationError
from core.application.policy_query import PolicyQueryService
from core.constants import POLICY_SEARCH_PAGE_LIMIT
from core.database import AdditionalInterest, Customer, Policy, Vehicle
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from tests.policy_app import PolicyService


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
    mock_db_session.add(Policy(policy_number="A-1", insured_name="UniqueNameXYZ", carrier_name="X"))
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


def test_search_policies_matches_additional_interest_name_and_type_once(mock_db_session):
    match = Policy(
        policy_number="AI-MATCH-1",
        insured_name="Interest Search Insured",
        carrier_name="Carrier",
    )
    match.additional_interests.extend(
        [
            AdditionalInterest(
                name="Delta Express INC",
                address="100 Hidden Address",
                interest_type="Certificate Holder",
            ),
            AdditionalInterest(
                name="Delta Express Leasing",
                interest_type="Lienholder",
            ),
        ]
    )
    mock_db_session.add(match)
    mock_db_session.commit()
    service = PolicyService(mock_db_session)

    assert service.search_policies("delta express", limit=10) == [match]
    assert service.count_policies("delta express") == 1
    assert service.search_policies("certificate holder", limit=10) == [match]
    assert service.search_policies("LIEN", limit=10) == [match]
    assert service.search_policies("Hidden Address", limit=10) == []


def test_search_policies_escapes_additional_interest_wildcards(mock_db_session):
    literal = Policy(policy_number="AI-LITERAL", insured_name="Literal", carrier_name="C")
    literal.additional_interests.append(
        AdditionalInterest(name=r"Holder %_\\ Name", interest_type="Certificate Holder")
    )
    ordinary = Policy(policy_number="AI-ORDINARY", insured_name="Ordinary", carrier_name="C")
    ordinary.additional_interests.append(
        AdditionalInterest(name="Holder XX Name", interest_type="Certificate Holder")
    )
    mock_db_session.add_all([literal, ordinary])
    mock_db_session.commit()

    service = PolicyService(mock_db_session)
    assert service.search_policies(r"%_\\", limit=10) == [literal]
    assert service.count_policies(r"%_\\") == 1


def test_search_policies_filter_by_full_vin(mock_db_session):
    match = Policy(
        policy_number="VIN-MATCH-1",
        insured_name="Fleet Alpha",
        carrier_name="Carrier A",
    )
    other = Policy(
        policy_number="VIN-OTHER-1",
        insured_name="Fleet Beta",
        carrier_name="Carrier B",
    )
    mock_db_session.add_all([match, other])
    mock_db_session.flush()
    mock_db_session.add_all(
        [
            Vehicle(policy_id=match.id, vin="1XP5DB9X7LN123456", make="Volvo"),
            Vehicle(policy_id=other.id, vin="4V4NC9EH6RN635826", make="Freightliner"),
        ]
    )
    mock_db_session.commit()
    service = PolicyService(mock_db_session)

    rows = service.search_policies("1XP5DB9X7LN123456", limit=10)

    assert rows == [match]
    assert service.count_policies("1XP5DB9X7LN123456") == 1


def test_search_policies_filter_by_partial_and_case_insensitive_vin(mock_db_session):
    match = Policy(
        policy_number="VIN-PARTIAL-1",
        insured_name="Partial Fleet",
        carrier_name="Carrier A",
    )
    other = Policy(
        policy_number="VIN-PARTIAL-2",
        insured_name="Other Fleet",
        carrier_name="Carrier B",
    )
    mock_db_session.add_all([match, other])
    mock_db_session.flush()
    mock_db_session.add_all(
        [
            Vehicle(policy_id=match.id, vin="1XP5DB9X7LN123456", make="Volvo"),
            Vehicle(policy_id=match.id, vin="3AKJHHDR5JSJM1234", make="Kenworth"),
            Vehicle(policy_id=other.id, vin="4V4NC9EH6RN635826", make="Freightliner"),
        ]
    )
    mock_db_session.commit()
    service = PolicyService(mock_db_session)

    assert service.search_policies("ln123456", limit=10) == [match]
    assert service.search_policies("JSJM1234", limit=10) == [match]
    assert service.count_policies("ln123456") == 1


def test_list_policy_summaries_matches_vin_and_additional_interest(mock_db_session):
    match = Policy(
        policy_number="LIST-VIN-AI-1",
        insured_name="List Search Insured",
        carrier_name="Carrier",
    )
    other = Policy(
        policy_number="LIST-OTHER-1",
        insured_name="Other Insured",
        carrier_name="Carrier",
    )
    match.additional_interests.append(
        AdditionalInterest(name="Omega Holdings LLC", interest_type="Certificate Holder")
    )
    mock_db_session.add_all([match, other])
    mock_db_session.flush()
    mock_db_session.add(Vehicle(policy_id=match.id, vin="1XP5DB9X7LN999999", make="Volvo"))
    mock_db_session.commit()

    query_service = PolicyQueryService(mock_db_session)
    by_vin = query_service.list_policy_summaries(
        PolicySearchQuery(query="LN999999", page=1, page_size=20)
    )
    assert [item.id for item in by_vin.items] == [match.id]

    by_interest = query_service.list_policy_summaries(
        PolicySearchQuery(query="omega holdings", page=1, page_size=20)
    )
    assert [item.id for item in by_interest.items] == [match.id]
    assert by_interest.items[0].matched_interest_names == "Omega Holdings LLC"
    assert by_interest.items[0].matched_interest_types == "Certificate Holder"


def test_search_policies_offset_returns_correct_slice(mock_db_session):
    base_time = datetime(2026, 1, 1)
    for idx in range(5):
        mock_db_session.add(
            Policy(
                policy_number=f"PAGE-{idx}",
                insured_name=f"Insured {idx}",
                carrier_name="Carrier",
                updated_at=base_time + timedelta(seconds=idx),
            )
        )
    mock_db_session.commit()
    service = PolicyService(mock_db_session)

    page_0 = service.search_policies(None, limit=2, offset=0)
    page_1 = service.search_policies(None, limit=2, offset=2)

    assert [p.policy_number for p in page_0] == ["PAGE-4", "PAGE-3"]
    assert [p.policy_number for p in page_1] == ["PAGE-2", "PAGE-1"]
    assert {p.id for p in page_0}.isdisjoint({p.id for p in page_1})


def test_iter_policy_search_pages_covers_all_matches(mock_db_session):
    base_time = datetime(2026, 2, 1)
    for idx in range(7):
        mock_db_session.add(
            Policy(
                policy_number=f"ITER-{idx}",
                insured_name="Iter Insured",
                carrier_name="Carrier",
                updated_at=base_time + timedelta(seconds=idx),
            )
        )
    mock_db_session.commit()
    service = PolicyService(mock_db_session)
    page_size = 3

    collected = []
    for page in service.iter_policy_search_pages(None, page_size=page_size):
        collected.extend(page)

    assert len(collected) == service.count_policies(None) == 7
    assert len({p.id for p in collected}) == 7
    assert [p.policy_number for p in collected[:3]] == ["ITER-6", "ITER-5", "ITER-4"]


def test_iter_customer_pages_covers_all_customers(mock_db_session):
    for idx in range(5):
        customer = Customer(full_name=f"Customer {idx}")
        mock_db_session.add(customer)
    mock_db_session.commit()
    service = PolicyService(mock_db_session)
    page_size = 2

    collected = []
    for page in service.iter_customer_pages(None, orphan_filter="all", page_size=page_size):
        collected.extend(page)

    assert len(collected) == service.count_customers(None, orphan_filter="all") == 5
    assert len({customer.id for customer in collected}) == 5


def test_search_policies_eager_flag_returns_rows(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="EAGER-1",
            insured_name="Eager Insured",
            carrier_name="Carrier",
        )
    )
    mock_db_session.commit()
    service = PolicyService(mock_db_session)

    rows = service.search_policies(None, limit=POLICY_SEARCH_PAGE_LIMIT, eager=True)

    assert len(rows) == 1
    assert rows[0].policy_number == "EAGER-1"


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
    seed_policy_master_term_and_baseline(mock_db_session, policy)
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


def test_create_policy_from_dict_links_coverage_vehicle_vin(mock_db_session, monkeypatch):
    monkeypatch.setattr("utils.vehicle_utils.decode_vin_nhtsa", lambda vin: None)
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
                "vin": "1xp5db9x7ln123456",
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


def test_create_policy_from_dict_persists_normalized_explicit_naic(mock_db_session):
    svc = PolicyService(mock_db_session)

    pol = svc.create_policy_from_dict(
        {
            "policy_number": "NAIC-1",
            "insured_name": "Test",
            "carrier_name": "Unknown Carrier",
            "naic_number": " 01234 ",
            "vehicles": [],
            "coverages": [],
            "drivers": [],
            "additional_interests": [],
        }
    )

    assert pol.naic_number == "01234"


def test_create_policy_from_dict_resolves_naic_from_underwriter_before_carrier(
    mock_db_session,
):
    svc = PolicyService(mock_db_session)

    pol = svc.create_policy_from_dict(
        {
            "policy_number": "NAIC-2",
            "insured_name": "Test",
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": None,
            "vehicles": [],
            "coverages": [],
            "drivers": [],
            "additional_interests": [],
        }
    )

    assert pol.naic_number == "11770"


def test_create_policy_from_dict_drops_invalid_naic_without_mapping(mock_db_session):
    svc = PolicyService(mock_db_session)

    pol = svc.create_policy_from_dict(
        {
            "policy_number": "NAIC-3",
            "insured_name": "Test",
            "carrier_name": "Unknown Carrier",
            "naic_number": "ABCDE",
            "vehicles": [],
            "coverages": [],
            "drivers": [],
            "additional_interests": [],
        }
    )

    assert pol.naic_number is None


def test_update_policy_rejects_malformed_naic_and_preserves_explicit_clear(mock_db_session):
    policy = Policy(
        policy_number="NAIC-4",
        insured_name="Test",
        carrier_name="Progressive",
        naic_number="24260",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    mock_db_session.commit()

    service = PolicyService(mock_db_session)
    with pytest.raises(ApplicationValidationError) as exc:
        service.update_policy(policy, {"naic_number": "BAD"})
    assert exc.value.field_errors[0].code == "INVALID_NAIC"
    mock_db_session.refresh(policy)
    assert policy.naic_number == "24260"
    success, _ = service.update_policy(policy, {"naic_number": ""})
    assert success is True
    mock_db_session.refresh(policy)
    assert policy.naic_number is None


def test_update_policy_re_resolves_naic_when_insurer_changes_without_naic_payload(
    mock_db_session,
):
    policy = Policy(
        policy_number="NAIC-5",
        insured_name="Test",
        carrier_name="Old Carrier",
        naic_number="12345",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    mock_db_session.commit()

    success, _ = PolicyService(mock_db_session).update_policy(
        policy,
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
        },
    )

    assert success is True
    assert policy.naic_number == "11770"


def test_update_policy_preserves_naic_when_no_insurer_or_naic_fields_change(
    mock_db_session,
):
    policy = Policy(
        policy_number="NAIC-6",
        insured_name="Test",
        carrier_name="Carrier",
        naic_number="12345",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    mock_db_session.commit()

    success, _ = PolicyService(mock_db_session).update_policy(
        policy,
        {"insured_name": "Updated Test"},
    )

    assert success is True
    assert policy.naic_number == "12345"


def test_update_policy_keeps_explicit_valid_naic_over_registry(mock_db_session):
    policy = Policy(
        policy_number="NAIC-7",
        insured_name="Test",
        carrier_name="Old Carrier",
        naic_number="12345",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    mock_db_session.commit()

    success, _ = PolicyService(mock_db_session).update_policy(
        policy,
        {
            "carrier_name": "Progressive",
            "underwriter_name": "United Financial Casualty Co",
            "naic_number": "54321",
        },
    )

    assert success is True
    assert policy.naic_number == "54321"


def test_save_policy_from_extraction_update_rejects_invalid_naic(mock_db_session):
    existing = Policy(
        policy_number="NAIC-EXT-1",
        carrier_name="Unknown Carrier",
        insured_name="Test",
        naic_number=None,
    )
    mock_db_session.add(existing)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, existing)
    mock_db_session.commit()

    with pytest.raises(ApplicationValidationError) as exc_info:
        PolicyService(mock_db_session).save_policy_from_extraction(
            {
                "classification": {"policy_type": "commercial_auto"},
                "policy": {
                    "policy_number": "NAIC-EXT-1",
                    "carrier_name": "Progressive",
                    "underwriter_name": "United Financial Casualty Co",
                    "naic_number": "BAD",
                    "insured_name": "Test",
                },
                "vehicles": [],
                "drivers": [],
                "coverages": [],
                "additional_interests": [],
            }
        )

    assert any(
        err.field == "naic_number" and err.code == "INVALID_NAIC"
        for err in exc_info.value.field_errors
    )
    mock_db_session.refresh(existing)
    assert existing.naic_number is None


def test_save_policy_from_extraction_update_resolves_blank_naic(mock_db_session):
    existing = Policy(
        policy_number="NAIC-EXT-2",
        carrier_name="Unknown Carrier",
        insured_name="Test",
        naic_number=None,
    )
    mock_db_session.add(existing)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, existing)
    mock_db_session.commit()

    success, _ = PolicyService(mock_db_session).save_policy_from_extraction(
        {
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": "NAIC-EXT-2",
                "carrier_name": "Progressive",
                "underwriter_name": "United Financial Casualty Co",
                "naic_number": None,
                "insured_name": "Test",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        }
    )

    mock_db_session.refresh(existing)
    assert success is True
    assert existing.naic_number == "11770"


def test_search_ranks_best_match_by_default_and_recency_when_chosen(mock_db_session):
    exact = Policy(
        policy_number="CA-100",
        insured_name="Zeta Freight",
        carrier_name="Carrier",
        updated_at=datetime(2026, 1, 1),
    )
    mention = Policy(
        policy_number="XX-900",
        insured_name="CA-100 Holdings",
        carrier_name="Carrier",
        updated_at=datetime(2026, 2, 1),
    )
    mock_db_session.add_all([exact, mention])
    mock_db_session.commit()
    query_service = PolicyQueryService(mock_db_session)

    def order(**kwargs):
        result = query_service.list_policy_summaries(
            PolicySearchQuery(query="CA-100", page=1, page_size=20, **kwargs)
        )
        return [item.policy_number for item in result.items]

    assert PolicySearchQuery().sort == "relevance"
    assert order() == ["CA-100", "XX-900"]
    assert order(sort="updated_desc") == ["XX-900", "CA-100"]
    assert order(sort="updated_asc") == ["CA-100", "XX-900"]


def test_canceled_segment_counts_and_filters(mock_db_session):
    today = datetime.utcnow().date()
    for number, status in (("C-1", "canceled"), ("C-2", "Cancelled"), ("A-1", "active")):
        mock_db_session.add(
            Policy(
                policy_number=number,
                insured_name=f"Insured {number}",
                effective_date=today - timedelta(days=30),
                expiration_date=today + timedelta(days=300),
                policy_status=status,
            )
        )
    mock_db_session.commit()
    query_service = PolicyQueryService(mock_db_session)

    counts = query_service.count_policy_segments("")
    canceled = query_service.list_policy_summaries(
        PolicySearchQuery(status="canceled", page=1, page_size=20)
    )

    assert counts.canceled == 2
    assert counts.inactive == 2
    assert sorted(item.policy_number for item in canceled.items) == ["C-1", "C-2"]
