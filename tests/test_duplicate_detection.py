import pytest

import core.history_model  # noqa: F401 - registers PolicyHistory for SQLAlchemy mappers
from core.application.errors import ConflictError
from core.database import Policy, PolicyRevision
from core.duplicate_detection import normalize_policy_number
from tests.policy_app import PolicyService


def test_normalized_policy_number_exact_match(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="AB-123",
            carrier_name="Progressive",
            insured_name="Alpha Trucking LLC",
        )
    )
    mock_db_session.commit()

    svc = PolicyService(mock_db_session)
    result = svc.detect_duplicate_for_extraction(
        {
            "policy": {
                "policy_number": " ab 123 ",
                "carrier_name": "Progressive",
                "insured_name": "Alpha Trucking LLC",
            }
        }
    )

    assert normalize_policy_number(" ab-123 ") == "AB123"
    assert result["status"] == "exact_policy_match"
    assert result["recommended_action"] == "update_existing"
    assert result["existing_policy"]["policy_number"] == "AB-123"


def test_dot_and_hyphen_policy_numbers_detected_as_duplicate(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="POL.123",
            carrier_name="Progressive",
            insured_name="Alpha Trucking LLC",
        )
    )
    mock_db_session.commit()

    result = PolicyService(mock_db_session).detect_duplicate_for_extraction(
        {
            "policy": {
                "policy_number": "POL-123",
                "carrier_name": "Progressive",
                "insured_name": "Alpha Trucking LLC",
            }
        }
    )

    assert result["status"] == "exact_policy_match"
    assert result["recommended_action"] == "update_existing"


def test_same_number_different_carrier_requires_review(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="COMM-9",
            carrier_name="Carrier A",
            insured_name="Same Insured",
        )
    )
    mock_db_session.commit()

    result = PolicyService(mock_db_session).detect_duplicate_for_extraction(
        {
            "policy": {
                "policy_number": "COMM-9",
                "carrier_name": "Carrier B",
                "insured_name": "Same Insured",
            }
        }
    )

    assert result["status"] == "exact_number_carrier_conflict"
    assert result["confidence"] == "medium"
    assert result["recommended_action"] == "review"


def test_same_insured_different_policy_number_is_possible_related(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="OLD-1",
            carrier_name="Carrier A",
            insured_name="Alpha Trucking LLC",
        )
    )
    mock_db_session.commit()

    result = PolicyService(mock_db_session).detect_duplicate_for_extraction(
        {
            "policy": {
                "policy_number": "NEW-1",
                "carrier_name": "Carrier A",
                "insured_name": "Alpha Trucking LLC",
            }
        }
    )

    assert result["status"] == "possible_related_policy"
    assert result["existing_policy"]["policy_number"] == "OLD-1"


def test_create_new_intent_blocks_same_policy_number(mock_db_session):
    existing = Policy(
        policy_number="BLOCK-1",
        carrier_name="Carrier A",
        insured_name="Alpha Trucking LLC",
        premium="$100",
    )
    mock_db_session.add(existing)
    mock_db_session.commit()

    svc = PolicyService(mock_db_session)
    success, msg = svc.save_policy_from_extraction(
        {
            "_duplicate_action": "create_new",
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": "BLOCK-1",
                "carrier_name": "Carrier A",
                "insured_name": "Alpha Trucking LLC",
                "premium": "$200",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        }
    )

    mock_db_session.refresh(existing)
    assert success is False
    assert "Cannot create a new policy" in msg
    assert existing.premium == "$100"


def test_default_save_rejects_legacy_existing_policy(mock_db_session):
    existing = Policy(
        policy_number="UPD-1",
        carrier_name="Carrier A",
        insured_name="Alpha Trucking LLC",
        premium="$100",
    )
    mock_db_session.add(existing)
    mock_db_session.commit()

    with pytest.raises(ConflictError, match="latest policy revision is required"):
        PolicyService(mock_db_session).save_policy_from_extraction(
            {
                "classification": {"policy_type": "commercial_auto"},
                "policy": {
                    "policy_number": "UPD-1",
                    "carrier_name": "Carrier A",
                    "insured_name": "Alpha Trucking LLC",
                    "premium": "$200",
                },
                "vehicles": [],
                "drivers": [],
                "coverages": [],
                "additional_interests": [],
            }
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="UPD-1").one()
    assert refreshed.premium == "$100"
    assert mock_db_session.query(PolicyRevision).count() == 0


def _detect(session, number, carrier, insured="Alpha Trucking LLC"):
    return PolicyService(session).detect_duplicate_for_extraction(
        {"policy": {"policy_number": number, "carrier_name": carrier, "insured_name": insured}}
    )


def _add_policy(session, number, carrier, insured="Alpha Trucking LLC"):
    session.add(Policy(policy_number=number, carrier_name=carrier, insured_name=insured))
    session.commit()


@pytest.mark.parametrize(
    ("stored", "incoming"),
    [("1234567890-00", "1234567890"), ("1234567890", "1234567890-00")],
)
def test_geico_number_with_and_without_zero_suffix_is_one_policy(mock_db_session, stored, incoming):
    _add_policy(mock_db_session, stored, "GEICO")

    result = _detect(mock_db_session, incoming, "GEICO")

    assert result["status"] == "exact_policy_match"
    assert result["recommended_action"] == "update_existing"
    assert result["existing_policy"]["policy_number"] == stored


def test_geico_zero_suffix_match_with_a_different_insured_goes_to_review(mock_db_session):
    _add_policy(mock_db_session, "1234567890-00", "GEICO", insured="Alpha Trucking LLC")

    result = _detect(
        mock_db_session, "1234567890", "GEICO", insured="Alpha Trucking L.L.C. DBA Alpha"
    )

    assert result["status"] == "exact_number_carrier_conflict"
    assert result["recommended_action"] == "review"


def test_geico_other_suffixes_stay_distinct(mock_db_session):
    _add_policy(mock_db_session, "1234567890-01", "GEICO", insured="Other Insured")

    result = _detect(mock_db_session, "1234567890", "GEICO")

    assert result["status"] == "no_match"


@pytest.mark.parametrize("carrier", ["Progressive", None])
def test_zero_suffix_is_kept_for_other_or_unknown_carriers(mock_db_session, carrier):
    _add_policy(mock_db_session, "1234567890-00", "Progressive", insured="Other Insured")

    result = _detect(mock_db_session, "1234567890", carrier)

    assert result["status"] == "no_match"


def test_geico_rule_needs_both_records_to_be_geico(mock_db_session):
    _add_policy(mock_db_session, "1234567890-00", "Progressive", insured="Other Insured")

    result = _detect(mock_db_session, "1234567890", "GEICO")

    assert result["status"] == "no_match"


def test_manual_save_skips_a_geico_zero_suffix_duplicate(mock_db_session):
    from core.application.policy_persistence import PolicyPersistenceService

    _add_policy(mock_db_session, "1234567890-00", "GEICO")

    saved, message = PolicyPersistenceService(mock_db_session).save_manual_policy_from_payload(
        {
            "policy_number": "1234567890",
            "carrier_name": "GEICO",
            "insured_name": "Alpha Trucking LLC",
        }
    )

    assert saved is False
    assert message == "Skipped duplicate policy number."
