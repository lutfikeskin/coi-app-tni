from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from core import business_time
from core.application.dto.policies import PolicySearchQuery
from core.application.party_contacts import PartyContactService
from core.application.portfolio import PortfolioService
from core.application.web_sessions import WebSessionService
from core.contact_points import contact_point_inputs
from core.database import (
    Account,
    AccountAssignmentDecision,
    AccountPartyRole,
    AdditionalInterest,
    AppEvent,
    AppUser,
    AuditEvent,
    Coverage,
    Customer,
    CustomerEntity,
    DocumentIssuance,
    Driver,
    Job,
    Party,
    PartyAlias,
    Policy,
    PolicyRevision,
    PolicyTransaction,
    Vehicle,
    init_db,
)
from core.history_model import PolicyHistory
from core.platform.unit_of_work import UnitOfWork
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _seed(engine, *, count: int = 30, baseline: bool = False):
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web_session = WebSessionService(uow.session).create(int(user.id))
        today = business_time.today()
        policies = []
        for index in range(count):
            policy = Policy(
                policy_number=f"TNI-{index + 1:04d}",
                insured_name=f"Fleet {index + 1} LLC",
                carrier_name="Northstar Mutual" if index % 2 == 0 else "Harbor Insurance",
                underwriter_name="Jordan Lee",
                policy_type="commercial_auto",
                effective_date=today - timedelta(days=30),
                expiration_date=today + timedelta(days=335)
                if index != 0
                else today - timedelta(days=1),
                policy_status="active",
                status="Active",
                updated_at=datetime(2026, 1, 1) + timedelta(days=index),
            )
            if index == 1:
                policy.vehicles.append(
                    Vehicle(
                        year=2024,
                        make="Volvo",
                        model="VNL",
                        vin="4V4NC9EH0RN000001",
                        vehicle_type="Tractor",
                    )
                )
                policy.drivers.append(Driver(full_name="Taylor Morgan", is_excluded=False))
                policy.coverages.append(
                    Coverage(
                        type="Auto Liability",
                        coverage_code="AUTO_LIAB",
                        combined_single_limit=1_000_000,
                        deductible=1_000,
                    )
                )
            uow.session.add(policy)
            policies.append(policy)
        if baseline:
            uow.session.flush()
            for policy in policies:
                seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()
        return web_session


def _seed_customer_directory(engine, *, orphan_count: int = 26):
    with UnitOfWork(engine) as uow:
        party = Party(
            party_type="organization",
            legal_name="Customer Legal Holdings",
            display_name="Customer Party Display",
            status="active",
        )
        account = Account(
            account_type="commercial",
            display_name="Customer Account Display",
            status="active",
        )
        uow.session.add_all([party, account])
        uow.session.flush()
        party.aliases.append(
            PartyAlias(
                tenant_id=1,
                alias_type="dba",
                alias_text="Customer Party Alias",
                is_primary=False,
                source="manual",
            )
        )
        active = Customer(
            full_name="Active Customer LLC",
            primary_email="active@example.com",
            primary_phone="555-0100",
            party_id=party.id,
            account_id=account.id,
        )
        active.entities.append(
            CustomerEntity(
                entity_name="Active Customer Transport",
                entity_type="business",
                source="manual",
                is_primary=False,
            )
        )
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy.customer = active
        uow.session.add(active)
        orphans = []
        for index in range(orphan_count):
            name = "Literal %_ Customer" if index == 0 else f"Orphan Customer {index + 1:02d}"
            customer = Customer(full_name=name)
            uow.session.add(customer)
            orphans.append(customer)
        uow.commit()
        return int(active.id), tuple(int(customer.id) for customer in orphans)


def test_policy_ledger_sorts_by_recorded_premium_with_unrecorded_last(monkeypatch, tmp_path):
    db_path = tmp_path / "web-premium-sort.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=5)
    amounts = {
        "TNI-0001": ("$1,000.00", "1000", "USD"),
        "TNI-0002": ("$250.50", "250.50", None),
        # Older record: text only, no stored amount.
        "TNI-0003": ("$99,999.00", None, None),
        # A stored amount the parser could not read, and another currency.
        "TNI-0004": ("1.000.00", "1.000.00", "USD"),
        "TNI-0005": ("€5,000", "5000", "EUR"),
    }
    with UnitOfWork(engine) as uow:
        for policy in uow.session.query(Policy).filter(Policy.policy_number.in_(amounts)):
            policy.premium, policy.premium_amount, policy.premium_currency = amounts[
                policy.policy_number
            ]
        uow.commit()

    def order(response):
        text = response.text
        return [
            number
            for _, number in sorted((text.index(f">{number}<"), number) for number in amounts)
        ]

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        ascending = client.get("/database/policies", params={"sort": "premium_asc", "group": "0"})
        descending = client.get("/database/policies", params={"sort": "premium_desc", "group": "0"})

    assert ascending.status_code == descending.status_code == 200
    unrecorded = {"TNI-0003", "TNI-0004", "TNI-0005"}
    assert order(ascending)[:2] == ["TNI-0002", "TNI-0001"]
    assert set(order(ascending)[2:]) == unrecorded
    assert order(descending)[:2] == ["TNI-0001", "TNI-0002"]
    assert set(order(descending)[2:]) == unrecorded
    assert 'title="Policies without a recorded amount are listed last."' in ascending.text
    assert "Sort by Premium, currently ascending" in ascending.text


def test_customer_detail_summarizes_portfolio_and_recent_certificates(monkeypatch, tmp_path):
    from core.application.document_issuances import record_certificate_issuance

    db_path = tmp_path / "web-customer-portfolio.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=4)
    active_id, _orphans = _seed_customer_directory(engine, orphan_count=0)
    now = datetime.utcnow()
    with UnitOfWork(engine) as uow:
        customer = uow.session.get(Customer, active_id)
        policies = {
            policy.policy_number: policy
            for policy in uow.session.query(Policy).filter(
                Policy.policy_number.in_(["TNI-0002", "TNI-0003", "TNI-0004"])
            )
        }
        for policy in policies.values():
            policy.customer = customer
            policy.status = policy.policy_status = "active"
            policy.expiration_date = business_time.today() + timedelta(days=90)
        # Stored amount, older text-only premium, and a premium that cannot be summed.
        policies["TNI-0002"].premium, policies["TNI-0002"].premium_amount = "$1,000.00", "1000"
        policies["TNI-0003"].premium, policies["TNI-0003"].premium_amount = "$2,500.50", None
        policies["TNI-0004"].premium, policies["TNI-0004"].premium_amount = "TBD", None
        policies["TNI-0004"].expiration_date = business_time.today() + timedelta(days=12)
        for holder, days in (("Recent Holder", 3), ("Year Holder", 200), ("Old Holder", 500)):
            record_certificate_issuance(
                uow.session,
                policy=policies["TNI-0002"],
                holder_name=holder,
                holder_address=None,
                interest_type="Certificate Holder",
                additional_interest_id=None,
                delivery_channel="gmail_draft",
                actor_email="staff@example.com",
                issued_at=now - timedelta(days=days),
            )
        # Issuances reference policies by id only; another tenant's row on the
        # same policy id must never show or count here.
        uow.session.add(
            DocumentIssuance(
                tenant_id=2,
                issued_at=now - timedelta(days=1),
                policy_id=policies["TNI-0002"].id,
                holder_name="Other Tenant Holder",
                holder_name_key="other tenant holder",
                document_kind="certificate_of_insurance",
                delivery_channel="single_pdf",
            )
        )
        policy_ids = {number: int(policy.id) for number, policy in policies.items()}
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get(f"/database/customers/{active_id}")

    text = response.text
    assert response.status_code == 200
    hero = text.split('id="customer-hero"')[1].split("</section>")[0]
    assert "$3,500.50" in hero
    assert "1 not included" in hero
    assert "in 12 d" in hero
    assert '<dt>COIs · last 12 months</dt><dd class="is-num">2</dd>' in hero
    certificates = text.split('id="customer-certificates"')[1].split("</section>")[0]
    assert "Recent Holder" in certificates and "Old Holder" in certificates
    assert "Other Tenant Holder" not in text
    assert '<span class="policy-section-count">3</span>' in certificates
    assert "Gmail draft · staff@example.com" in certificates
    assert certificates.index("Recent Holder") < certificates.index("Old Holder")
    for number, policy_id in policy_ids.items():
        assert f'href="/coi/create?policy_id={policy_id}"' in text, number


def test_needs_customer_assignment_excludes_expired_and_canceled(monkeypatch, tmp_path):
    """Expired, canceled, and other non-active policies must not appear in the queue."""
    db_path = tmp_path / "needs-customer-active.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    today = business_time.today()
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        active_policy = Policy(
            policy_number="ACTIVE-001",
            insured_name="Active Fleet LLC",
            carrier_name="Northstar",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=30),
            expiration_date=today + timedelta(days=335),
            policy_status="active",
            status="Active",
        )
        expired_policy = Policy(
            policy_number="EXPIRED-001",
            insured_name="Expired Fleet LLC",
            carrier_name="Northstar",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=400),
            expiration_date=today - timedelta(days=35),
            policy_status="active",
            status="Active",
        )
        canceled_policy = Policy(
            policy_number="CANCELED-001",
            insured_name="Canceled Fleet LLC",
            carrier_name="Northstar",
            policy_type="commercial_auto",
            effective_date=today - timedelta(days=30),
            expiration_date=today + timedelta(days=335),
            policy_status="canceled",
            status="Canceled",
        )
        future_policy = Policy(
            policy_number="FUTURE-001",
            insured_name="Future Fleet LLC",
            carrier_name="Northstar",
            policy_type="commercial_auto",
            effective_date=today + timedelta(days=30),
            expiration_date=today + timedelta(days=395),
            policy_status="active",
            status="Active",
        )
        uow.session.add_all([active_policy, expired_policy, canceled_policy, future_policy])
        uow.commit()

    from core.application.policy_query import PolicyQueryService

    with UnitOfWork(engine) as uow:
        qs = PolicyQueryService(uow.session)
        count = qs.count_needs_customer_assignment()
        result = qs.list_needs_customer_assignment(PolicySearchQuery(page=1, page_size=25))

    assert count == 1
    assert result.total_items == 1
    assert result.items[0].policy_number == "ACTIVE-001"


def test_grouped_assignment_groups_by_account_then_name(monkeypatch, tmp_path):
    """Policies with the same account_id form one group; others group by insured name."""
    db_path = tmp_path / "grouped-assignment.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    today = business_time.today()
    with UnitOfWork(engine) as uow:
        user = AppUser(email="operator@example.com", role="user", status="approved")
        uow.session.add(user)
        uow.session.flush()
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="ABC Trucking LLC",
            status="active",
        )
        uow.session.add(account)
        uow.session.flush()
        for i in range(3):
            p = Policy(
                policy_number=f"GRP-A-{i + 1:03d}",
                insured_name="ABC Trucking LLC",
                carrier_name="Northstar",
                policy_type="commercial_auto",
                effective_date=today - timedelta(days=30),
                expiration_date=today + timedelta(days=335),
                policy_status="active",
                status="Active",
                account_id=account.id,
            )
            uow.session.add(p)
        for i in range(2):
            p = Policy(
                policy_number=f"GRP-B-{i + 1:03d}",
                insured_name="John Smith",
                carrier_name="Harbor",
                policy_type="personal_auto",
                effective_date=today - timedelta(days=30),
                expiration_date=today + timedelta(days=335),
                policy_status="active",
                status="Active",
            )
            uow.session.add(p)
        # A lone policy, on its own account or under its own name, forms no group.
        solo_account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="Solo Hauling LLC",
            status="active",
        )
        uow.session.add(solo_account)
        uow.session.flush()
        for number, insured, account_id in (
            ("GRP-C-001", "Solo Hauling LLC", solo_account.id),
            ("GRP-D-001", "Jane Doe", None),
        ):
            uow.session.add(
                Policy(
                    policy_number=number,
                    insured_name=insured,
                    carrier_name="Harbor",
                    policy_type="commercial_auto",
                    effective_date=today - timedelta(days=30),
                    expiration_date=today + timedelta(days=335),
                    policy_status="active",
                    status="Active",
                    account_id=account_id,
                )
            )
        uow.commit()

    from core.application.policy_query import PolicyQueryService

    with UnitOfWork(engine) as uow:
        groups = PolicyQueryService(uow.session).list_needs_customer_assignment_grouped()

    assert len(groups) == 2
    by_name = {g.display_name: g for g in groups}
    assert "Solo Hauling LLC" not in by_name
    assert "Jane Doe" not in by_name
    assert "ABC Trucking LLC" in by_name
    assert "John Smith" in by_name
    assert by_name["ABC Trucking LLC"].policy_count == 3
    assert by_name["ABC Trucking LLC"].account_id is not None
    assert by_name["John Smith"].policy_count == 2
    assert by_name["John Smith"].account_id is None


def test_grouped_assignment_page_shows_groups(monkeypatch, tmp_path):
    """The assignment queue page renders group cards."""
    db_path = tmp_path / "grouped-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=5)
    with UnitOfWork(engine) as uow:
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="Fleet Group",
            status="active",
        )
        uow.session.add(account)
        uow.session.flush()
        for p in uow.session.query(Policy).filter(Policy.customer_id.is_(None)).all():
            p.account_id = account.id
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/database/needs-customer-assignment")

    assert page.status_code == 200
    assert "Assignment groups" in page.text
    assert "Fleet Group" in page.text
    assert "assignment-group-action" in page.text


def test_assignment_page_hides_groups_when_every_policy_stands_alone(monkeypatch, tmp_path):
    """One policy per account or name gives no groups; the queue list still shows them."""
    db_path = tmp_path / "no-groups.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/database/needs-customer-assignment")

    assert page.status_code == 200
    assert "Assignment groups" not in page.text
    assert "assignment-group-action" not in page.text
    assert "TNI-0002" in page.text
    assert "TNI-0003" in page.text


def test_bulk_assignment_resolves_all_policies_in_group(monkeypatch, tmp_path):
    """Bulk POST assigns a customer to all policies in a group."""
    db_path = tmp_path / "bulk-resolve.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        org = Party(
            tenant_id=1,
            party_type="organization",
            legal_name="Fleet LLC",
            display_name="Fleet LLC",
            status="active",
        )
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="Fleet LLC",
            status="active",
        )
        person = Party(
            tenant_id=1,
            party_type="person",
            legal_name="Ari Galli",
            display_name="Ari Galli",
            status="active",
        )
        customer = Customer(full_name="Ari Galli", party=person)
        uow.session.add_all([org, account, person, customer])
        uow.session.flush()
        uow.session.add(
            AccountPartyRole(
                tenant_id=1,
                account_id=account.id,
                party_id=org.id,
                role_code="named_insured",
            )
        )
        for p in uow.session.query(Policy).filter(Policy.customer_id.is_(None)).all():
            p.account_id = account.id
            p.insured_name = "Fleet LLC"
        uow.commit()
        customer_id = int(customer.id)
        account_id = int(account.id)

    with UnitOfWork(engine) as uow:
        from core.application.policy_query import PolicyQueryService

        groups = PolicyQueryService(uow.session).list_needs_customer_assignment_grouped()
    assert len(groups) >= 1
    group_key = groups[0].group_key

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/needs-customer-assignment/group/{group_key}")
        assert detail.status_code == 200
        assert "Bulk assignment" in detail.text

        resolved = client.post(
            f"/database/needs-customer-assignment/group/{group_key}",
            data={
                "_csrf": session.csrf_token,
                "customer_id": str(customer_id),
                "account_id": str(account_id),
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert resolved.status_code == 303

    with UnitOfWork(engine) as uow:
        # TNI-0001 (index 0) is expired and excluded from the active-only group,
        # so it remains unassigned. The other active policies get assigned.
        active_unassigned = (
            uow.session.query(Policy)
            .filter(
                Policy.customer_id.is_(None),
                Policy.expiration_date >= business_time.today(),
            )
            .count()
        )
        assigned_count = uow.session.query(Policy).filter(Policy.customer_id == customer_id).count()
    assert active_unassigned == 0
    assert assigned_count >= 2


def _seed_fleet_account_group(engine, *, count: int, baseline: bool = False):
    """Seed ``count`` policies on one commercial account; return (session, account_id, key).

    With ``baseline`` each policy also gets its own policy master tied to the account.
    """
    session = _seed(engine, count=count, baseline=baseline)
    with UnitOfWork(engine) as uow:
        org = Party(
            tenant_id=1,
            party_type="organization",
            legal_name="Fleet LLC",
            display_name="Fleet LLC",
            status="active",
        )
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="Fleet LLC",
            status="active",
        )
        uow.session.add_all([org, account])
        uow.session.flush()
        uow.session.add(
            AccountPartyRole(
                tenant_id=1,
                account_id=account.id,
                party_id=org.id,
                role_code="named_insured",
            )
        )
        for p in uow.session.query(Policy).filter(Policy.customer_id.is_(None)).all():
            p.account_id = account.id
            p.insured_name = "Fleet LLC"
            if p.policy_master is not None:
                p.policy_master.account_id = account.id
        uow.commit()
        account_id = int(account.id)
    return session, account_id, f"account:{account_id}"


def test_bulk_assignment_creates_one_new_person_for_whole_group(monkeypatch, tmp_path):
    """Group create-person makes one person and assigns it to every policy in the group."""
    db_path = tmp_path / "bulk-create-person.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    # TNI-0001 is expired, so the active group holds TNI-0002..TNI-0004.
    session, account_id, group_key = _seed_fleet_account_group(engine, count=4)
    with UnitOfWork(engine) as uow:
        from core.application.policy_query import PolicyQueryService

        groups = PolicyQueryService(uow.session).list_needs_customer_assignment_grouped()
    group_policy_ids = {p.id for g in groups if g.group_key == group_key for p in g.policies}
    assert len(group_policy_ids) == 3

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        resolved = client.post(
            f"/database/needs-customer-assignment/group/{group_key}",
            data={
                "_csrf": session.csrf_token,
                "new_customer_first_name": "Dana",
                "new_customer_last_name": "Reyes",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
    assert resolved.status_code == 303
    assert resolved.headers["location"] == "/database/needs-customer-assignment?assigned=1"

    with UnitOfWork(engine) as uow:
        new_people = uow.session.query(Customer).filter_by(full_name="Dana Reyes").all()
        assert len(new_people) == 1
        new_customer = new_people[0]
        assert new_customer.party is not None
        assert new_customer.party.party_type == "person"
        assert new_customer.party.tenant_id == 1

        group_policies = uow.session.query(Policy).filter(Policy.id.in_(group_policy_ids)).all()
        assert {p.customer_id for p in group_policies} == {new_customer.id}
        assert {p.account_id for p in group_policies} == {account_id}

        decisions = (
            uow.session.query(AccountAssignmentDecision)
            .filter(AccountAssignmentDecision.policy_id.in_(group_policy_ids))
            .all()
        )
        assert len(decisions) == 3
        assert {d.customer_id for d in decisions} == {new_customer.id}
        assert sorted(d.action for d in decisions) == [
            "create_person",
            "explicit_assignment",
            "explicit_assignment",
        ]
        assert len({d.idempotency_key for d in decisions}) == 3

        contact_roles = (
            uow.session.query(AccountPartyRole)
            .filter_by(
                tenant_id=1,
                account_id=account_id,
                party_id=new_customer.party_id,
                role_code="servicing_contact",
                ended_at=None,
            )
            .count()
        )
        assert contact_roles == 1


def test_bulk_assignment_rejects_business_name_without_partial_writes(monkeypatch, tmp_path):
    """A rejected group create-person leaves the group unassigned and creates nobody."""
    db_path = tmp_path / "bulk-create-person-rejected.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, _, group_key = _seed_fleet_account_group(engine, count=3)
    with UnitOfWork(engine) as uow:
        customers_before = uow.session.query(Customer).count()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        rejected = client.post(
            f"/database/needs-customer-assignment/group/{group_key}",
            data={
                "_csrf": session.csrf_token,
                "new_customer_first_name": "Acme",
                "new_customer_last_name": "Trucking LLC",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
    assert rejected.status_code == 400
    assert "person/contact" in rejected.text

    with UnitOfWork(engine) as uow:
        assert uow.session.query(Customer).count() == customers_before
        assert uow.session.query(AccountAssignmentDecision).count() == 0
        assert (
            uow.session.query(Policy)
            .filter(Policy.customer_id.is_(None), Policy.expiration_date >= business_time.today())
            .count()
            == 2
        )


def test_bulk_separate_account_is_all_or_nothing_when_masters_conflict(monkeypatch, tmp_path):
    """A group whose policy masters hold the account cannot be split; nothing is written."""
    db_path = tmp_path / "bulk-separate-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session, account_id, group_key = _seed_fleet_account_group(engine, count=4, baseline=True)
    with UnitOfWork(engine) as uow:
        before = {
            "accounts": uow.session.query(Account).count(),
            "customers": uow.session.query(Customer).count(),
            "versions": {p.id: p.version for p in uow.session.query(Policy).all()},
        }

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        rejected = client.post(
            f"/database/needs-customer-assignment/group/{group_key}",
            data={
                "_csrf": session.csrf_token,
                "new_customer_first_name": "Dana",
                "new_customer_last_name": "Reyes",
                "create_separate_account": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )

    assert rejected.status_code == 400
    assert "conflicts with policy master" in rejected.text
    assert "Nothing was assigned" in rejected.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(Account).count() == before["accounts"]
        assert uow.session.query(Customer).count() == before["customers"]
        assert uow.session.query(AccountAssignmentDecision).count() == 0
        policies = uow.session.query(Policy).all()
        assert {p.id: p.version for p in policies} == before["versions"]
        assert all(p.customer_id is None for p in policies)
        group = [p for p in policies if p.account_id == account_id]
        assert len(group) == 4
        assert {p.policy_master.account_id for p in group} == {account_id}


def test_needs_customer_assignment_query_uses_only_null_customer_id(monkeypatch, tmp_path):
    db_path = tmp_path / "needs-customer-query.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        assigned = uow.session.query(Policy).filter_by(policy_number="TNI-0001").one()
        customer = Customer(full_name="Assigned Person")
        uow.session.add(customer)
        uow.session.flush()
        assigned.customer_id = customer.id
        uow.commit()

    with UnitOfWork(engine) as uow:
        result = PortfolioService(uow.session).list_needs_customer_assignment(
            PolicySearchQuery(page=1, page_size=25)
        )

    assert result.total_items == 2
    assert {item.policy_number for item in result.items} == {"TNI-0002", "TNI-0003"}


def test_dashboard_and_database_assignment_queue_have_full_page_and_htmx_parity(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "needs-customer-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        assigned = uow.session.query(Policy).filter_by(policy_number="TNI-0001").one()
        customer = Customer(full_name="Assigned Person")
        uow.session.add(customer)
        uow.session.flush()
        assigned.customer_id = customer.id
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        dashboard = client.get("/dashboard")
        full_page = client.get("/database/needs-customer-assignment")
        fragment = client.get("/database/needs-customer-assignment", headers={"HX-Request": "true"})

    assert dashboard.status_code == 200
    assert full_page.status_code == 200
    assert 'class="database-page"' in full_page.text
    assert 'class="database-tabs database-page-tabs"' in full_page.text
    assert 'aria-current="page">Needs customer assignment' in full_page.text
    policies_tab = full_page.text.index('href="/database/policies"')
    customers_tab = full_page.text.index('href="/database/customers"')
    assignment_tab = full_page.text.index('href="/database/needs-customer-assignment"')
    reports_tab = full_page.text.index('href="/database/reports"')
    assert policies_tab < customers_tab < assignment_tab < reports_tab
    assert "TNI-0002" in full_page.text and "TNI-0003" in full_page.text
    assert "TNI-0001" not in full_page.text
    assert 'All<span class="ledger-segment-count">2</span>' in full_page.text
    assert 'class="assignment-ledger"' in full_page.text
    assert 'id="assignment-query"' in full_page.text
    assert ">Assign<" in full_page.text or "Assign<span" in full_page.text
    assert fragment.status_code == 200
    assert 'id="policy-results"' in fragment.text
    assert "TNI-0002" in fragment.text and "TNI-0001" not in fragment.text
    assert "Database areas" not in fragment.text


def test_needs_customer_assignment_page_two_preserves_safe_return_url(monkeypatch, tmp_path):
    db_path = tmp_path / "needs-customer-page-two.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=27)
    with UnitOfWork(engine) as uow:
        assigned = uow.session.query(Policy).filter_by(policy_number="TNI-0001").one()
        customer = Customer(full_name="Assigned Person")
        uow.session.add(customer)
        uow.session.flush()
        assigned.customer_id = customer.id
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="Queue Account",
            status="active",
        )
        uow.session.add(account)
        uow.session.flush()
        for queued_policy in uow.session.query(Policy).filter(Policy.customer_id.is_(None)).all():
            queued_policy.account_id = account.id
        uow.commit()

    queue_url = "/database/needs-customer-assignment?page=2"
    encoded_queue_url = "/database/needs-customer-assignment%3Fpage%3D2"
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        full_page = client.get(queue_url)
        fragment = client.get(queue_url, headers={"HX-Request": "true"})
        detail = client.get(f"/database/needs-customer-assignment/2?back={encoded_queue_url}")
        unsafe_detail = client.get(
            "/database/needs-customer-assignment/2?back=https%3A%2F%2Fevil.example%2Fqueue"
        )

    assert full_page.status_code == 200
    assert "Showing <strong>26–26</strong> of <strong>26</strong> waiting" in full_page.text
    assert "TNI-0002" in full_page.text
    assert (
        full_page.text.count(f"/database/needs-customer-assignment/2?back={encoded_queue_url}") == 2
    )
    assert fragment.status_code == 200
    assert "TNI-0002" in fragment.text
    assert (
        fragment.text.count(f"/database/needs-customer-assignment/2?back={encoded_queue_url}") == 2
    )
    assert detail.status_code == 200
    assert 'href="/database/needs-customer-assignment?page=2"' in detail.text
    assert unsafe_detail.status_code == 200
    assert 'href="/database/needs-customer-assignment"' in unsafe_detail.text


def test_assignment_queue_detail_and_post_resolve_customer(monkeypatch, tmp_path):
    db_path = tmp_path / "assignment-resolve.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=1)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        org = Party(
            tenant_id=1,
            party_type="organization",
            legal_name="Fleet 1 LLC",
            display_name="Fleet 1 LLC",
            status="active",
        )
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="Fleet 1 LLC",
            status="active",
        )
        person = Party(
            tenant_id=1,
            party_type="person",
            legal_name="Ari Galli",
            display_name="Ari Galli",
            status="active",
        )
        customer = Customer(full_name="Ari Galli", party=person)
        uow.session.add_all([org, account, person, customer])
        uow.session.flush()
        uow.session.add(
            AccountPartyRole(
                tenant_id=1,
                account_id=account.id,
                party_id=org.id,
                role_code="named_insured",
            )
        )
        policy.account_id = account.id
        policy.insured_name = "Fleet 1 LLC"
        uow.commit()
        policy_id = int(policy.id)
        policy_version = int(policy.version)
        customer_id = int(customer.id)
        account_id = int(account.id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/needs-customer-assignment/{policy_id}")
        assert detail.status_code == 200
        assert "Fleet 1 LLC" in detail.text
        assert "Confirm servicing customer" in detail.text

        searched = client.get(f"/database/needs-customer-assignment/{policy_id}?customer_q=Ari")
        assert searched.status_code == 200
        assert "Ari Galli" in searched.text
        assert f'value="{customer_id}"' in searched.text

        missing_csrf = client.post(
            f"/database/needs-customer-assignment/{policy_id}",
            data={
                "version": str(policy_version),
                "idempotency_key": "web-assign-1",
                "customer_id": str(customer_id),
                "account_id": str(account_id),
            },
        )
        assert missing_csrf.status_code == 403

        resolved = client.post(
            f"/database/needs-customer-assignment/{policy_id}",
            data={
                "_csrf": session.csrf_token,
                "version": str(policy_version),
                "idempotency_key": "web-assign-1",
                "customer_id": str(customer_id),
                "account_id": str(account_id),
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert resolved.status_code == 303
        assert resolved.headers["location"] == "/database/needs-customer-assignment?assigned=1"

        queue = client.get("/database/needs-customer-assignment?assigned=1")
        assert queue.status_code == 200
        assert "No policies need customer assignment" in queue.text
        assert "Customer assigned. That policy left the queue." in queue.text

    with UnitOfWork(engine) as uow:
        saved = uow.session.get(Policy, policy_id)
        assert saved.customer_id == customer_id
        assert saved.account_id == account_id
        assert (
            uow.session.query(AccountAssignmentDecision).filter_by(policy_id=policy_id).count() == 1
        )


def test_assignment_queue_can_create_person_for_policy(monkeypatch, tmp_path):
    db_path = tmp_path / "assignment-create-person.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=1)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        org = Party(
            tenant_id=1,
            party_type="organization",
            legal_name="Fleet 1 LLC",
            display_name="Fleet 1 LLC",
            status="active",
        )
        account = Account(
            tenant_id=1,
            account_type="commercial",
            display_name="Fleet 1 LLC",
            status="active",
        )
        uow.session.add_all([org, account])
        uow.session.flush()
        uow.session.add(
            AccountPartyRole(
                tenant_id=1,
                account_id=account.id,
                party_id=org.id,
                role_code="named_insured",
            )
        )
        policy.account_id = account.id
        policy.insured_name = "Fleet 1 LLC"
        uow.commit()
        policy_id = int(policy.id)
        policy_version = int(policy.version)
        account_id = int(account.id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/needs-customer-assignment/{policy_id}")
        assert detail.status_code == 200
        assert 'name="new_customer_first_name"' in detail.text
        assert 'name="create_separate_account"' in detail.text

        created = client.post(
            f"/database/needs-customer-assignment/{policy_id}",
            data={
                "_csrf": session.csrf_token,
                "version": str(policy_version),
                "idempotency_key": "web-create-person-1",
                "new_customer_first_name": "Ari",
                "new_customer_last_name": "Galli",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        assert created.status_code == 303

    with UnitOfWork(engine) as uow:
        saved = uow.session.get(Policy, policy_id)
        customer = uow.session.get(Customer, saved.customer_id)
        assert customer is not None
        assert customer.full_name == "Ari Galli"
        assert saved.account_id == account_id
        decision = uow.session.query(AccountAssignmentDecision).filter_by(policy_id=policy_id).one()
        assert decision.action == "create_person"


def test_database_list_is_authenticated_and_server_paginated(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/database/policies")
        client.cookies.set("coi_session", session.raw_token)
        first = client.get("/database/policies")
        second = client.get("/database/policies?page=2")

    assert anonymous.status_code == 401
    assert first.status_code == 200
    assert 'class="database-page"' in first.text
    assert 'class="database-tabs database-page-tabs"' in first.text
    assert 'class="policy-ledger"' in first.text
    assert "Showing <strong>1–25</strong> of <strong>30</strong> policies" in first.text
    assert "TNI-0030" in first.text
    assert "TNI-0001" not in first.text
    assert "Showing <strong>26–30</strong>" in second.text
    assert "TNI-0001" in second.text
    assert "Page 2 of 2" in second.text


def test_database_search_filter_and_sort_are_url_backed(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-search.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=8)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        carrier = client.get("/database/policies?query=Northstar&sort=policy_number_asc")
        expired = client.get("/database/policies?status=expired")
        empty = client.get("/database/policies?query=does-not-exist")

    assert carrier.status_code == 200
    assert carrier.text.count("Northstar Mutual") == 4
    assert 'value="Northstar"' in carrier.text
    assert '<input type="hidden" name="sort" value="policy_number_asc">' in carrier.text
    assert 'aria-label="Sort by Policy, currently ascending"' in carrier.text
    assert expired.status_code == 200
    assert "TNI-0001" in expired.text
    assert "Expired" in expired.text
    assert "No policies match this search" in empty.text
    assert "Clear search and filters" in empty.text


def test_htmx_request_returns_only_matching_results_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-htmx.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=30)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        full = client.get("/database/policies?query=Fleet")
        fragment = client.get("/database/policies?query=Fleet", headers={"HX-Request": "true"})

    assert full.status_code == fragment.status_code == 200
    assert '<section id="policy-results"' in fragment.text
    assert "/static/vendor/htmx/htmx-4.0.0.min.js" in full.text
    assert '"includeIndicatorCSS": false' in full.text
    assert '"noSwap": [204, 304, "4xx", "5xx"]' in full.text
    assert 'rel="icon" href="http://testserver/static/brand/logo.png"' in full.text
    assert "/static/js/app.js" in full.text
    assert full.text.count("/static/js/review-draft-autosave.js") == 1
    assert 'hx-trigger="submit, input changed delay:350ms' in full.text
    assert "<html" not in fragment.text
    assert "Application navigation" not in fragment.text
    assert "TNI-0030" in full.text and "TNI-0030" in fragment.text
    assert 'hx-target="#policy-results"' in fragment.text
    assert 'class="ledger-sort' in fragment.text
    assert 'id="policy-ledger-controls"' in fragment.text
    assert fragment.text.count('hx-swap-oob="outerHTML"') == 2


def test_database_tabs_swap_workspace_content_without_full_page(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-tabs.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=3)
    headers = {
        "HX-Request": "true",
        "HX-Target": "database-page-content",
    }

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        customers = client.get("/database/customers", headers=headers)
        assignment = client.get("/database/needs-customer-assignment", headers=headers)
        reports = client.get("/database/reports", headers=headers)

    for response in (customers, assignment, reports):
        assert response.status_code == 200
        assert "<html" not in response.text
        assert 'id="database-page-header"' in response.text
        assert 'class="workspace-heading database-hero"' in response.text
        assert 'id="database-tabs"' in response.text
        assert 'hx-swap-oob="outerHTML"' in response.text

    assert 'aria-current="page">Customers' in customers.text
    assert 'id="customer-results"' in customers.text
    assert "ledger-toolbar" in customers.text
    assert 'aria-current="page">Needs customer assignment' in assignment.text
    assert 'id="policy-results"' in assignment.text
    assert 'aria-current="page">Reports' in reports.text
    assert 'id="report-workspace"' in reports.text
    assert 'id="report-results"' in reports.text


def test_database_tabs_share_page_shell(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-shell.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=2)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        pages = {
            "policies": client.get("/database/policies"),
            "customers": client.get("/database/customers"),
            "assignment": client.get("/database/needs-customer-assignment"),
            "pending": client.get("/database/pending-cancellations"),
            "reports": client.get("/database/reports"),
        }

    for response in pages.values():
        assert response.status_code == 200
        assert 'class="database-page"' in response.text
        assert 'id="database-page-header"' in response.text
        assert 'class="workspace-heading database-hero"' in response.text
        assert 'class="database-tabs database-page-tabs"' in response.text
        # The same kicker-and-title header on every tab keeps the tabs from moving.
        header = response.text.split('id="database-page-header"', 1)[1].split("</header>", 1)[0]
        assert header.count("<p") == 1
        assert header.count("<h1>") == 1

    assert "Process new policy" in pages["policies"].text
    assert "Process new policy" not in pages["customers"].text
    assert "ledger-toolbar" in pages["policies"].text
    assert "ledger-toolbar" in pages["customers"].text
    assert "Download CSV" in pages["reports"].text


def test_policy_ledger_sort_segments_and_grouping_are_url_backed(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-ledger.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=30)
    with UnitOfWork(engine) as uow:
        soon = uow.session.query(Policy).filter_by(policy_number="TNI-0003").one()
        soon.expiration_date = business_time.today() + timedelta(days=10)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        default = client.get("/database/policies")
        ascending = client.get(
            "/database/policies?sort=insured_name_asc",
            headers={"HX-Request": "true"},
        )
        descending = client.get("/database/policies?sort=policy_number_desc")
        inactive = client.get("/database/policies?status=inactive")
        expiring = client.get("/database/policies?status=expiring")
        flat = client.get("/database/policies?group=0&sort=carrier_asc&page=2")
        invalid_sort = client.get("/database/policies?sort=customer_email_asc")

    assert default.status_code == 200
    assert "data-ledger-toggle" in default.text
    assert "Active beyond 60 days · future" in default.text
    assert 'class="ledger-segment-count">30<' in default.text
    assert 'class="ledger-segment-count">29<' in default.text
    assert 'class="ledger-segment-count">1<' in default.text
    assert 'role="switch" aria-checked="true" aria-label="Group by expiration"' in default.text

    assert '<section id="policy-results"' in ascending.text
    assert "<html" not in ascending.text
    assert 'aria-label="Sort by Insured, currently ascending"' in ascending.text
    assert "sort=insured_name_desc" in ascending.text
    assert 'hx-target="#policy-results"' in ascending.text

    assert descending.text.index("TNI-0030") < descending.text.index("TNI-0029")
    assert 'aria-label="Sort by Policy, currently descending"' in descending.text

    assert "TNI-0001" in inactive.text
    assert "TNI-0002" not in inactive.text
    assert "Expired &amp; canceled" in inactive.text
    assert "expired 1 d ago" in inactive.text
    assert "TNI-0003" in expiring.text and "TNI-0004" not in expiring.text
    assert "Expiring within 30 days" in expiring.text
    assert 'class="ledger-rel ledger-rel-urgent">in 10 d<' in expiring.text

    assert 'role="switch" aria-checked="false" aria-label="Group by expiration"' in flat.text
    assert "ledger-group-head" not in flat.text
    assert "Showing <strong>26–30</strong>" in flat.text
    assert "group=0" in flat.text and "sort=carrier_asc" in flat.text
    assert invalid_sort.status_code == 400


def test_policy_ledger_row_preview_fragment(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-preview.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=3)
    with UnitOfWork(init_db(str(db_path))) as uow:
        policy_id = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get(f"/database/policies/{policy_id}/preview")
        client.cookies.set("coi_session", session.raw_token)
        preview = client.get(
            f"/database/policies/{policy_id}/preview?back=/database/policies%3Fstatus%3Dactive",
            headers={"HX-Request": "true"},
        )
        missing = client.get("/database/policies/999999/preview", headers={"HX-Request": "true"})

    assert anonymous.status_code == 401
    assert preview.status_code == 200
    assert "<html" not in preview.text
    assert "<h4>Coverages</h4><span>1</span>" in preview.text
    assert "Auto Liability" in preview.text and "AUTO_LIAB" not in preview.text
    assert "$1,000" in preview.text
    assert "$1,000,000" in preview.text
    assert "2024 Volvo VNL" in preview.text
    assert "<code>4V4NC9EH0RN000001</code>" in preview.text
    assert f'href="/coi/create?policy_id={policy_id}"' in preview.text
    assert "back=/database/policies%3Fstatus%3Dactive" in preview.text
    assert missing.status_code == 404


def test_policy_ledger_export_selected_downloads_and_audits(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-export-selected.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=5)
    with UnitOfWork(engine) as uow:
        ids = [policy.id for policy in uow.session.query(Policy).order_by(Policy.id).limit(2).all()]

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/database/policies")
        csrf = session.csrf_token
        csrf_headers = {"X-CSRF-Token": csrf}
        missing_csrf = client.post("/database/policies/export", data={"policy_id": ids})
        empty = client.post("/database/policies/export", data={"_csrf": csrf}, headers=csrf_headers)
        exported = client.post(
            "/database/policies/export",
            data={"_csrf": csrf, "policy_id": ids + [ids[0]]},
            headers=csrf_headers,
        )

    assert 'form="policy-export-form"' in page.text
    assert missing_csrf.status_code == 403
    assert empty.status_code == 400
    assert exported.status_code == 200
    assert (
        exported.headers["content-disposition"] == 'attachment; filename="policies_selected.xlsx"'
    )
    assert exported.headers["cache-control"] == "private, no-store"
    assert exported.content[:2] == b"PK"
    with UnitOfWork(engine) as uow:
        events = uow.session.query(AuditEvent).filter_by(action="database.exported").all()
        assert len(events) == 1
        assert events[0].object_id == "selected_policies"
        assert events[0].metadata_json["policy_count"] == 2
        assert not events[0].metadata_json.get("search_term")


def test_customer_directory_is_url_backed_paginated_and_htmx_addressable(monkeypatch, tmp_path):
    db_path = tmp_path / "web-customers.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    active_id, orphan_ids = _seed_customer_directory(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/database/customers")
        client.cookies.set("coi_session", session.raw_token)
        active = client.get("/database/customers")
        all_customers = client.get("/database/customers?filter=all")
        second_page = client.get("/database/customers?filter=all&page=2")
        alias = client.get(
            "/database/customers?query=Customer+Party+Alias&filter=all",
            headers={"HX-Request": "true"},
        )
        literal = client.get("/database/customers", params={"query": "%_", "filter": "all"})

    assert anonymous.status_code == 401
    assert active.status_code == 200
    assert 'class="database-page"' in active.text
    assert 'class="database-tabs database-page-tabs"' in active.text
    assert "Active Customer LLC" in active.text
    assert "Orphan Customer 01" not in active.text
    assert 'href="/database/customers"' in active.text
    assert 'aria-current="page">Customers' in active.text
    assert 'href="/database/policies"' in active.text
    assert "Showing <strong>1–25</strong> of <strong>27</strong> customers" in all_customers.text
    assert "Showing <strong>26–27</strong>" in second_page.text
    assert "Orphan Customer 26" in second_page.text
    assert alias.status_code == 200
    assert '<section id="customer-results"' in alias.text
    assert "Active Customer LLC" in alias.text
    assert "<html" not in alias.text
    assert "Literal %_ Customer" in literal.text
    assert "Active Customer LLC" not in literal.text
    assert active_id not in orphan_ids


def test_policy_ledger_remembers_view_preferences_but_not_filters(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-view-prefs.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _seed(init_db(str(db_path)), count=3)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        first = client.get("/database/policies")
        chosen = client.get(
            "/database/policies?status=active&sort=carrier_desc&group=0",
            headers={"HX-Request": "true"},
        )
        returned = client.get("/database/policies")
        searched = client.get("/database/policies?query=Fleet&sort=carrier_desc&group=0")
        client.cookies.set("tni_policies_view", "sort=bogus&group=7")
        tampered = client.get("/database/policies")

    assert 'role="switch" aria-checked="true" aria-label="Group by expiration"' in first.text
    assert "tni_policies_view=" in chosen.headers["set-cookie"]
    assert "Path=/database" in chosen.headers["set-cookie"]
    assert "HttpOnly" in chosen.headers["set-cookie"]
    assert 'role="switch" aria-checked="false" aria-label="Group by expiration"' in returned.text
    assert 'aria-label="Sort by Carrier, currently descending"' in returned.text
    assert 'aria-current="true">All<' in returned.text
    assert '<input type="hidden" name="sort" value="carrier_desc">' in searched.text
    assert '<input type="hidden" name="group" value="0">' in searched.text
    assert tampered.status_code == 200
    assert 'role="switch" aria-checked="true" aria-label="Group by expiration"' in tampered.text


def test_customer_ledger_segments_sort_and_preview(monkeypatch, tmp_path):
    db_path = tmp_path / "web-customer-ledger.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    active_id, _orphan_ids = _seed_customer_directory(engine, orphan_count=2)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy.expiration_date = business_time.today() + timedelta(days=20)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/database/customers")
        by_policies = client.get(
            "/database/customers?filter=all&sort=policies_desc",
            headers={"HX-Request": "true"},
        )
        returned = client.get("/database/customers")
        preview = client.get(
            f"/database/customers/{active_id}/preview?filter=all&sort=policies_desc",
            headers={"HX-Request": "true"},
        )
        invalid_sort = client.get("/database/customers?sort=premium_desc")

    assert 'class="customer-ledger"' in page.text
    assert 'class="ledger-segment-count">1<' in page.text
    assert 'class="ledger-segment-count">3<' in page.text
    assert "Active Customer LLC" in page.text
    assert "in 20 d" in page.text
    assert '<section id="customer-results"' in by_policies.text
    assert 'id="customer-ledger-controls"' in by_policies.text
    assert by_policies.text.index("Active Customer LLC") < by_policies.text.index("Orphan Customer")
    assert 'aria-label="Sort by Policies, currently descending"' in by_policies.text
    assert 'aria-label="Sort by Policies, currently descending"' in returned.text
    assert preview.status_code == 200
    assert "<html" not in preview.text
    assert "TNI-0002" in preview.text
    assert "Active Customer Transport" in preview.text
    assert "Customer Party Alias" in preview.text
    assert (
        f'href="/database/customers/{active_id}?filter=all&amp;sort=policies_desc"' in preview.text
    )
    assert invalid_sort.status_code == 400


def test_customer_detail_preserves_list_state_and_shows_identity_forms(monkeypatch, tmp_path):
    db_path = tmp_path / "web-customer-detail.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    active_id, orphan_ids = _seed_customer_directory(engine, orphan_count=1)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/customers/{active_id}?query=Active&filter=all&page=2")
        orphan = client.get(f"/database/customers/{orphan_ids[0]}?filter=orphans")
        missing = client.get("/database/customers/999999")

    assert detail.status_code == 200
    assert "Active Customer LLC" in detail.text
    assert "Customer Account Display" in detail.text
    assert "Customer Party Display" in detail.text
    assert "Active Customer Transport" in detail.text
    assert "Customer Party Alias" in detail.text
    assert "TNI-0002" in detail.text
    assert 'href="/database/customers?query=Active&amp;filter=all&amp;page=2"' in detail.text
    assert "Add alternate entity" in detail.text
    assert 'name="version"' in detail.text
    assert "Read-only customer migration slice" not in detail.text
    assert orphan.status_code == 200
    assert "No linked policies" in orphan.text
    assert '<span class="status-badge status-expired">No policies</span>' in orphan.text
    # Record pages sit under the Database tabs; the customer owns the h1.
    assert 'href="/database/customers"  aria-current="page">Customers' in detail.text
    assert '<p class="database-hero-title">Database</p>' in detail.text
    assert '<h1 id="customer-hero-title" class="customer-hero-name">Active Customer LLC</h1>' in (
        detail.text
    )
    assert "No account linked" in orphan.text
    assert "No party linked" in orphan.text
    assert "No policies are associated" in orphan.text
    assert missing.status_code == 404
    assert "requested customer no longer exists" in missing.text


def _seed_identity_customer(engine, *, needs_real_name: bool = True) -> int:
    with UnitOfWork(engine) as uow:
        customer = Customer(
            full_name="TEMP PLACEHOLDER",
            needs_real_name_entry=needs_real_name,
            version=1,
        )
        uow.session.add(customer)
        uow.commit()
        return int(customer.id)


def test_customer_personal_name_repair_full_page_and_htmx(monkeypatch, tmp_path):
    db_path = tmp_path / "web-customer-name-repair.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=1)
    customer_id = _seed_identity_customer(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(f"/database/customers/{customer_id}")
        assert page.status_code == 200
        assert "Update personal name" in page.text
        assert 'value="1"' in page.text

        full = client.post(
            f"/database/customers/{customer_id}/personal-name",
            data={
                "_csrf": session.csrf_token,
                "version": "1",
                "full_name": "  Jane Operator  ",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        fragment = client.post(
            f"/database/customers/{customer_id}/entities",
            data={
                "_csrf": session.csrf_token,
                "version": "2",
                "entity_name": "Jane Logistics",
                "entity_type": "business",
            },
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )

    assert full.status_code == 200
    assert "<html" in full.text
    assert "Jane Operator" in full.text
    assert "Personal name updated." in full.text
    assert "Name review needed" not in full.text
    assert fragment.status_code == 200
    assert "<html" not in fragment.text
    assert "Jane Logistics" in fragment.text
    assert "Alternate entity added." in fragment.text
    assert 'id="customer-identity"' in fragment.text

    with UnitOfWork(engine) as uow:
        customer = uow.session.query(Customer).filter_by(id=customer_id).one()
        assert customer.full_name == "Jane Operator"
        assert customer.needs_real_name_entry is False
        assert customer.version == 3
        names = {
            entity.entity_name
            for entity in uow.session.query(CustomerEntity).filter_by(customer_id=customer_id)
        }
        assert "Jane Operator" in names
        assert "Jane Logistics" in names
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="customer.personal_name_repaired")
            .count()
            == 1
        )
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="customer.alternate_entity_added")
            .count()
            == 1
        )


def test_customer_identity_stale_validation_missing_and_forbidden(monkeypatch, tmp_path):
    db_path = tmp_path / "web-customer-identity-errors.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=1)
    customer_id = _seed_identity_customer(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.post(
            f"/database/customers/{customer_id}/entities",
            data={
                "_csrf": "missing",
                "version": "1",
                "entity_name": "No Access",
                "entity_type": "dba",
            },
        )
        client.cookies.set("coi_session", session.raw_token)
        stale = client.post(
            f"/database/customers/{customer_id}/personal-name",
            data={
                "_csrf": session.csrf_token,
                "version": "99",
                "full_name": "Stale Name",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        blank = client.post(
            f"/database/customers/{customer_id}/personal-name",
            data={
                "_csrf": session.csrf_token,
                "version": "1",
                "full_name": "   ",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        bad_type = client.post(
            f"/database/customers/{customer_id}/entities",
            data={
                "_csrf": session.csrf_token,
                "version": "1",
                "entity_name": "Bad Type Co",
                "entity_type": "franchise",
            },
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )
        missing = client.post(
            "/database/customers/999999/entities",
            data={
                "_csrf": session.csrf_token,
                "version": "1",
                "entity_name": "Missing",
                "entity_type": "dba",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert anonymous.status_code == 401
    assert stale.status_code == 409
    assert "changed after you opened" in stale.text
    assert 'value="1"' in stale.text
    assert blank.status_code == 422
    assert "Personal name is required" in blank.text
    assert bad_type.status_code == 422
    assert "Unsupported entity type" in bad_type.text
    assert "<html" not in bad_type.text
    assert missing.status_code == 404


def test_customer_directory_empty_states_and_invalid_filter(monkeypatch, tmp_path):
    db_path = tmp_path / "web-customer-empty.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        active_empty = client.get("/database/customers")
        orphan_empty = client.get("/database/customers?filter=orphans")
        no_match = client.get("/database/customers?query=missing&filter=all")
        invalid = client.get("/database/customers?filter=invalid")

    assert "No active customer profiles" in active_empty.text
    assert "No orphan customer profiles" in orphan_empty.text
    assert "No customers match this search" in no_match.text
    assert invalid.status_code == 400
    assert "Unsupported customer filter" in invalid.text


def test_database_reports_estimate_download_headers_and_audit(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-reports.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policies = uow.session.query(Policy).order_by(Policy.id).all()
        policies[0].expiration_date = business_time.today() + timedelta(days=10)
        policies[1].expiration_date = business_time.today() + timedelta(days=45)
        policies[2].expiration_date = business_time.today() + timedelta(days=120)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        anonymous = client.get("/database/reports")
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/database/reports?days=30")
        estimate = client.get(
            "/database/reports?report=expiring&days=60",
            headers={"HX-Request": "true", "HX-Target": "report-results"},
        )
        window_120 = client.get(
            "/database/reports?report=expiring&days=120",
            headers={"HX-Request": "true", "HX-Target": "report-results"},
        )
        invalid = client.get("/database/reports?days=45")
        invalid_fragment = client.get(
            "/database/reports?days=45",
            headers={"HX-Request": "true", "HX-Target": "report-results"},
        )
        missing_csrf = client.post(
            "/database/reports/expiring-policies/csv",
            data={"days": "30"},
        )
        csv_download = client.post(
            "/database/reports/expiring-policies/csv",
            data={"_csrf": session.csrf_token, "days": "30"},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        xlsx_download = client.post(
            "/database/reports/expiring-policies/xlsx",
            data={"_csrf": session.csrf_token, "days": "60"},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert anonymous.status_code == 401
    assert page.status_code == 200
    assert 'class="database-page"' in page.text
    assert 'class="database-tabs database-page-tabs"' in page.text
    assert 'href="/database/reports"' in page.text
    assert 'aria-current="page">Reports' in page.text
    assert "<b>1</b> <span>rows · 5 columns</span>" in page.text
    assert "Download CSV" in page.text and ">XLSX<" in page.text
    assert estimate.status_code == 200
    assert estimate.text.lstrip().startswith('<section id="report-results"')
    assert '<div id="report-summary"' in estimate.text
    assert 'hx-swap-oob="outerHTML"' in estimate.text
    assert "<b>2</b> <span>rows · 5 columns</span>" in estimate.text
    assert "TNI-0001" in estimate.text and "TNI-0002" in estimate.text
    assert "TNI-0003" not in estimate.text
    assert "<html" not in estimate.text
    assert invalid.status_code == 422
    assert 'value="120"' in page.text
    # The 120-day window reaches the policy expiring in 120 days.
    assert window_120.status_code == 200
    assert "<b>3</b> <span>rows" in window_120.text
    assert "30, 60, 90, or 120 days" in invalid.text
    assert invalid_fragment.status_code == 422
    assert invalid_fragment.text.lstrip().startswith('<section id="report-results"')
    assert "30, 60, 90, or 120 days" in invalid_fragment.text
    assert missing_csrf.status_code == 403
    assert "<html" in invalid.text
    assert csv_download.status_code == 200
    assert csv_download.headers["content-type"].startswith("text/csv")
    assert (
        csv_download.headers["content-disposition"]
        == 'attachment; filename="expiring_policies_30d.csv"'
    )
    assert csv_download.headers["cache-control"] == "private, no-store"
    assert b"TNI-0001" in csv_download.content
    assert b"TNI-0002" not in csv_download.content
    assert xlsx_download.status_code == 200
    assert xlsx_download.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert (
        xlsx_download.headers["content-disposition"]
        == 'attachment; filename="expiring_policies_60d.xlsx"'
    )
    assert xlsx_download.content.startswith(b"PK")
    with UnitOfWork(engine) as uow:
        events = uow.session.query(AuditEvent).filter_by(action="database.exported").all()
        assert len(events) == 2
        assert {event.metadata_json["format"] for event in events} == {"csv", "excel"}
        assert {event.metadata_json["policy_count"] for event in events} == {1, 2}


def test_additional_interests_report_estimate_download_and_audit(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-ai-reports.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policies = uow.session.query(Policy).order_by(Policy.id).all()
        policies[0].additional_interests.append(
            AdditionalInterest(
                name="Delta Express INC",
                address="100 Dock St",
                interest_type="Certificate Holder",
            )
        )
        policies[1].additional_interests.append(
            AdditionalInterest(
                name="Other Party",
                interest_type="Loss Payee",
            )
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/database/reports?report=interests")
        filtered = client.get(
            "/database/reports?report=interests&interest_name=Delta&interest_type=Certificate%20Holder",
            headers={
                "HX-Request": "true",
                "HX-Target": "report-results",
            },
        )
        csv_download = client.post(
            "/database/reports/additional-interests/csv",
            data={
                "_csrf": session.csrf_token,
                "interest_name": "Delta",
                "interest_type": "Certificate Holder",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        xlsx_download = client.post(
            "/database/reports/additional-interests/xlsx",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert page.status_code == 200
    assert "Additional Interests" in page.text
    assert 'id="report-interest-name"' in page.text
    assert "Delta Express INC" in page.text and "Other Party" in page.text
    assert filtered.status_code == 200
    assert filtered.text.lstrip().startswith('<section id="report-results"')
    assert "<b>1</b> <span>rows · 5 columns</span>" in filtered.text
    assert "Delta Express INC" in filtered.text
    assert "Other Party" not in filtered.text
    assert csv_download.status_code == 200
    assert csv_download.headers["content-type"].startswith("text/csv")
    assert b"Delta Express INC" in csv_download.content
    assert b"Other Party" not in csv_download.content
    assert xlsx_download.status_code == 200
    assert xlsx_download.content.startswith(b"PK")
    with UnitOfWork(engine) as uow:
        events = (
            uow.session.query(AuditEvent)
            .filter_by(action="database.exported", object_id="additional_interests")
            .all()
        )
        assert len(events) == 2
        assert {event.metadata_json["format"] for event in events} == {"csv", "excel"}
        assert {event.metadata_json["additional_interest_count"] for event in events} == {1, 2}


def test_database_reports_enforce_row_and_payload_limits_without_success_audit(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "web-database-report-limits.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        for index, policy in enumerate(
            uow.session.query(Policy).order_by(Policy.id).all(), start=1
        ):
            policy.expiration_date = business_time.today() + timedelta(days=index)
        uow.commit()
    row_limited = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        report_sync_row_limit=1,
    )
    byte_limited = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        report_sync_row_limit=10,
        report_sync_byte_limit=1,
    )

    with TestClient(create_app(row_limited, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/database/reports?days=30")
        interests_page = client.get("/database/reports?report=interests")
        oversized = client.post(
            "/database/reports/expiring-policies/csv",
            data={"_csrf": session.csrf_token, "days": "30"},
            headers={"X-CSRF-Token": session.csrf_token},
        )
    with TestClient(create_app(byte_limited, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        payload_oversized = client.post(
            "/database/reports/expiring-policies/csv",
            data={"_csrf": session.csrf_token, "days": "30"},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert page.status_code == 200
    assert "Above the synchronous limit (1 rows)" in page.text
    assert 'action="/database/reports/expiring-policies/csv' not in page.text
    assert 'action="/database/reports/additional-interests/csv"' in interests_page.text
    assert oversized.status_code == 413
    assert "exceeds the synchronous generation limit" in oversized.text
    assert payload_oversized.status_code == 413
    assert "exceeds the synchronous payload limit" in payload_oversized.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AuditEvent).filter_by(action="database.exported").count() == 0


_REPORT_JOB_CASES = {
    "expiring": {
        "page": "/database/reports?days=30",
        "path": "/database/reports/expiring-policies/{fmt}/jobs",
        "data": {"days": "30"},
        "label": "Expiring policies",
        "csv_prefix": b"policy_number",
    },
    "customers": {
        "page": "/database/reports?report=customers",
        "path": "/database/reports/customer-directory/{fmt}/jobs",
        "data": {},
        "label": "Customer directory",
        "csv_prefix": b"full_name",
    },
    "full": {
        "page": "/database/reports?report=full",
        "path": "/database/reports/full-policy-database/{fmt}/jobs",
        "data": {},
        "label": "Full policy database",
        "csv_prefix": b"PK",
    },
    "search": {
        "page": "/database/reports?report=search&q=TNI-0001",
        "path": "/database/reports/search-results/{fmt}/jobs",
        "data": {"search_term": "TNI-0001"},
        "label": "Search results",
        "csv_prefix": b"PK",
    },
}


def _report_job_app(tmp_path, monkeypatch, name: str):
    db_path = tmp_path / f"{name}.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        for policy in uow.session.query(Policy).all():
            policy.expiration_date = business_time.today() + timedelta(days=1)
        uow.session.add(Customer(full_name="Web Directory Customer"))
        uow.commit()
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        report_sync_row_limit=1,
        report_jobs_inline_enabled=True,
    )
    return engine, session, create_app(settings, rate_limiter=MemoryRateLimiter())


def _latest_job_uuid(engine) -> str:
    with UnitOfWork(engine) as uow:
        return str(uow.session.query(Job).order_by(Job.id.desc()).first().job_uuid)


@pytest.mark.parametrize("kind", sorted(_REPORT_JOB_CASES))
def test_report_job_submission_updates_recent_exports_in_place(monkeypatch, tmp_path, kind):
    case = _REPORT_JOB_CASES[kind]
    engine, session, app = _report_job_app(tmp_path, monkeypatch, f"web-report-job-{kind}")
    csrf = {"X-CSRF-Token": session.csrf_token}

    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        page = client.get(case["page"])
        submitted = client.post(
            case["path"].format(fmt="csv"),
            data={"_csrf": session.csrf_token, "idempotency_key": f"{kind}-1", **case["data"]},
            headers={**csrf, "HX-Request": "true", "HX-Target": "recent-exports"},
        )
        job_uuid = _latest_job_uuid(engine)
        repeated = client.post(
            case["path"].format(fmt="csv"),
            data={"_csrf": session.csrf_token, "idempotency_key": f"{kind}-1", **case["data"]},
            headers={**csrf, "HX-Request": "true", "HX-Target": "recent-exports"},
        )
        plain = client.post(
            case["path"].format(fmt="xlsx"),
            data={"_csrf": session.csrf_token, "idempotency_key": f"{kind}-2", **case["data"]},
            headers=csrf,
            follow_redirects=False,
        )
        download = client.get(f"/database/report-jobs/{job_uuid}/artifact")
        old_page = client.get(f"/database/report-jobs/{job_uuid}")

    assert f'action="{case["path"].format(fmt="csv")}"' in page.text
    assert 'hx-target="#recent-exports"' in page.text
    assert "Start export job" in page.text
    assert submitted.status_code == 200
    assert submitted.text.lstrip().startswith('<section id="recent-exports"')
    assert "<html" not in submitted.text
    assert case["label"] in submitted.text and "· CSV" in submitted.text
    assert f'href="/database/report-jobs/{job_uuid}/artifact"' in submitted.text
    assert "hx-trigger" not in submitted.text
    assert repeated.text.count(f"/database/report-jobs/{job_uuid}/artifact") == 1
    assert plain.status_code == 303
    assert plain.headers["location"].startswith(f"/database/reports?report={kind}")
    assert download.status_code == 200
    assert download.headers["cache-control"] == "private, no-store"
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.content.startswith(case["csv_prefix"])
    assert old_page.status_code == 404


@pytest.mark.parametrize("kind", sorted(_REPORT_JOB_CASES))
def test_report_job_cancel_and_retry_stay_in_recent_exports(monkeypatch, tmp_path, kind):
    case = _REPORT_JOB_CASES[kind]
    engine, session, app = _report_job_app(tmp_path, monkeypatch, f"web-report-cancel-{kind}")
    htmx = {
        "X-CSRF-Token": session.csrf_token,
        "HX-Request": "true",
        "HX-Target": "recent-exports",
    }
    from core.platform.runtime import AppRuntime

    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        original_dispatch = AppRuntime.dispatch_job
        monkeypatch.setattr(AppRuntime, "dispatch_job", lambda self, job_uuid: False)
        queued = client.post(
            case["path"].format(fmt="csv"),
            data={"_csrf": session.csrf_token, "idempotency_key": f"{kind}-c", **case["data"]},
            headers=htmx,
        )
        job_uuid = _latest_job_uuid(engine)
        cancelled = client.post(
            f"/database/report-jobs/{job_uuid}/cancel",
            data={"_csrf": session.csrf_token},
            headers=htmx,
        )
        monkeypatch.setattr(AppRuntime, "dispatch_job", original_dispatch)
        retried = client.post(
            f"/database/report-jobs/{job_uuid}/retry",
            data={"_csrf": session.csrf_token},
            headers=htmx,
        )
        new_job_uuid = _latest_job_uuid(engine)

    assert queued.status_code == 200
    assert "Queued" in queued.text
    assert 'hx-trigger="load delay:3s"' in queued.text
    assert f"/database/report-jobs/{job_uuid}/cancel" in queued.text
    assert cancelled.status_code == 200
    assert "Cancelled" in cancelled.text
    assert f"/database/report-jobs/{job_uuid}/retry" in cancelled.text
    assert retried.status_code == 200
    assert new_job_uuid != job_uuid
    assert f"/database/report-jobs/{new_job_uuid}/artifact" in retried.text


def test_search_results_report_requires_a_term(monkeypatch, tmp_path):
    _engine, session, app = _report_job_app(tmp_path, monkeypatch, "web-report-search-term")

    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        empty_page = client.get("/database/reports?report=search")
        page = client.get("/database/reports?report=search&q=TNI-0001")
        blank = client.post(
            "/database/reports/search-results/csv/jobs",
            data={
                "_csrf": session.csrf_token,
                "search_term": "   ",
                "idempotency_key": "web-search-blank",
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )

    assert "Enter a search term to preview and export matching policies." in empty_page.text
    assert 'action="/database/reports/search-results/xlsx/jobs"' not in empty_page.text
    assert 'value="TNI-0001"' in page.text
    assert "<b>1</b> <span>rows · 6 columns</span>" in page.text
    assert blank.status_code == 400


def test_database_report_generation_failure_does_not_record_success_audit(monkeypatch, tmp_path):
    db_path = tmp_path / "web-database-report-failure.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=1)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).one()
        policy.expiration_date = business_time.today() + timedelta(days=1)
        uow.commit()

    def fail_render(*args, **kwargs):
        raise RuntimeError("injected report renderer failure")

    monkeypatch.setattr(
        "core.application.database_reports.DatabaseReportService.render_expiring_policies_file",
        fail_render,
    )
    with TestClient(
        create_app(_settings(), rate_limiter=MemoryRateLimiter()),
        raise_server_exceptions=False,
    ) as client:
        client.cookies.set("coi_session", session.raw_token)
        failed = client.post(
            "/database/reports/expiring-policies/csv",
            data={"_csrf": session.csrf_token, "days": "30"},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert failed.status_code == 500
    assert failed.text == "Internal Server Error"
    assert "injected report renderer failure" not in failed.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AuditEvent).filter_by(action="database.exported").count() == 0


def test_policy_detail_reads_by_default_inside_the_database_area(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-detail.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{policy_id}")
        missing = client.get("/database/policies/999999")

    assert detail.status_code == 200
    text = detail.text
    # The Database header and tabs stay above the record; the record owns the h1.
    assert 'id="database-tabs"' in text
    assert 'href="/database/policies"  aria-current="page">Policies' in text
    assert '<p class="database-hero-title">Database</p>' in text
    assert '<h1 id="policy-hero-title">TNI-0002</h1>' in text
    assert text.count("<h1") == 1
    # Read views show stored values; no section is an open form.
    assert "Auto Liability" in text
    assert "$1,000,000" in text
    assert "Volvo VNL" in text
    assert "Taylor Morgan" in text
    assert "<form hx-boost" not in text.split('id="policy-details"')[1].split("</section>")[0]
    assert 'name="coverages.0.combined_single_limit"' not in text
    assert 'name="vehicles.0.vin"' not in text
    for section in ("details", "coverages", "vehicles", "drivers", "interests"):
        assert f'hx-get="/database/policies/{policy_id}/{section}/edit"' in text
    assert "Controlled-write migration slice" not in text
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "policy.not_found"


def test_policy_section_routes_open_editors_and_read_views(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-sections.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    htmx = {"HX-Request": "true", "HX-Target": "policy-vehicles"}
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(f"/database/policies/{policy_id}/vehicles/edit", headers=htmx)
        read = client.get(f"/database/policies/{policy_id}/vehicles", headers=htmx)
        page_editor = client.get(f"/database/policies/{policy_id}/vehicles/edit")
        page_read = client.get(f"/database/policies/{policy_id}/vehicles", follow_redirects=False)
        missing = client.get("/database/policies/999999/drivers/edit", headers=htmx)

    assert editor.status_code == 200
    assert editor.text.lstrip().startswith('<section id="policy-vehicles"')
    assert "data-editing" in editor.text
    assert f'hx-post="/database/policies/{policy_id}/vehicles"' in editor.text
    assert '<input type="hidden" name="version" value="1">' in editor.text
    assert f'name="_csrf" value="{session.csrf_token}"' in editor.text
    assert 'name="vehicles.0.vin"' in editor.text
    assert "data-dirty-leave" in editor.text
    assert "data-section-draft" not in editor.text
    assert f'hx-get="/database/policies/{policy_id}/vehicles"' in editor.text
    assert read.status_code == 200
    assert read.text.lstrip().startswith("{%") is False
    assert 'id="policy-vehicles"' in read.text and "data-editing" not in read.text
    # Without HTMX the editor opens inside the full page, and a read link returns to it.
    assert page_editor.status_code == 200
    assert 'id="database-tabs"' in page_editor.text
    assert 'name="vehicles.0.vin"' in page_editor.text
    assert 'id="policy-cancellation"' in page_editor.text
    assert page_read.status_code == 303
    assert page_read.headers["location"] == f"/database/policies/{policy_id}#policy-vehicles"
    assert missing.status_code == 404


def _policy_detail_dto():
    from datetime import date

    from core.application.dto.policies import PolicyDetail

    return PolicyDetail(
        id=7,
        version=1,
        policy_number="TNI-0007",
        insured_name="Read Only LLC",
        business_name=None,
        carrier_name="Example Mutual",
        underwriter_name=None,
        naic_number=None,
        policy_type="commercial_auto",
        status="active",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
        premium=None,
        address="",
        coverages=(),
        vehicles=(),
        drivers=(),
    )


def test_policy_detail_hides_edit_links_without_write_access():
    from web.presenters.database import present_policy_detail
    from web.routes.database import templates

    policy = _policy_detail_dto()
    template = templates.get_template("fragments/policy_details_read.html")
    readable = template.render(detail=present_policy_detail(policy, can_edit=False))
    editable = template.render(detail=present_policy_detail(policy, can_edit=True))

    assert "data-section-edit" not in readable
    assert "data-section-edit" in editable


def test_policy_detail_back_link_returns_to_extraction_review(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-detail-review-back.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    review_back = "/policies/process/jobs/16dcd8d7-a238-41c9-aa21-2c24834ff166/review"
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        allowed = client.get(f"/database/policies/{policy_id}", params={"back": review_back})
        rejected = client.get(
            f"/database/policies/{policy_id}",
            params={"back": "https://evil.example/policies/process"},
        )

    assert allowed.status_code == 200
    assert f'<a class="back-link" href="{review_back}">' in allowed.text
    assert (
        '<span aria-hidden="true">‹ </span><span class="visually-hidden">Back to </span>Review</a>'
        in allowed.text
    )
    assert rejected.status_code == 200
    assert '<a class="back-link" href="/database/policies">' in rejected.text
    assert (
        '<span aria-hidden="true">‹ </span><span class="visually-hidden">Back to </span>Policies</a>'
        in rejected.text
    )
    assert "evil.example" not in rejected.text


def test_pinned_htmx_asset_is_served_locally(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-htmx-asset.db"))
    asset = Path("web/static/vendor/htmx/htmx-4.0.0.min.js")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/static/vendor/htmx/htmx-4.0.0.min.js")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert (
        hashlib.sha256(asset.read_bytes()).hexdigest()
        == "e484d9171a9db30a39c8f16e3d709d4137f3211c659f8e6125816635033d593f"
    )


def test_policy_detail_editor_contains_canonical_values_version_and_csrf(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get(
            f"/database/policies/{policy_id}/details/edit",
            headers={"HX-Request": "true", "HX-Target": "policy-details"},
        )

    assert response.status_code == 200
    assert '<section id="policy-details"' in response.text
    assert '<input type="hidden" name="version" value="1">' in response.text
    assert f'name="_csrf" value="{session.csrf_token}"' in response.text
    assert (
        'name="insured_name"\n            value="Fleet 2 LLC" data-original="Fleet 2 LLC"'
        in response.text
    )
    assert 'class="policy-field-input"' in response.text
    assert 'aria-label="Save details"' in response.text


@pytest.mark.parametrize("premium, amount", [("$2,500.00", "2500"), ("0", "0"), ("", None)])
def test_policy_scalar_update_is_atomic_versioned_and_audited(
    monkeypatch, tmp_path, premium, amount
):
    db_path = tmp_path / "web-policy-update.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.premium, policy.premium_amount, policy.premium_currency = "$1,000.00", "1000", "USD"
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()

    payload = {
        "_csrf": session.csrf_token,
        "version": "1",
        "insured_name": "Updated Fleet LLC",
        "business_name": "Updated Fleet DBA",
        "carrier_name": "Northstar Mutual",
        "underwriter_name": "Jordan Lee",
        "naic_number": "12345",
        "effective_date": business_time.today().isoformat(),
        "expiration_date": (business_time.today() + timedelta(days=365)).isoformat(),
        "premium": premium,
        "financial_responsibility_name": "Updated Fleet LLC",
        "insured_address": "100 Main Street",
        "insured_city": "Austin",
        "insured_state_code": "tx",
        "insured_zip": "78701",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            f"/database/policies/{policy_id}",
            data=payload,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert "Updated Fleet LLC" in response.text
    assert "Updated." in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.insured_name == "Updated Fleet LLC"
        assert policy.insured_state_code == "TX"
        assert policy.version == 2
        assert (policy.premium or "") == premium
        assert policy.premium_amount == amount
        assert policy.premium_currency == "USD"
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )
        assert (
            uow.session.query(PolicyTransaction)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 0
        )
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert "insured_name" in audit.metadata_json["changed_fields"]
        assert "Updated Fleet LLC" not in str(audit.metadata_json)
        assert (
            uow.session.query(AppEvent).filter_by(event_name="policy_manual_updated").count() == 1
        )


def test_policy_update_preserves_draft_on_validation_and_stale_conflict(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2, baseline=True)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    base = {"_csrf": session.csrf_token, "version": "1", "insured_name": "First Writer LLC"}
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        missing_csrf = client.post(
            f"/database/policies/{policy_id}", data={"version": "1", "insured_name": "Blocked"}
        )
        invalid = client.post(
            f"/database/policies/{policy_id}",
            data={
                **base,
                "insured_name": "",
                "effective_date": "2027-01-01",
                "expiration_date": "2026-01-01",
            },
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}",
            data=base,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}",
            data={**base, "insured_name": "Losing Draft LLC"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert missing_csrf.status_code == 403
    assert invalid.status_code == 422
    assert "Insured name is required." in invalid.text
    assert "Expiration must not be before the effective date." in invalid.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Draft LLC" in stale.text
    assert "This policy changed after you opened it." in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.insured_name == "First Writer LLC"
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )


def test_vehicle_collection_editor_replaces_vehicles_without_clearing_other_collections(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "web-vehicle-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.coverages[0].vehicle = policy.vehicles[0]
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()

    form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "vehicles_present": "1",
        "vehicles.0.year": "2025",
        "vehicles.0.make": "Volvo",
        "vehicles.0.model": "VNL 860",
        "vehicles.0.vin": "4v4nc9eh0rn000001",
        "vehicles.0.gvw": "80,000 lbs",
        "vehicles.0.type": "Tractor",
        "vehicles.0.chassis": "Sleeper",
        "vehicles.0.body": "Truck tractor",
        "vehicles.4.year": "2024",
        "vehicles.4.make": "Great Dane",
        "vehicles.4.model": "Everest",
        "vehicles.4.vin": "INVALID-VIN",
        "vehicles.4.gvw": "65000",
        "vehicles.4.type": "Trailer",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(
            f"/database/policies/{policy_id}/vehicles/edit",
            headers={"HX-Request": "true"},
        )
        response = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert editor.status_code == 200
    assert 'name="vehicles.0.gvw"' in editor.text
    assert response.status_code == 200
    assert "VOLVO" in response.text and "GREAT DANE" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert len(policy.vehicles) == 2
        assert len(policy.drivers) == 1
        assert len(policy.coverages) == 1
        assert policy.vehicles[0].gvw == 80000
        assert {vehicle.vin for vehicle in policy.vehicles} == {"4V4NC9EH0RN000001", "INVALID-VIN"}
        assert policy.coverages[0].vehicle is not None
        assert policy.coverages[0].vehicle.vin == "4V4NC9EH0RN000001"
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert audit.metadata_json["changed_fields"] == ["vehicles"]


def test_vehicle_editor_preserves_invalid_and_stale_drafts(monkeypatch, tmp_path):
    db_path = tmp_path / "web-vehicle-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2, baseline=True)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    invalid_form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "vehicles_present": "1",
        "vehicles.7.year": "not-a-year",
        "vehicles.7.make": "Draft Make",
        "vehicles.7.gvw": "too-heavy-999999",
    }
    winner = {
        "_csrf": session.csrf_token,
        "version": "1",
        "vehicles_present": "1",
        "vehicles.0.year": "2025",
        "vehicles.0.make": "Winner Truck",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data=invalid_form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/vehicles",
            data={**winner, "vehicles.0.make": "Losing Draft Truck"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid.status_code == 422
    assert "not-a-year" in invalid.text
    assert "Draft Make" in invalid.text
    assert "Enter a valid model year." in invalid.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Draft Truck" in stale.text
    assert "vehicle draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [vehicle.make for vehicle in policy.vehicles] == ["WINNER TRUCK"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )


def test_driver_collection_editor_updates_drivers_without_clearing_other_collections(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "web-driver-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3, baseline=True)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "drivers_present": "1",
        "drivers.0.full_name": "Taylor Morgan Updated",
        "drivers.0.license_number": "TX-100",
        "drivers.1.full_name": "Excluded Driver",
        "drivers.1.license_number": "TX-200",
        "drivers.1.is_excluded": "1",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(
            f"/database/policies/{policy_id}/drivers/edit",
            headers={"HX-Request": "true"},
        )
        response = client.post(
            f"/database/policies/{policy_id}/drivers",
            data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert editor.status_code == 200
    assert 'name="drivers.0.full_name"' in editor.text
    assert response.status_code == 200
    assert "Taylor Morgan Updated" in response.text
    assert '<span class="status-badge status-canceled">Excluded</span>' in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert [driver.full_name for driver in policy.drivers] == [
            "Taylor Morgan Updated",
            "Excluded Driver",
        ]
        from core.coi_payload import COIService

        _, description = COIService.prepare_coi_data(policy)
        assert "Driver List: Taylor Morgan Updated, Excluded Driver" in description
        assert len(policy.vehicles) == 1
        assert len(policy.coverages) == 1
        excluded = next(
            driver for driver in policy.drivers if driver.full_name == "Excluded Driver"
        )
        assert excluded.is_excluded is True
        assert excluded.license_number == "TX-200"
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )


def test_driver_editor_preserves_validation_and_stale_drafts(monkeypatch, tmp_path):
    db_path = tmp_path / "web-driver-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2, baseline=True)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    invalid_form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "drivers_present": "1",
        "drivers.5.full_name": "",
        "drivers.5.license_number": "DRAFT-LICENSE",
    }
    winner = {
        "_csrf": session.csrf_token,
        "version": "1",
        "drivers_present": "1",
        "drivers.0.full_name": "Winner Driver",
        "drivers.0.license_number": "WIN-1",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid = client.post(
            f"/database/policies/{policy_id}/drivers",
            data=invalid_form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/drivers",
            data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/drivers",
            data={**winner, "drivers.0.full_name": "Losing Driver Draft"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid.status_code == 422
    assert "DRAFT-LICENSE" in invalid.text
    assert "Full name is required" in invalid.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Driver Draft" in stale.text
    assert "driver draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [driver.full_name for driver in policy.drivers] == ["Winner Driver"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )


def _rendered_form_fields(html: str) -> list[tuple[str, str]]:
    """The fields a browser would submit from the first form, as rendered."""
    from html.parser import HTMLParser

    class Collector(HTMLParser):
        def __init__(self):
            super().__init__()
            self.fields: list[tuple[str, str]] = []
            self.select: str | None = None
            self.options: list[tuple[str, bool]] = []
            self.in_template = 0

        def handle_starttag(self, tag, attrs):
            attributes = dict(attrs)
            if tag == "template":
                self.in_template += 1
            if self.in_template or not attributes.get("name"):
                if tag == "option" and self.select is not None and not self.in_template:
                    self.options.append((attributes.get("value", ""), "selected" in attributes))
                return
            if tag == "input":
                if attributes.get("type") == "checkbox" and "checked" not in attributes:
                    return
                self.fields.append((attributes["name"], attributes.get("value", "")))
            elif tag == "select":
                self.select, self.options = attributes["name"], []

        def handle_endtag(self, tag):
            if tag == "template":
                self.in_template -= 1
            if tag == "select" and self.select is not None:
                chosen = next((value for value, on in self.options if on), None)
                self.fields.append(
                    (self.select, chosen if chosen is not None else self.options[0][0])
                )
                self.select = None

    collector = Collector()
    collector.feed(html)
    return collector.fields


@pytest.mark.parametrize("section", ["coverages", "vehicles", "drivers", "interests"])
def test_untouched_table_editor_save_is_a_no_op(monkeypatch, tmp_path, section):
    db_path = tmp_path / f"web-{section}-noop.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.coverages[0].coverage_code = "AUTO_LIAB_CSL"
        policy.coverages[0].family = "auto_liability"
        policy.coverages[0].type = "Auto Liability - Combined Single Limit - Automobile Liability"
        policy.coverages[0].deductible = 0
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()

    headers = {"HX-Request": "true", "X-CSRF-Token": session.csrf_token}

    def save_as_rendered(client):
        editor = client.get(f"/database/policies/{policy_id}/{section}/edit", headers=headers)
        assert editor.status_code == 200
        fields = _rendered_form_fields(editor.text)
        saved = client.post(
            f"/database/policies/{policy_id}/{section}",
            content=urlencode(fields),
            headers={**headers, "Content-Type": "application/x-www-form-urlencoded"},
        )
        assert saved.status_code == 200, saved.text
        return editor, fields, saved

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        # The first save may normalize legacy seed values (e.g. "Volvo" to "VOLVO").
        save_as_rendered(client)
        with UnitOfWork(engine) as uow:
            version = uow.session.get(Policy, policy_id).version
        editor, fields, saved = save_as_rendered(client)

    if section == "coverages":
        # Amounts read like the table, and a stored $0 is kept rather than blanked.
        assert ("coverages.0.combined_single_limit", "$1,000,000") in fields
        assert ("coverages.0.deductible", "$0") in fields
        assert "data-limit-shapes='" in editor.text
    assert "No changes detected." in saved.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == version
        assert policy.coverages[0].deductible == 0


def test_coverage_editor_limit_cell_follows_the_stored_limit_or_the_type():
    from web.presenters.database import _coverage_editor_row, coverage_limit_shape

    assert coverage_limit_shape("AUTO_LIAB_BI") == ("per_person", "per_accident")
    assert coverage_limit_shape("AUTO_LIAB_CSL") == ("combined_single_limit",)
    assert coverage_limit_shape("COMP") == ("limit_descriptor",)
    assert coverage_limit_shape("GL_AGGREGATE") == ("aggregate",)
    assert coverage_limit_shape("unknown") == ("combined_single_limit",)

    split = _coverage_editor_row(
        0,
        {"coverage_code": "AUTO_LIAB_BI", "per_person": "$100,000", "per_accident": "$300,000"},
        {},
    )
    assert split.limit_fields == ("per_person", "per_accident")
    assert "per_person" not in split.more_fields and "vehicle_vin" in split.more_fields
    # A value stored somewhere the type does not expect still shows in the cell.
    stored = _coverage_editor_row(0, {"coverage_code": "HIRED_AUTO", "per_occurrence": "$1"}, {})
    assert stored.limit_fields == ("per_occurrence",)
    extra = _coverage_editor_row(
        0,
        {"coverage_code": "NTL", "per_occurrence": "$1", "aggregate": "$2", "vehicle_vin": "1ABC"},
        {"aggregate": "Enter one non-negative monetary amount."},
    )
    assert extra.more_hint == "Aggregate"
    assert extra.vehicle_hint == "VIN …1ABC"
    # An error on a field behind More opens it.
    assert extra.more_open is True


@pytest.mark.parametrize("choose_vehicle", [True, False])
def test_coverage_collection_editor_persists_canonical_rows_and_vehicle_links(
    monkeypatch, tmp_path, choose_vehicle
):
    db_path = tmp_path / "web-coverage-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.coverages[0].coverage_code = "AUTO_LIAB_CSL"
        policy.coverages[0].family = "auto_liability"
        policy.coverages[0].type = "Auto Liability - Combined Single Limit - Automobile Liability"
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()

    vin = "4V4NC9EH0RN000001"
    form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "coverages_present": "1",
        "coverages.0.coverage_code": "AUTO_LIAB_CSL",
        "coverages.0.vehicle_vin": "",
        "coverages.0.combined_single_limit": "$1m",
        "coverages.0.limit_descriptor": "Primary auto liability",
        "coverages.1.coverage_code": "COMP",
        "coverages.1.vehicle_vin": vin if choose_vehicle else "",
        "coverages.1.deductible": "1,000",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        editor = client.get(
            f"/database/policies/{policy_id}/coverages/edit",
            headers={"HX-Request": "true"},
        )
        response = client.post(
            f"/database/policies/{policy_id}/coverages",
            data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert editor.status_code == 200
    assert 'name="coverages.0.coverage_code"' in editor.text
    assert vin in editor.text
    assert response.status_code == 200
    assert "Auto Liability - Combined Single Limit" in response.text
    assert "Comprehensive / OTC" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert len(policy.coverages) == 2
        assert len(policy.vehicles) == 1 and len(policy.drivers) == 1
        liability = next(row for row in policy.coverages if row.coverage_code == "AUTO_LIAB_CSL")
        comp = next(row for row in policy.coverages if row.coverage_code == "COMP")
        assert liability.combined_single_limit == 1_000_000
        assert liability.family == "auto_liability"
        assert liability.vehicle is None
        assert comp.deductible == 1000
        assert comp.vehicle is not None and comp.vehicle.vin == vin
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert "coverages" in audit.metadata_json["changed_fields"]


def test_coverage_editor_rejects_invalid_limits_and_preserves_stale_draft(monkeypatch, tmp_path):
    db_path = tmp_path / "web-coverage-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.coverages[0].coverage_code = "AUTO_LIAB_CSL"
        policy.coverages[0].family = "auto_liability"
        policy.coverages[0].type = "Auto Liability - Combined Single Limit - Automobile Liability"
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()

    invalid = {
        "_csrf": session.csrf_token,
        "version": "1",
        "coverages_present": "1",
        "coverages.4.coverage_code": "AUTO_LIAB_CSL",
        "coverages.4.per_person": "500/1000",
        "coverages.4.limit_descriptor": "DRAFT-DESCRIPTOR",
    }
    winner = {
        "_csrf": session.csrf_token,
        "version": "1",
        "coverages_present": "1",
        "coverages.0.coverage_code": "GL_OCCURRENCE",
        "coverages.0.per_occurrence": "1000000",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid_response = client.post(
            f"/database/policies/{policy_id}/coverages",
            data=invalid,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/coverages",
            data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/coverages",
            data={**winner, "coverages.0.limit_descriptor": "LOSING-COVERAGE-DRAFT"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid_response.status_code == 422
    assert "DRAFT-DESCRIPTOR" in invalid_response.text
    assert "one non-negative monetary amount" in invalid_response.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "LOSING-COVERAGE-DRAFT" in stale.text
    assert "coverage draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [coverage.coverage_code for coverage in policy.coverages] == ["GL_OCCURRENCE"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )


def test_interest_collection_editor_updates_interests_without_clearing_other_data(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "web-interest-edit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.additional_interests.append(
            AdditionalInterest(name="Old Bank", address="1 Old St", interest_type="Loss Payee")
        )
        uow.session.flush()
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()

    form = {
        "_csrf": session.csrf_token,
        "version": "1",
        "interests_present": "1",
        "interests.0.name": "New Bank LLC",
        "interests.0.address": "100 Main St",
        "interests.0.interest_type": "Loss Payee",
        "interests.1.name": "Certificate Holder LLC",
        "interests.1.address": "200 Oak Ave",
        "interests.1.interest_type": "Certificate Holder",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{policy_id}")
        editor = client.get(
            f"/database/policies/{policy_id}/interests/edit", headers={"HX-Request": "true"}
        )
        response = client.post(
            f"/database/policies/{policy_id}/interests",
            data=form,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert detail.status_code == 200
    assert 'id="policy-interests"' in detail.text
    assert "Additional interests" in detail.text
    assert editor.status_code == 200
    assert 'name="interests.0.name"' in editor.text
    assert response.status_code == 200
    assert "New Bank LLC" in response.text and "Certificate Holder LLC" in response.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert policy.version == 2
        assert len(policy.additional_interests) == 2
        assert len(policy.vehicles) == len(policy.drivers) == len(policy.coverages) == 1
        assert {row.interest_type for row in policy.additional_interests} == {
            "Loss Payee",
            "Certificate Holder",
        }
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )
        audit = uow.session.query(AuditEvent).filter_by(action="policy.manual_updated").one()
        assert "additional_interests" in audit.metadata_json["changed_fields"]


def test_interest_editor_preserves_invalid_and_stale_drafts(monkeypatch, tmp_path):
    db_path = tmp_path / "web-interest-conflict.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2, baseline=True)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)

    invalid = {
        "_csrf": session.csrf_token,
        "version": "1",
        "interests_present": "1",
        "interests.3.name": "",
        "interests.3.address": "DRAFT ADDRESS",
        "interests.3.interest_type": "Loss Payee",
    }
    winner = {
        "_csrf": session.csrf_token,
        "version": "1",
        "interests_present": "1",
        "interests.0.name": "Winner Interest",
        "interests.0.address": "Winner Address",
        "interests.0.interest_type": "Additional Insured",
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        invalid_response = client.post(
            f"/database/policies/{policy_id}/interests",
            data=invalid,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        first = client.post(
            f"/database/policies/{policy_id}/interests",
            data=winner,
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        stale = client.post(
            f"/database/policies/{policy_id}/interests",
            data={**winner, "interests.0.name": "Losing Interest Draft"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert invalid_response.status_code == 422
    assert "DRAFT ADDRESS" in invalid_response.text
    assert "Name is required" in invalid_response.text
    assert first.status_code == 200
    assert stale.status_code == 409
    assert "Losing Interest Draft" in stale.text
    assert "additional-interest draft was preserved" in stale.text
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        assert [row.name for row in policy.additional_interests] == ["Winner Interest"]
        assert policy.version == 2
        assert uow.session.query(PolicyHistory).filter_by(policy_id=policy_id).count() == 0
        assert (
            uow.session.query(PolicyRevision)
            .filter_by(policy_term_id=policy.policy_term_id)
            .count()
            == 2
        )


def test_policy_deletion_requires_exact_confirmation_and_reports_impact(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-delete.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        impact = client.get(
            f"/database/policies/{policy_id}/delete", headers={"HX-Request": "true"}
        )
        wrong = client.post(
            f"/database/policies/{policy_id}/delete",
            data={"_csrf": session.csrf_token, "version": "1", "confirmation": "wrong"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        wrong_full = client.post(
            f"/database/policies/{policy_id}/delete",
            data={"_csrf": session.csrf_token, "version": "1", "confirmation": "wrong"},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        success = client.post(
            f"/database/policies/{policy_id}/delete",
            data={"_csrf": session.csrf_token, "version": "1", "confirmation": "TNI-0002"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )
        result_page = client.get(success.headers["hx-redirect"])

    assert impact.status_code == 200
    assert "Delete TNI-0002" in impact.text
    assert "Vehicles" in impact.text and "History entries" in impact.text
    assert "operational records will be retained and detached" in impact.text
    assert wrong.status_code == 422
    assert "Type the policy number exactly" in wrong.text
    assert wrong_full.status_code == 422
    assert "<html" in wrong_full.text and "Application navigation" in wrong_full.text
    assert success.status_code == 204
    assert success.headers["hx-redirect"] == "/database/policies?deleted=TNI-0002&cleanup=none"
    assert "Policy TNI-0002 was deleted." in result_page.text
    with UnitOfWork(engine) as uow:
        assert uow.session.get(Policy, policy_id) is None
        assert uow.session.query(AuditEvent).filter_by(action="policy.deleted").count() == 1
        assert uow.session.query(AppEvent).filter_by(event_name="policy_deleted").count() == 1


def test_policy_deletion_rejects_stale_version(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-delete-stale.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0002").one()
        policy_id = int(policy.id)
        policy.version = 2
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        stale = client.post(
            f"/database/policies/{policy_id}/delete",
            data={"_csrf": session.csrf_token, "version": "1", "confirmation": "TNI-0002"},
            headers={"HX-Request": "true", "X-CSRF-Token": session.csrf_token},
        )

    assert stale.status_code == 409
    assert "changed after deletion was opened" in stale.text
    with UnitOfWork(engine) as uow:
        assert uow.session.get(Policy, policy_id) is not None
        assert uow.session.query(AuditEvent).filter_by(action="policy.deleted").count() == 0


def test_policy_history_is_paginated_safe_and_htmx_addressable(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-history.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)
        now = datetime.utcnow()
        for index in range(12):
            uow.session.add(
                PolicyHistory(
                    policy_id=policy_id,
                    timestamp=now - timedelta(minutes=index),
                    source="Manual_Edit",
                    event_type="MANUAL_EDIT",
                    policy_version=index + 1,
                    changes=[
                        {
                            "field": "insured_name",
                            "old_value": "<script>alert(1)</script>"
                            if index == 0
                            else f"old-{index}",
                            "new_value": {"value": "x" * 1100} if index == 0 else f"new-{index}",
                        }
                    ],
                )
            )
        uow.commit()
        history_ids = [
            int(row.id)
            for row in uow.session.query(PolicyHistory)
            .filter_by(policy_id=policy_id)
            .order_by(PolicyHistory.timestamp.desc(), PolicyHistory.id.desc())
            .all()
        ]
        selected_history_id = history_ids[1]
        selected_entry_key = f"legacy:{selected_history_id}"

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{policy_id}")
        history_page = client.get(f"/database/policies/{policy_id}/history")
        fragment = client.get(
            f"/database/policies/{policy_id}/history?page=2",
            headers={"HX-Request": "true"},
        )
        selected = client.get(
            f"/database/policies/{policy_id}/history?entry={selected_entry_key}",
        )
        selected_fragment = client.get(
            f"/database/policies/{policy_id}/history?entry={selected_entry_key}",
            headers={
                "HX-Request": "true",
                "HX-Target": "policy-history-detail",
            },
        )
        invalid_selection = client.get(
            f"/database/policies/{policy_id}/history?entry=999999999",
        )
        missing = client.get("/database/policies/999999/history")

    assert (
        detail.status_code
        == history_page.status_code
        == fragment.status_code
        == selected.status_code
        == selected_fragment.status_code
        == 200
    )
    assert f'href="/database/policies/{policy_id}/history"' in detail.text
    assert "View history" in detail.text
    assert '<section id="policy-history"' not in detail.text
    assert "Policy history" in history_page.text
    assert "History version 1" in history_page.text
    assert "MANUAL EDIT" in history_page.text
    assert 'class="history-timeline"' in history_page.text
    assert 'class="history-timeline-item is-selected"' in history_page.text
    assert 'id="policy-history-detail"' in history_page.text
    assert 'hx-target="#policy-history-detail"' in history_page.text
    assert "history-value-minimal" in history_page.text
    assert "history-cell" in history_page.text
    assert "history-value-raw" not in history_page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in history_page.text
    assert "<script>alert(1)</script>" not in history_page.text
    assert "…" in history_page.text
    assert "<html" in history_page.text
    assert '<section id="policy-history"' in fragment.text
    assert "Page 2 of 2" in fragment.text
    assert "History version 11" in fragment.text
    assert "<html" not in fragment.text
    assert 'hx-target="#policy-history"' in fragment.text
    assert f"entry={selected_entry_key}" in selected.text
    assert 'aria-current="true"' in selected.text
    assert "<html" not in selected_fragment.text
    assert '<article id="policy-history-detail"' in selected_fragment.text
    assert 'id="policy-history-timeline"' in selected_fragment.text
    assert 'hx-swap-oob="outerHTML"' in selected_fragment.text
    assert "History version 2" in selected_fragment.text
    assert 'class="history-timeline-item is-selected"' in invalid_selection.text
    assert "History version 1" in invalid_selection.text
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "policy.not_found"


def test_policy_history_formats_collections_and_hides_extraction_extras(monkeypatch, tmp_path):
    db_path = tmp_path / "web-policy-history-readable.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    vehicle_before = [
        [
            "w1y4edhy2mt064741",
            "2021",
            "mercedes-benz",
            "sprinter",
            "",
            "straight truck",
            "cab chassis",
            "",
        ]
    ]
    vehicle_after = [
        [
            "w1y4edhy2mt064741",
            "2021",
            "mercedes-benz",
            "sprinter",
            "290011000040824536",
            "straight truck",
            "cab chassis",
            "",
        ]
    ]
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)
        uow.session.add(
            PolicyHistory(
                policy_id=policy_id,
                timestamp=datetime.utcnow(),
                source="AI_Extraction",
                event_type="AI_RE_EXTRACTION",
                policy_version=1,
                changes=[
                    {
                        "field": "vehicles",
                        "old_value": vehicle_before,
                        "new_value": vehicle_after,
                    },
                    {
                        "field": "extraction_extras",
                        "old_value": {"audits": {"reason": "missing premium or vehicle count"}},
                        "new_value": {"audits": {"reason": "ok"}},
                    },
                ],
            )
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        history = client.get(f"/database/policies/{policy_id}/history")

    assert history.status_code == 200
    assert "Vehicles" in history.text
    assert "VIN:064741" in history.text
    assert "w1y4edhy2mt064741" in history.text
    assert "GVW 290011000040824536" in history.text
    assert "history-change-raw-only" in history.text
    assert "Extraction Extras" in history.text
    # Raw audit reason is no longer rendered — minimal shows metadata count
    assert "1 metadata fields" in history.text


def test_coi_interest_history_title_and_diff_only_rows(monkeypatch, tmp_path):
    db_path = tmp_path / "web-coi-interest-history.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    existing = ("Existing Bank", "1 Bank Way", "Loss Payee")
    added = ("4u logistics llc", "9235 sw 8th st", "additional insured")
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)
        uow.session.add(
            PolicyHistory(
                policy_id=policy_id,
                timestamp=datetime.utcnow(),
                source="COI_Generation",
                event_type="COI_INTEREST_ADDED",
                policy_version=2,
                changes=[
                    {
                        "field": "additional_interests",
                        "old_value": [existing],
                        "new_value": [existing, added],
                    },
                    {
                        "field": "cargo_limit",
                        "old_value": "$100,000",
                        "new_value": "—",
                    },
                    {
                        "field": "premium",
                        "old_value": "$100.00",
                        "new_value": "$100.00",
                    },
                ],
            )
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        history = client.get(f"/database/policies/{policy_id}/history")

    assert history.status_code == 200
    assert "ADDITIONAL INTEREST ADDED" in history.text
    assert "Coi Interest Added" not in history.text
    assert "4U Logistics LLC" in history.text
    assert "Cargo Limit" not in history.text
    assert "$100,000" not in history.text
    # Minimal view shows only the added interest, not the unchanged existing one.
    assert (
        '<span class="history-value-minimal">—</span>' in history.text
        or '<span class="history-value-minimal">—</span>' in history.text
    )
    minimal_chunks = history.text.split('class="history-value-minimal">')[1:]
    minimal_values = [chunk.split("</span>", 1)[0] for chunk in minimal_chunks]
    assert "—" in minimal_values
    assert any("4U Logistics LLC" in value for value in minimal_values)
    assert not any("Existing Bank" in value for value in minimal_values)


def test_bitrix_premium_history_is_compact_but_inspectable(monkeypatch, tmp_path):
    db_path = tmp_path / "web-bitrix-history.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=2)
    with UnitOfWork(engine) as uow:
        policy_id = int(uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().id)
        uow.session.add(
            PolicyHistory(
                policy_id=policy_id,
                timestamp=datetime.utcnow(),
                source="Bitrix_Premium_Import",
                event_type="BITRIX_PREMIUM_IMPORT",
                policy_version=2,
                changes=[
                    {"field": "premium", "old_value": "$100.00", "new_value": "$125.00"},
                    {"field": "premium_amount", "old_value": "100", "new_value": "125"},
                    {"field": "premium_currency", "old_value": "USD", "new_value": "USD"},
                    {"field": "premium_source", "old_value": None, "new_value": "bitrix"},
                ],
            )
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        detail = client.get(f"/database/policies/{policy_id}")
        history = client.get(f"/database/policies/{policy_id}/history")

    assert detail.status_code == 200
    assert "View history" in detail.text
    assert '<section id="policy-history"' not in detail.text
    assert history.status_code == 200
    assert "Bitrix Premium synchronized" in history.text
    assert "Premium data synchronized successfully." in history.text
    assert "View 3 premium field changes" in history.text
    assert "<details>" in history.text
    assert "Premium Amount" in history.text
    assert "Bitrix Premium Import" not in history.text


def test_database_alias_redirects_to_canonical_policy_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-database-alias.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/database", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/database/policies"


def test_customer_identity_posts_keep_the_list_sort(monkeypatch, tmp_path):
    db_path = tmp_path / "web-customer-identity-sort.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=1)
    customer_id = _seed_identity_customer(engine)
    headers = {"X-CSRF-Token": session.csrf_token}
    list_state = "?query=Active&filter=all&sort=policies_desc&page=2"

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        stale_name = client.post(
            f"/database/customers/{customer_id}/personal-name{list_state}",
            data={"_csrf": session.csrf_token, "version": "99", "full_name": "Stale Name"},
            headers=headers,
        )
        stale_entity = client.post(
            f"/database/customers/{customer_id}/entities{list_state}",
            data={
                "_csrf": session.csrf_token,
                "version": "99",
                "entity_name": "Stale Co",
                "entity_type": "dba",
            },
            headers=headers,
        )

    back = (
        'href="/database/customers?query=Active&amp;filter=all&amp;sort=policies_desc&amp;page=2"'
    )
    assert stale_name.status_code == 409
    assert back in stale_name.text
    assert stale_entity.status_code == 409
    assert back in stale_entity.text


def test_report_job_plain_posts_return_to_the_originating_builder(monkeypatch, tmp_path):
    engine, session, app = _report_job_app(tmp_path, monkeypatch, "web-report-job-return")
    headers = {"X-CSRF-Token": session.csrf_token}
    from core.platform.runtime import AppRuntime

    with TestClient(app) as client:
        client.cookies.set("coi_session", session.raw_token)
        expiring = client.post(
            "/database/reports/expiring-policies/csv/jobs",
            data={"_csrf": session.csrf_token, "days": "60", "idempotency_key": "ret-1"},
            headers=headers,
            follow_redirects=False,
        )
        search = client.post(
            "/database/reports/search-results/csv/jobs",
            data={
                "_csrf": session.csrf_token,
                "search_term": "TNI-0001",
                "idempotency_key": "ret-2",
            },
            headers=headers,
            follow_redirects=False,
        )
        original_dispatch = AppRuntime.dispatch_job
        monkeypatch.setattr(AppRuntime, "dispatch_job", lambda self, job_uuid: False)
        client.post(
            "/database/reports/customer-directory/csv/jobs",
            data={"_csrf": session.csrf_token, "idempotency_key": "ret-3"},
            headers={**headers, "HX-Request": "true"},
        )
        job_uuid = _latest_job_uuid(engine)
        cancelled = client.post(
            f"/database/report-jobs/{job_uuid}/cancel",
            data={"_csrf": session.csrf_token},
            headers=headers,
            follow_redirects=False,
        )
        monkeypatch.setattr(AppRuntime, "dispatch_job", original_dispatch)
        retried = client.post(
            f"/database/report-jobs/{job_uuid}/retry",
            data={"_csrf": session.csrf_token},
            headers=headers,
            follow_redirects=False,
        )

    assert expiring.status_code == 303
    assert expiring.headers["location"] == "/database/reports?report=expiring&days=60"
    assert search.headers["location"] == "/database/reports?report=search&q=TNI-0001"
    assert cancelled.status_code == 303
    assert cancelled.headers["location"] == "/database/reports?report=customers"
    assert retried.status_code == 303
    assert retried.headers["location"] == "/database/reports?report=customers"


def test_selected_policy_export_rejects_stale_selection_and_oversized_payload(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "web-database-export-guards.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    with UnitOfWork(engine) as uow:
        ids = [policy.id for policy in uow.session.query(Policy).order_by(Policy.id).all()]
    headers = {"X-CSRF-Token": session.csrf_token}
    byte_limited = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        report_sync_byte_limit=1,
    )

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        stale = client.post(
            "/database/policies/export",
            data={"_csrf": session.csrf_token, "policy_id": [ids[0], 999999]},
            headers=headers,
        )
    with TestClient(create_app(byte_limited, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        oversized = client.post(
            "/database/policies/export",
            data={"_csrf": session.csrf_token, "policy_id": ids[:2]},
            headers=headers,
        )

    assert stale.status_code == 400
    assert "no longer exist" in stale.text
    assert oversized.status_code == 413
    assert "synchronous payload limit" in oversized.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AuditEvent).filter_by(action="database.exported").count() == 0


def _admin_session(engine):
    with UnitOfWork(engine) as uow:
        admin = AppUser(email="admin@example.com", role="admin", status="approved")
        uow.session.add(admin)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(admin.id))
        uow.commit()
        return created


def test_policy_detail_shows_the_servicing_contact_card(monkeypatch, tmp_path):
    db_path = tmp_path / "servicing-card.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=4)
    with UnitOfWork(engine) as uow:
        policies = uow.session.query(Policy).order_by(Policy.id).all()
        with_points, legacy_only, unassigned = (int(p.id) for p in policies[1:4])
        person = Party(
            tenant_id=1,
            party_type="person",
            legal_name="Dana Reyes",
            display_name="Dana Reyes",
            status="active",
        )
        imported = Customer(full_name="Dana Reyes", party=person)
        legacy = Customer(
            full_name="Legacy Contact",
            primary_email="legacy@fleet.example",
            primary_phone="555-000-1111",
        )
        uow.session.add_all([imported, legacy])
        uow.session.flush()
        PartyContactService(uow.session).sync_source_points(
            tenant_id=1,
            party_id=person.id,
            source="bitrix",
            points=contact_point_inputs(
                [("555-201-7788", "WORK"), ("555-201-0000", "MOBILE")],
                [("dana@fleet.example", "WORK")],
            ),
            seen_at=datetime(2026, 9, 29),
            complete=True,
        )
        uow.session.get(Policy, with_points).customer_id = imported.id
        uow.session.get(Policy, legacy_only).customer_id = legacy.id
        imported_id = int(imported.id)
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        points_page = client.get(f"/database/policies/{with_points}")
        legacy_page = client.get(f"/database/policies/{legacy_only}")
        empty_page = client.get(f"/database/policies/{unassigned}")
        customer_page = client.get(f"/database/customers/{imported_id}")

    assert points_page.status_code == 200
    assert "Servicing contact" in points_page.text
    assert f'href="/database/customers/{imported_id}"' in points_page.text
    assert 'href="tel:5552017788"' in points_page.text
    assert 'href="mailto:dana@fleet.example"' in points_page.text
    assert "Phone (Mobile)" in points_page.text
    assert "from Bitrix" in points_page.text
    assert "555-000-1111" in legacy_page.text
    assert "legacy@fleet.example" in legacy_page.text
    assert "No servicing contact." in empty_page.text
    assert f'href="/database/needs-customer-assignment/{unassigned}"' in empty_page.text
    assert customer_page.status_code == 200
    assert "555-201-7788" in customer_page.text
    assert "dana@fleet.example" in customer_page.text


def test_assignment_queue_says_why_each_policy_is_there(monkeypatch, tmp_path):
    db_path = tmp_path / "queue-reasons.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    operator = _seed(engine, count=3)
    admin = _admin_session(engine)
    with UnitOfWork(engine) as uow:
        uow.session.query(Policy).filter_by(policy_number="TNI-0002").one().bitrix_deal_id = "101"
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", operator.raw_token)
        operator_page = client.get("/database/needs-customer-assignment")
        client.cookies.set("coi_session", admin.raw_token)
        admin_page = client.get("/database/needs-customer-assignment")

    for page in (operator_page, admin_page):
        assert page.status_code == 200
        assert "Why it&#39;s here" in page.text or "Why it's here" in page.text
        assert "Bitrix contact needs review" in page.text
        assert "No Bitrix deal matched this policy number" in page.text
    assert 'href="/admin/bitrix-contacts"' not in operator_page.text.split("policy-results", 1)[1]
    assert 'href="/admin/bitrix-contacts"' in admin_page.text.split("policy-results", 1)[1]


def test_assignment_queue_searches_filters_by_reason_and_sorts(monkeypatch, tmp_path):
    db_path = tmp_path / "queue-ledger.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=4)  # TNI-0001 is expired; TNI-0002..0004 wait.
    with UnitOfWork(engine) as uow:
        uow.session.query(Policy).filter_by(policy_number="TNI-0003").one().bitrix_deal_id = "303"
        uow.commit()
    htmx = {"HX-Request": "true"}

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        everything = client.get("/database/needs-customer-assignment")
        with_deal = client.get("/database/needs-customer-assignment?reason=bitrix", headers=htmx)
        without_deal = client.get("/database/needs-customer-assignment?reason=no_deal")
        searched = client.get("/database/needs-customer-assignment?query=tni-0004", headers=htmx)
        missed = client.get("/database/needs-customer-assignment?query=nothing-like-this")
        ascending = client.get("/database/needs-customer-assignment?sort=policy_number_asc")
        unknown_reason = client.get("/database/needs-customer-assignment?reason=bogus")
        bad_sort = client.get("/database/needs-customer-assignment?sort=bogus")

    assert everything.status_code == 200
    assert 'All<span class="ledger-segment-count">3</span>' in everything.text
    assert 'Bitrix contact to review<span class="ledger-segment-count">1</span>' in everything.text
    assert 'No Bitrix deal<span class="ledger-segment-count">2</span>' in everything.text
    # Most recently updated first by default.
    assert everything.text.index("TNI-0004") < everything.text.index("TNI-0002")
    assert "TNI-0001" not in everything.text

    assert with_deal.status_code == 200
    assert "<html" not in with_deal.text.lower()
    assert "TNI-0003" in with_deal.text
    assert "TNI-0002" not in with_deal.text and "TNI-0004" not in with_deal.text
    assert 'id="assignment-ledger-controls"' in with_deal.text
    assert '<input type="hidden" name="reason" value="bitrix">' in with_deal.text
    assert "TNI-0003" not in without_deal.text
    assert "TNI-0002" in without_deal.text and "TNI-0004" in without_deal.text

    assert "TNI-0004" in searched.text and "TNI-0002" not in searched.text
    assert "No queued policies match this search" in missed.text

    assert ascending.text.index("TNI-0002") < ascending.text.index("TNI-0004")
    assert "TNI-0003" in unknown_reason.text and "TNI-0002" in unknown_reason.text
    assert bad_sort.status_code == 400


def test_assignment_groups_lead_only_the_unfiltered_queue(monkeypatch, tmp_path):
    db_path = tmp_path / "queue-groups.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=4)
    with UnitOfWork(engine) as uow:
        account = Account(
            tenant_id=1, account_type="commercial", display_name="Fleet Group", status="active"
        )
        uow.session.add(account)
        uow.session.flush()
        for number in ("TNI-0002", "TNI-0003"):
            uow.session.query(Policy).filter_by(policy_number=number).one().account_id = account.id
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        unfiltered = client.get("/database/needs-customer-assignment")
        searched = client.get("/database/needs-customer-assignment?query=TNI")
        filtered = client.get("/database/needs-customer-assignment?reason=no_deal")

    assert "Assignment groups" in unfiltered.text
    assert "Fleet Group" in unfiltered.text
    assert "Account #" in unfiltered.text
    assert "TNI-0002 · TNI-0003" in unfiltered.text or "TNI-0003 · TNI-0002" in unfiltered.text
    for page in (searched, filtered):
        assert page.status_code == 200
        assert "Assignment groups" not in page.text
        assert "TNI-0002" in page.text


def test_assignment_queue_links_keep_the_list_state(monkeypatch, tmp_path):
    db_path = tmp_path / "queue-state.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)
    queue_url = (
        "/database/needs-customer-assignment?query=Fleet&reason=no_deal&sort=insured_name_asc"
    )
    encoded = "/database/needs-customer-assignment%3Fquery%3DFleet%26reason%3Dno_deal%26sort%3Dinsured_name_asc"

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        queue = client.get(queue_url)
        detail = client.get(f"/database/needs-customer-assignment/2?back={encoded}")
        duplicate = client.get(
            "/database/needs-customer-assignment/2?back=/database/needs-customer-assignment"
            "%3Fpage%3D1%26page%3D2"
        )
        unknown_key = client.get(
            "/database/needs-customer-assignment/2?back=/database/needs-customer-assignment"
            "%3Fstatus%3Dactive"
        )
        preview = client.get(f"/database/policies/2/preview?back={encoded}")
        policies_preview = client.get("/database/policies/2/preview")

    assert queue.status_code == 200
    assert queue.text.count(f"/database/needs-customer-assignment/2?back={encoded}") == 2
    assert f"/database/policies/2/preview?back={encoded}" in queue.text
    assert detail.status_code == 200
    assert f'href="{queue_url.replace("&", "&amp;")}"' in detail.text
    assert 'href="/database/needs-customer-assignment"' in duplicate.text
    assert 'href="/database/needs-customer-assignment"' in unknown_key.text
    assert preview.status_code == 200
    assert ">Assign customer<" in preview.text
    assert (
        'href="/database/needs-customer-assignment/2?back=%2Fdatabase%2Fneeds-customer-assignment'
        "%3Fquery%3DFleet%26reason%3Dno_deal%26sort%3Dinsured_name_asc" in preview.text
    )
    assert 'href="/database/needs-customer-assignment/2"' in policies_preview.text


def test_assignment_returns_to_the_queue_as_the_operator_left_it(monkeypatch, tmp_path):
    db_path = tmp_path / "queue-return.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=27)  # TNI-0002..0027 wait: page 2 holds TNI-0027 alone.
    with UnitOfWork(engine) as uow:
        org = Party(
            tenant_id=1,
            party_type="organization",
            legal_name="Fleet 27 LLC",
            display_name="Fleet 27 LLC",
            status="active",
        )
        account = Account(
            tenant_id=1, account_type="commercial", display_name="Fleet 27 LLC", status="active"
        )
        person = Party(
            tenant_id=1,
            party_type="person",
            legal_name="Ari Galli",
            display_name="Ari Galli",
            status="active",
        )
        customer = Customer(full_name="Ari Galli", party=person)
        uow.session.add_all([org, account, person, customer])
        uow.session.flush()
        uow.session.add(
            AccountPartyRole(
                tenant_id=1, account_id=account.id, party_id=org.id, role_code="named_insured"
            )
        )
        policy = uow.session.query(Policy).filter_by(policy_number="TNI-0027").one()
        policy.account_id = account.id
        uow.commit()
        policy_id = int(policy.id)
        policy_version = int(policy.version)
        customer_id = int(customer.id)
        account_id = int(account.id)
    queue_url = "/database/needs-customer-assignment?query=TNI&sort=policy_number_asc&page=2"

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        before = client.get(queue_url)
        resolved = client.post(
            f"/database/needs-customer-assignment/{policy_id}",
            data={
                "_csrf": session.csrf_token,
                "version": str(policy_version),
                "idempotency_key": "web-assign-return",
                "customer_id": str(customer_id),
                "account_id": str(account_id),
                "back": queue_url,
            },
            headers={"X-CSRF-Token": session.csrf_token},
            follow_redirects=False,
        )
        after = client.get(resolved.headers["location"])

    assert "TNI-0027" in before.text
    assert resolved.status_code == 303
    assert resolved.headers["location"] == f"{queue_url}&assigned=1"
    # Page 2 emptied, so the queue shows its last page with the same search and sort.
    assert after.status_code == 200
    assert "Customer assigned. That policy left the queue." in after.text
    assert "Showing <strong>1–25</strong> of <strong>25</strong> waiting" in after.text
    assert after.text.index("TNI-0002") < after.text.index("TNI-0026")
    assert "TNI-0027" not in after.text
    assert 'value="TNI"' in after.text


def test_policies_filter_canceled_and_sort_by_recently_updated(monkeypatch, tmp_path):
    db_path = tmp_path / "policies-canceled-updated.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=4)  # updated_at rises with the number.
    with UnitOfWork(engine) as uow:
        uow.session.query(Policy).filter_by(
            policy_number="TNI-0003"
        ).one().policy_status = "canceled"
        uow.commit()
    params = {"group": "0"}

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        default = client.get("/database/policies", params=params)
        canceled = client.get("/database/policies", params={**params, "status": "canceled"})
        by_insured = client.get("/database/policies", params={**params, "sort": "insured_name_asc"})
        oldest = client.get("/database/policies", params={**params, "sort": "updated_asc"})
        searching = client.get("/database/policies", params={**params, "query": "TNI"})
        client.cookies.set("tni_policies_view", "sort=updated_desc&group=0")
        remembered = client.get("/database/policies")

    assert default.status_code == 200
    assert 'Canceled<span class="ledger-segment-count">1</span>' in default.text
    assert 'Inactive<span class="ledger-segment-count">2</span>' in default.text
    # Without a search the default order is most recently updated, shown on Updated.
    assert default.text.index("TNI-0004") < default.text.index("TNI-0002")
    assert 'aria-label="Sort by Updated, currently descending"' in default.text
    assert 'href="/database/policies?sort=updated_asc&amp;group=0"' in default.text
    newest_updated = business_time.eastern_date(datetime(2026, 1, 4)).strftime("%m/%d/%Y")
    assert f'<span class="ledger-muted ledger-updated">{newest_updated}</span>' in default.text

    assert "TNI-0003" in canceled.text
    assert "TNI-0002" not in canceled.text and "TNI-0004" not in canceled.text

    # From another sort, Updated first sorts newest first.
    assert 'href="/database/policies?sort=updated_desc&amp;group=0"' in by_insured.text
    assert oldest.text.index("TNI-0001") < oldest.text.index("TNI-0004")
    assert 'aria-label="Sort by Updated, currently ascending"' in oldest.text

    # While searching the default is best match, so no column reads as active.
    assert "currently descending" not in searching.text
    assert '<input type="hidden" name="sort" value="relevance">' in searching.text

    # A preference stored before relevance was the default reads as the default.
    assert '<input type="hidden" name="sort" value="relevance">' in remembered.text


def test_policies_remember_a_chosen_updated_sort_across_a_search(monkeypatch, tmp_path):
    db_path = tmp_path / "policies-remember-updated.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=3)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        chosen = client.get("/database/policies", params={"sort": "updated_desc"})
        back = client.get("/database/policies")

    assert chosen.status_code == 200
    assert "v=2" in client.cookies.get("tni_policies_view", "")
    # Coming back, the chosen sort stays and rides along into the next search.
    assert '<input type="hidden" name="sort" value="updated_desc">' in back.text


def test_assignment_queue_sorts_by_updated(monkeypatch, tmp_path):
    db_path = tmp_path / "queue-updated-sort.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    session = _seed(engine, count=4)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        default = client.get("/database/needs-customer-assignment")
        oldest = client.get("/database/needs-customer-assignment?sort=updated_asc")

    assert 'aria-label="Sort by Updated, currently descending"' in default.text
    assert default.text.index("TNI-0004") < default.text.index("TNI-0002")
    assert oldest.text.index("TNI-0002") < oldest.text.index("TNI-0004")
    assert '<input type="hidden" name="sort" value="updated_asc">' in oldest.text
