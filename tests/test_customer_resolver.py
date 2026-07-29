from core.customer_resolver import CustomerResolver
from core.database import Customer


def test_exact_person_name_is_suggested_not_auto_confirmed(mock_db_session):
    customer = Customer(full_name="Ari Galli")
    mock_db_session.add(customer)
    mock_db_session.commit()

    resolution = CustomerResolver(mock_db_session).resolve(
        {"policy": {"insured_name": "Ari Galli"}, "classification": {"policy_type": "personal_auto"}}
    )

    assert resolution["customer"].id == customer.id
    assert resolution["confidence"] == "suggested"
    assert resolution["needs_review"] is True


def test_dba_person_owner_is_extracted_from_commercial_insured_name():
    embedded = CustomerResolver.extract_embedded_owner_name(
        "Enmanuel Torres Bonilla DBA Enmanuel Torres Bonilla"
    )

    assert embedded == {
        "owner_name": "Enmanuel Torres Bonilla",
        "entity_name": "Enmanuel Torres Bonilla",
        "full_insured_name": "Enmanuel Torres Bonilla DBA Enmanuel Torres Bonilla",
    }


def test_corporate_dba_prefix_does_not_create_person_owner():
    embedded = CustomerResolver.extract_embedded_owner_name("ABC Trucking LLC DBA XYZ Logistics")

    assert embedded is None


def test_create_customer_organization_uses_organization_primary_entity(mock_db_session):
    resolver = CustomerResolver(mock_db_session)
    customer = resolver.create_customer(
        full_name="2U EXPRESS INC",
        entity_name="2U EXPRESS INC",
        entity_type="organization",
    )
    mock_db_session.flush()

    assert len(customer.entities) == 1
    primary = customer.entities[0]
    assert primary.entity_type == "organization"
    assert primary.entity_name == "2U EXPRESS INC"
    assert primary.is_primary is True


def test_create_customer_for_commercial_organization_skips_real_name_flag(mock_db_session):
    resolver = CustomerResolver(mock_db_session)
    customer = resolver.create_customer_for_commercial("2U EXPRESS INC")

    assert customer.full_name == "2U EXPRESS INC"
    assert customer.needs_real_name_entry is False
    assert customer.entities[0].entity_type == "organization"
