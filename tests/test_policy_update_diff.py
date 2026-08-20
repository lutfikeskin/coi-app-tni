import core.history_model  # noqa: F401 - registers PolicyHistory for SQLAlchemy mappers
import utils.vehicle_utils as vehicle_utils

from core.application.policy_persistence import PolicyPersistenceService
from core.database import Coverage, Driver, Policy, Vehicle
from core.history_model import PolicyHistory
from core.history_service import HistoryService
from tests.policy_app import PolicyService


def test_update_preview_does_not_mutate_or_write_history(mock_db_session):
    policy = Policy(
        policy_number="DIFF-1",
        carrier_name="Carrier A",
        underwriter_name="Old Underwriter",
        insured_name="Alpha Trucking LLC",
        premium="$100",
        insured_city="Old City",
    )
    policy.vehicles.append(
        Vehicle(year=2020, make="Ford", model="F150", vin="VIN123", vehicle_type="Truck")
    )
    policy.drivers.append(Driver(full_name="Jane Driver", license_number="D1", is_excluded=False))
    policy.coverages.append(
        Coverage(coverage_code="AUTO_LIAB", family="auto_liability", combined_single_limit=1000000)
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    preview = PolicyService(mock_db_session).preview_update_from_extraction(
        policy,
        {
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": "DIFF-1",
                "carrier_name": "Carrier A",
                "underwriter_name": "New Underwriter",
                "insured_name": "Alpha Trucking LLC",
                "premium": "$200",
                "insured_city": "New City",
            },
            "vehicles": [
                {
                    "year": 2020,
                    "make": "Ford",
                    "model": "F250",
                    "vin": "VIN123",
                    "type": "Truck",
                }
            ],
            "drivers": [
                {
                    "full_name": "Jane Driver",
                    "license_number": "D1",
                    "is_excluded": True,
                }
            ],
            "coverages": [
                {
                    "coverage_code": "AUTO_LIAB",
                    "family": "auto_liability",
                    "limits": {"combined_single_limit": 2000000},
                }
            ],
            "additional_interests": [],
        },
    )

    changed_fields = {change["field"] for change in preview["changes"]}
    assert preview["is_changed"] is True
    assert {"underwriter_name", "premium", "insured_city"}.issubset(changed_fields)
    assert {"vehicles", "drivers", "coverages"}.issubset(changed_fields)
    assert preview["collection_changes"]["vehicles"] is True
    assert preview["collection_changes"]["drivers"] is True
    assert preview["collection_changes"]["coverages"] is True

    mock_db_session.refresh(policy)
    assert policy.underwriter_name == "Old Underwriter"
    assert policy.premium == "$100"
    assert policy.insured_city == "Old City"
    assert policy.vehicles[0].model == "F150"
    assert policy.drivers[0].is_excluded is False
    assert mock_db_session.query(PolicyHistory).count() == 0


def test_vehicle_preview_uses_same_canonical_normalization_as_persistence(
    mock_db_session, monkeypatch
):
    monkeypatch.setattr(vehicle_utils, "decode_vin_nhtsa", lambda vin: {"VIN": vin})
    payload = {
        "classification": {"policy_type": "commercial_auto", "document_type": "memorandum"},
        "policy": {
            "policy_number": "VEHICLE-NOOP-1",
            "carrier_name": "Carrier A",
            "insured_name": "Canonical Fleet LLC",
        },
        "vehicles": [
            {
                "year": 2003,
                "make": "Honda",
                "model": "Accord",
                "vin": "1HGCM82633A004352",
                "type": "Private Passenger Auto",
            }
        ],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
    }
    assert PolicyPersistenceService(mock_db_session).save_policy_from_extraction(payload)[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="VEHICLE-NOOP-1").one()
    assert str(policy.vehicles[0].vehicle_type) == "Truck"

    preview = PolicyService(mock_db_session).preview_update_from_extraction(policy, payload)

    assert preview["is_changed"] is False
    assert preview["collection_changes"]["vehicles"] is False

    changed_payload = {
        **payload,
        "vehicles": [{**payload["vehicles"][0], "model": "Civic"}],
    }
    changed_preview = PolicyService(mock_db_session).preview_update_from_extraction(
        policy, changed_payload
    )

    assert changed_preview["is_changed"] is True
    assert changed_preview["collection_changes"]["vehicles"] is True


def test_preview_update_from_extraction_resolves_naic_for_insurer_change(mock_db_session):
    policy = Policy(
        policy_number="NAIC-PREV-1",
        carrier_name="Old Carrier",
        underwriter_name=None,
        insured_name="Test",
        naic_number="12345",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    preview = PolicyService(mock_db_session).preview_update_from_extraction(
        policy,
        {
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": "NAIC-PREV-1",
                "carrier_name": "Progressive",
                "underwriter_name": "United Financial Casualty Co",
                "insured_name": "Test",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        },
    )

    naic_changes = [change for change in preview["changes"] if change["field"] == "naic_number"]
    assert preview["is_changed"] is True
    assert len(naic_changes) == 1
    assert naic_changes[0]["new_value"] == "11770"
    mock_db_session.refresh(policy)
    assert policy.naic_number == "12345"


def test_rebber_memo_gl_limits_visible_on_reextract(mock_db_session):
    """Pre-remediation DB without GL rows should surface GL limit diffs on re-extract."""
    policy = Policy(
        policy_number="9300217157",
        carrier_name="GEICO Marine Insurance Company",
        insured_name="REBBER UNITED GROUP LLC",
        policy_type="commercial_auto",
    )
    policy.coverages.append(
        Coverage(
            coverage_code="AUTO_LIAB_CSL",
            family="auto_liability",
            combined_single_limit=1000000,
        )
    )
    policy.coverages.append(
        Coverage(
            coverage_code="CARGO_LEGAL_LIAB",
            family="cargo",
            per_occurrence=100000,
            deductible=1000,
        )
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    preview = PolicyService(mock_db_session).preview_update_from_extraction(
        policy,
        {
            "classification": {
                "document_type": "memorandum",
                "policy_type": "commercial_auto",
            },
            "policy": {
                "policy_number": "9300217157",
                "carrier_name": "GEICO Marine Insurance Company",
                "insured_name": "REBBER UNITED GROUP LLC",
                "gl_occurrence_limit": "$1,000,000",
                "gl_general_aggregate": "$2,000,000",
                "gl_products_completed_operations_aggregate": "$2,000,000",
                "liability_limit": "$1,000,000",
                "cargo_limit": "$100,000",
                "cargo_deductible": "$1,000",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        },
    )

    changed_fields = {change["field"] for change in preview["changes"]}
    assert preview["is_changed"] is True
    assert {
        "gl_occurrence_limit",
        "gl_general_aggregate",
        "gl_products_completed_operations_aggregate",
    }.issubset(changed_fields)
    gl_changes = {
        change["field"]: change
        for change in preview["changes"]
        if change["field"] in {
            "gl_occurrence_limit",
            "gl_general_aggregate",
            "gl_products_completed_operations_aggregate",
        }
    }
    assert gl_changes["gl_occurrence_limit"]["old_value"] == "—"
    assert gl_changes["gl_occurrence_limit"]["new_value"] == "$1,000,000"
    assert gl_changes["gl_general_aggregate"]["new_value"] == "$2,000,000"
    assert gl_changes["gl_products_completed_operations_aggregate"]["new_value"] == "$2,000,000"
    assert preview["collection_changes"]["coverages"] is True


def test_reextract_same_drivers_omitted_is_excluded_no_false_positive(mock_db_session):
    """Re-extract with omitted is_excluded should not flag driver multiset changes."""
    policy = Policy(
        policy_number="DRV-REEX-1",
        carrier_name="Carrier A",
        insured_name="Test Fleet LLC",
    )
    policy.drivers.append(
        Driver(full_name="Abdulhaluk Alkis", license_number="L1", is_excluded=False)
    )
    policy.drivers.append(
        Driver(full_name="Jane Driver", license_number="L2", is_excluded=False)
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    preview = PolicyService(mock_db_session).preview_update_from_extraction(
        policy,
        {
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": "DRV-REEX-1",
                "carrier_name": "Carrier A",
                "insured_name": "Test Fleet LLC",
            },
            "vehicles": [],
            "drivers": [
                {"full_name": "Abdulhaluk Alkis", "license_number": "L1"},
                {"full_name": "Jane Driver", "license_number": "L2"},
            ],
            "coverages": [],
            "additional_interests": [],
        },
    )

    changed_fields = {change["field"] for change in preview["changes"]}
    assert "drivers" not in changed_fields
    assert preview["collection_changes"]["drivers"] is False
    assert preview["current_payload"]["drivers"] == [
        {
            "full_name": "Abdulhaluk Alkis",
            "license_number": "L1",
            "is_excluded": False,
        },
        {
            "full_name": "Jane Driver",
            "license_number": "L2",
            "is_excluded": False,
        },
    ]


def test_reextract_driver_excluded_change_still_detected(mock_db_session):
    policy = Policy(
        policy_number="DRV-EX-1",
        carrier_name="Carrier A",
        insured_name="Test Fleet LLC",
    )
    policy.drivers.append(
        Driver(full_name="Jane Driver", license_number="D1", is_excluded=False)
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    preview = PolicyService(mock_db_session).preview_update_from_extraction(
        policy,
        {
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": "DRV-EX-1",
                "carrier_name": "Carrier A",
                "insured_name": "Test Fleet LLC",
            },
            "vehicles": [],
            "drivers": [
                {
                    "full_name": "Jane Driver",
                    "license_number": "D1",
                    "is_excluded": True,
                }
            ],
            "coverages": [],
            "additional_interests": [],
        },
    )

    changed_fields = {change["field"] for change in preview["changes"]}
    assert "drivers" in changed_fields
    assert preview["collection_changes"]["drivers"] is True


def test_reextract_nullish_coverage_values_do_not_create_a_false_diff(mock_db_session):
    policy = Policy(
        policy_number="NULLISH-COV-1",
        carrier_name="Carrier A",
        insured_name="Test Fleet LLC",
        policy_type="commercial_auto",
        account_type="Commercial",
        document_type="declarations_page",
    )
    policy.coverages.append(
        Coverage(
            coverage_code="AUTO_LIAB_CSL",
            family="auto_liability",
            combined_single_limit=1_000_000,
        )
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    preview = PolicyService(mock_db_session).preview_update_from_extraction(
        policy,
        {
            "classification": {"document_type": "declarations_page", "policy_type": "commercial_auto"},
            "policy": {
                "policy_number": "NULLISH-COV-1",
                "carrier_name": "Carrier A",
                "insured_name": "Test Fleet LLC",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [
                {
                    "coverage_code": "AUTO_LIAB_CSL",
                    "family": "auto_liability",
                    "vehicle_vin": float("nan"),
                    "deductible": "<NA>",
                    "limits": {"combined_single_limit": 1_000_000, "aggregate": "nan"},
                }
            ],
            "additional_interests": [],
        },
    )

    assert preview["collection_changes"]["coverages"] is False
    assert "coverages" not in {change["field"] for change in preview["changes"]}
    assert preview["current_payload"]["coverages"][0]["coverage_code"] == "AUTO_LIAB_CSL"


def test_extraction_extras_alone_do_not_make_a_policy_update(mock_db_session):
    policy = Policy(policy_number="EXTRAS-1", extraction_extras="{\"old\": true}")
    mock_db_session.add(policy)
    mock_db_session.commit()

    changed, changes, collection_changes = HistoryService(mock_db_session).preview_changes(
        policy,
        {"policy": {}, "extraction_extras": "{\"new\": true}"},
    )
    assert changed is False
    assert changes == []
    assert collection_changes == {
        "vehicles": False,
        "drivers": False,
        "coverages": False,
        "additional_interests": False,
    }
