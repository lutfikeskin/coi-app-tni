from core.customer_resolver import CustomerResolver
from core.database import Customer


def test_separate_business_policies_suggest_confirmed_contact_without_assigning(mock_db_session):
    from core.database import Account, Policy

    customer = Customer(full_name="Alex Example")
    account = Account(tenant_id=1, account_type="commercial", display_name="Example Transport LLC")
    policy = Policy(policy_number="APD-EXAMPLE", insured_name="Alex Example / Example Transport LLC",
                    business_name="Example Transport LLC", account=account, customer=customer)
    mock_db_session.add(policy)
    mock_db_session.flush()
    payload = {"classification": {"policy_type": "commercial_auto"},
               "policy": {"policy_number": "NTL-EXAMPLE", "insured_name": "Example Transport LLC"}}
    resolver = CustomerResolver(mock_db_session)
    match = resolver.resolve(payload)
    assert match["customer"] is customer and match["needs_review"]
    assert mock_db_session.query(Policy).count() == 1

    account.tenant_id = 2
    mock_db_session.flush()
    assert resolver.resolve(payload)["customer"] is None
    account.tenant_id = 1
    mock_db_session.add(Policy(policy_number="MTC-EXAMPLE", business_name="Example Transport LLC",
                               account=account, customer=Customer(full_name="Blake Example")))
    mock_db_session.flush()
    assert resolver.resolve(payload)["customer"] is None


def test_exact_person_name_is_confirmed_for_personal_auto(mock_db_session):
    customer = Customer(full_name="Ari Galli")
    mock_db_session.add(customer)
    mock_db_session.commit()

    resolution = CustomerResolver(mock_db_session).resolve(
        {"policy": {"insured_name": "Ari Galli"}, "classification": {"policy_type": "personal_auto"}}
    )

    assert resolution["customer"].id == customer.id
    assert resolution["confidence"] == "confirmed"
    assert resolution["needs_review"] is False


def test_exact_person_name_case_insensitive_match_is_confirmed(mock_db_session):
    customer = Customer(full_name="Ari Galli")
    mock_db_session.add(customer)
    mock_db_session.commit()

    resolution = CustomerResolver(mock_db_session).resolve(
        {"policy": {"insured_name": "ARI GALLI"}, "classification": {"policy_type": "personal_auto"}}
    )

    assert resolution["customer"].id == customer.id
    assert resolution["confidence"] == "confirmed"


def test_entity_variant_match_stays_suggested(mock_db_session):
    from core.database import CustomerEntity

    customer = Customer(full_name="Ari Galli")
    mock_db_session.add(customer)
    mock_db_session.flush()
    mock_db_session.add(
        CustomerEntity(
            customer_id=customer.id,
            entity_name="Ari G",
            entity_type="personal",
            is_primary=False,
            source="manual",
        )
    )
    mock_db_session.commit()

    resolution = CustomerResolver(mock_db_session).resolve(
        {"policy": {"insured_name": "Ari G"}, "classification": {"policy_type": "personal_auto"}}
    )

    assert resolution["customer"].id == customer.id
    assert resolution["confidence"] == "suggested"


def test_commercial_exact_name_stays_suggested(mock_db_session):
    from core.database import CustomerEntity

    customer = Customer(full_name="ABC Trucking LLC")
    mock_db_session.add(customer)
    mock_db_session.flush()
    mock_db_session.add(
        CustomerEntity(
            customer_id=customer.id,
            entity_name="ABC Trucking LLC",
            entity_type="business",
            is_primary=True,
            source="extraction",
        )
    )
    mock_db_session.commit()

    resolution = CustomerResolver(mock_db_session).resolve(
        {"policy": {"insured_name": "ABC Trucking LLC"}, "classification": {"policy_type": "commercial_auto"}}
    )

    assert resolution["confidence"] == "suggested"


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


def test_customer_suggestions_respect_active_tenant(mock_db_session):
    from core.database import Account, CustomerEntity, Party, Policy

    customers = []
    for tenant_id in (1, 2):
        account = Account(tenant_id=tenant_id, account_type="commercial", display_name="Shared Business")
        party = Party(tenant_id=tenant_id, party_type="person", legal_name="Shared Person",
                      display_name="Shared Person")
        customer = Customer(full_name="Shared Person", party=party, account=account)
        customer.entities.append(CustomerEntity(entity_name="Shared Alias", entity_type="personal"))
        mock_db_session.add(Policy(policy_number=f"TENANT-{tenant_id}", insured_name="Shared Business",
                                   account=account, customer=customer))
        customers.append(customer)
    mock_db_session.flush()
    for tenant_id, customer in enumerate(customers, start=1):
        resolver = CustomerResolver(mock_db_session, tenant_id=tenant_id)
        for name, product in (("Shared Business", "commercial_auto"), ("Shared Person", "personal_auto"),
                              ("Shared Alias", "personal_auto")):
            assert resolver.resolve({"policy": {"insured_name": name},
                                     "classification": {"policy_type": product}})["customer"] is customer
    # A malformed cross-tenant policy/contact link must not leak the other tenant's customer.
    customers[1].party.tenant_id = 1
    mock_db_session.flush()
    assert CustomerResolver(mock_db_session, tenant_id=2).resolve(
        {"policy": {"insured_name": "Shared Business"}}
    )["customer"] is None
