"""Bitrix contact import on PostgreSQL: savepoints, partial indexes, and idempotent re-apply."""

from __future__ import annotations

import random
from uuid import uuid4

import pytest
from sqlalchemy.orm import sessionmaker

from core.application.party_contacts import PartyContactService
from core.database import (
    Account,
    AccountAssignmentDecision,
    AccountPartyRole,
    Customer,
    ExternalReference,
    Party,
    Policy,
)
from core.platform.unit_of_work import UnitOfWork
from integrations.bitrix.contact_import import READY_NEW, REFRESH, BitrixContactImportService
from tests.bitrix_contact_fakes import FakeBitrixContacts

pytestmark = pytest.mark.postgres


def _seed(postgres_engine, *, deal_ids: list[str]) -> list[int]:
    token = uuid4().hex
    policy_ids = []
    with UnitOfWork(postgres_engine) as uow:
        for index, deal_id in enumerate(deal_ids):
            organization = Party(
                tenant_id=1,
                party_type="organization",
                legal_name=f"Contact Import Org {token} {index}",
                display_name=f"Contact Import Org {token} {index}",
                status="active",
            )
            account = Account(
                tenant_id=1,
                account_type="commercial",
                display_name=f"Contact Import Account {token} {index}",
                status="active",
            )
            account.roles.append(
                AccountPartyRole(
                    tenant_id=1, party=organization, role_code="named_insured", is_primary=True
                )
            )
            uow.session.add(account)
            uow.session.flush()
            policy = Policy(
                policy_number=f"CI-{token}-{index}",
                insured_name=organization.display_name,
                account_id=account.id,
                bitrix_deal_id=deal_id,
            )
            uow.session.add(policy)
            uow.session.flush()
            policy_ids.append(int(policy.id))
        uow.commit()
    return policy_ids


def test_apply_on_postgres_links_one_person_and_is_idempotent(postgres_engine):
    contact_id = str(random.randint(10**8, 10**9))
    deal_ids = [str(random.randint(10**8, 10**9)) for _ in range(2)]
    policy_ids = _seed(postgres_engine, deal_ids=deal_ids)
    fake = FakeBitrixContacts(
        {
            deal_id: {"contactId": int(contact_id), "contactIds": [int(contact_id)]}
            for deal_id in deal_ids
        },
        {
            contact_id: {
                "NAME": "Dana",
                "LAST_NAME": "Reyes",
                "PHONE": [{"VALUE": "555-201-7788"}, {"VALUE": "555-201-0000"}],
                "EMAIL": [{"VALUE": "dana@example.com"}],
            }
        },
    )
    Session = sessionmaker(bind=postgres_engine)

    with Session() as session:
        service = BitrixContactImportService(session)
        preview = service.fetch_preview(fake.client(), tenant_id=1)
        ours = [row for row in preview.rows if row.policy_id in policy_ids]
        assert [row.status for row in ours] == [READY_NEW, READY_NEW]
        mine = type(preview)(rows=tuple(ours), complete=True, created_at=preview.created_at)
        result = service.apply(mine, tenant_id=1, selected_adoptions=set(), correlation_id=None)
        assert (result.linked_new, result.linked_existing, result.skipped) == (1, 1, [])

    with Session() as session:
        customer_ids = {session.get(Policy, pid).customer_id for pid in policy_ids}
        assert len(customer_ids) == 1
        customer = session.get(Customer, customer_ids.pop())
        reference = (
            session.query(ExternalReference)
            .filter_by(source_system="bitrix", external_type="contact", external_id=contact_id)
            .one()
        )
        assert reference.party_id == customer.party_id
        points = PartyContactService(session).active_points(tenant_id=1, party_id=customer.party_id)
        assert sorted((p.kind, p.is_primary) for p in points) == [
            ("email", True),
            ("phone", False),
            ("phone", True),
        ]
        decisions_before = session.query(AccountAssignmentDecision).count()

    with Session() as session:
        service = BitrixContactImportService(session)
        again = service.fetch_preview(fake.client(), tenant_id=1)
        ours = tuple(row for row in again.rows if row.policy_id in policy_ids)
        assert [row.status for row in ours] == [REFRESH, REFRESH]
        result = service.apply(
            type(again)(rows=ours, complete=True, created_at=again.created_at),
            tenant_id=1,
            selected_adoptions=set(),
            correlation_id=None,
        )
        assert (result.applied, result.unchanged) == (0, 2)
        assert session.query(AccountAssignmentDecision).count() == decisions_before
