from __future__ import annotations

from datetime import date

import pytest

from core.application.dto.customers import CustomerSearchQuery
from core.application.portfolio import PortfolioService
from core.database import (
    Account,
    Customer,
    CustomerEntity,
    Party,
    PartyAlias,
    Policy,
    init_db,
)
from core.platform.unit_of_work import UnitOfWork


def _seed_customers(engine):
    with UnitOfWork(engine) as uow:
        party = Party(
            party_type="organization",
            legal_name="Northwind Legal Holdings",
            display_name="Northwind Party",
            status="active",
        )
        account = Account(
            account_type="commercial",
            display_name="Northwind Account",
            status="active",
        )
        uow.session.add_all([party, account])
        uow.session.flush()
        party.aliases.append(
            PartyAlias(
                tenant_id=1,
                alias_type="dba",
                alias_text="Northwind Fleet Alias",
                is_primary=False,
                source="manual",
            )
        )
        active = Customer(
            full_name="Northwind Logistics",
            primary_email="dispatch@northwind.example",
            party_id=party.id,
            account_id=account.id,
        )
        active.entities.append(
            CustomerEntity(
                entity_name="Northwind Transport",
                entity_type="business",
                is_primary=False,
                source="manual",
            )
        )
        active.policies.append(
            Policy(
                policy_number="NW-100",
                insured_name="Northwind Logistics",
                carrier_name="Harbor Insurance",
                policy_type="commercial_auto",
                effective_date=date(2026, 1, 1),
                expiration_date=date(2027, 1, 1),
                status="Active",
                policy_status="active",
            )
        )
        literal = Customer(full_name="Percent % Under_score\\ Customer")
        duplicate_one = Customer(full_name="Duplicate Name")
        duplicate_two = Customer(full_name="Duplicate Name")
        uow.session.add_all([active, literal, duplicate_one, duplicate_two])
        uow.commit()
        return {
            "active_id": int(active.id),
            "literal_id": int(literal.id),
            "duplicate_ids": (int(duplicate_one.id), int(duplicate_two.id)),
        }


def test_customer_search_query_validates_and_normalizes():
    query = CustomerSearchQuery(query="  Acme  ", filter=" ORPHANS ", page=2, page_size=10)
    assert query.query == "Acme"
    assert query.filter == "orphans"
    with pytest.raises(ValueError, match="Unsupported customer filter"):
        CustomerSearchQuery(filter="unknown")
    with pytest.raises(ValueError, match="page must be at least 1"):
        CustomerSearchQuery(page=0)
    with pytest.raises(ValueError, match="page_size must be between"):
        CustomerSearchQuery(page_size=101)


@pytest.mark.parametrize(
    "term",
    (
        "Northwind Logistics",
        "Northwind Transport",
        "Northwind Account",
        "Northwind Legal Holdings",
        "Northwind Party",
        "Northwind Fleet Alias",
    ),
)
def test_customer_search_matches_each_identity_source_once(tmp_path, term):
    engine = init_db(str(tmp_path / "customer-search.db"))
    ids = _seed_customers(engine)
    with UnitOfWork(engine) as uow:
        result = PortfolioService(uow.session).list_customer_summaries(
            CustomerSearchQuery(query=term, filter="all")
        )
    assert [item.id for item in result.items] == [ids["active_id"]]


def test_customer_filters_and_literal_wildcards(tmp_path):
    engine = init_db(str(tmp_path / "customer-filters.db"))
    ids = _seed_customers(engine)
    with UnitOfWork(engine) as uow:
        portfolio = PortfolioService(uow.session)
        active = portfolio.list_customer_summaries(CustomerSearchQuery(filter="active"))
        orphans = portfolio.list_customer_summaries(CustomerSearchQuery(filter="orphans"))
        percent = portfolio.list_customer_summaries(
            CustomerSearchQuery(query="%", filter="all")
        )
        underscore = portfolio.list_customer_summaries(
            CustomerSearchQuery(query="_", filter="all")
        )
        backslash = portfolio.list_customer_summaries(
            CustomerSearchQuery(query="\\", filter="all")
        )
    assert [item.id for item in active.items] == [ids["active_id"]]
    assert ids["active_id"] not in {item.id for item in orphans.items}
    assert {item.id for item in orphans.items} == {
        ids["literal_id"],
        *ids["duplicate_ids"],
    }
    assert [item.id for item in percent.items] == [ids["literal_id"]]
    assert [item.id for item in underscore.items] == [ids["literal_id"]]
    assert [item.id for item in backslash.items] == [ids["literal_id"]]


def test_customer_paging_is_deterministic_and_detail_is_detached(tmp_path):
    engine = init_db(str(tmp_path / "customer-detail.db"))
    ids = _seed_customers(engine)
    with UnitOfWork(engine) as uow:
        portfolio = PortfolioService(uow.session)
        first = portfolio.list_customer_summaries(
            CustomerSearchQuery(query="Duplicate Name", filter="all", page=1, page_size=1)
        )
        second = portfolio.list_customer_summaries(
            CustomerSearchQuery(query="Duplicate Name", filter="all", page=2, page_size=1)
        )
        detail = portfolio.get_customer_detail_dto(ids["active_id"])
        missing = portfolio.get_customer_detail_dto(999999)

    assert [first.items[0].id, second.items[0].id] == list(ids["duplicate_ids"])
    assert first.total_items == second.total_items == 2
    assert detail is not None
    assert detail.full_name == "Northwind Logistics"
    assert detail.version == 1
    assert detail.account_name == "Northwind Account"
    assert detail.party_name == "Northwind Party"
    assert [entity.name for entity in detail.entities] == ["Northwind Transport"]
    assert [alias.text for alias in detail.aliases] == ["Northwind Fleet Alias"]
    assert [policy.policy_number for policy in detail.policies] == ["NW-100"]
    assert detail.is_orphan is False
    assert missing is None
