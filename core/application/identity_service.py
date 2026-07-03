"""Party/account identity service for enterprise database evolution."""

from __future__ import annotations

from dataclasses import dataclass

from core.database import (
    Account,
    AccountPartyRole,
    Customer,
    CustomerEntity,
    Party,
    PartyAlias,
    Policy,
)
from core.insured_entity import infer_entity_type_for_insured_name, is_organization_name
from core.customer_resolver import CustomerResolver

DEFAULT_TENANT_ID = 1


@dataclass
class AccountResolution:
    account_id: int
    party_id: int
    customer_id: int | None
    confidence: str
    match_reason: str


@dataclass
class AccountSummary:
    account_id: int
    display_name: str
    account_type: str
    party_type: str | None = None


class IdentityService:
    def __init__(self, session):
        self.session = session

    def sync_after_customer_link(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        customer: Customer | None,
    ) -> AccountResolution | None:
        if customer is None:
            return None
        if customer.account_id and customer.party_id:
            policy.account_id = customer.account_id
            return AccountResolution(
                account_id=customer.account_id,
                party_id=customer.party_id,
                customer_id=customer.id,
                confidence="confirmed",
                match_reason="Existing legacy identity bridge",
            )

        partial_resolution = self._resolve_partial_identity_bridge(policy, customer)
        if partial_resolution is not None:
            return partial_resolution

        policy_block = extraction_result.get("policy") or {}
        classification = extraction_result.get("classification") or {}
        insured_name = (policy.insured_name or policy_block.get("insured_name") or customer.full_name or "").strip()
        business_name = (policy.business_name or policy_block.get("business_name") or "").strip()
        policy_type = (policy.policy_type or classification.get("policy_type") or "").strip()

        party_type = self._infer_party_type(customer, insured_name, business_name, policy_type)
        account_type = "commercial" if policy_type and policy_type != "personal_auto" else "personal"
        if party_type == "organization":
            account_type = "commercial"

        display_name = insured_name or business_name or customer.full_name
        party = Party(
            tenant_id=DEFAULT_TENANT_ID,
            party_type=party_type,
            legal_name=display_name,
            display_name=display_name,
            status="active",
        )
        self.session.add(party)
        self.session.flush()

        account = Account(
            tenant_id=DEFAULT_TENANT_ID,
            account_type=account_type,
            display_name=display_name,
            status="active",
        )
        self.session.add(account)
        self.session.flush()

        self.session.add(
            AccountPartyRole(
                tenant_id=DEFAULT_TENANT_ID,
                account_id=account.id,
                party_id=party.id,
                role_code="named_insured",
                is_primary=True,
            )
        )

        self._sync_aliases_from_customer(party, customer)
        if business_name and business_name.lower() != display_name.lower():
            self.add_party_alias(party.id, business_name, "extraction_alias", source="extraction")

        customer.party_id = party.id
        customer.account_id = account.id
        policy.account_id = account.id

        return AccountResolution(
            account_id=account.id,
            party_id=party.id,
            customer_id=customer.id,
            confidence="created",
            match_reason=f"Created {account_type} account for {display_name}",
        )

    def add_party_alias(
        self,
        party_id: int,
        alias_text: str,
        alias_type: str,
        *,
        source: str = "manual",
    ) -> None:
        clean = (alias_text or "").strip()
        if not clean:
            return
        exists = (
            self.session.query(PartyAlias)
            .filter_by(party_id=party_id, alias_text=clean)
            .first()
        )
        if exists:
            return
        self.session.add(
            PartyAlias(
                tenant_id=DEFAULT_TENANT_ID,
                party_id=party_id,
                alias_type=alias_type,
                alias_text=clean,
                is_primary=False,
                source=source,
            )
        )

    def search_accounts(self, term: str | None, *, limit: int = 100) -> list[AccountSummary]:
        query = self.session.query(Account).filter(Account.status == "active")
        if term and term.strip():
            token = f"%{term.strip()}%"
            query = query.filter(
                Account.display_name.ilike(token)
                | Account.roles.any(
                    AccountPartyRole.party.has(
                        Party.aliases.any(PartyAlias.alias_text.ilike(token))
                        | Party.legal_name.ilike(token)
                        | Party.display_name.ilike(token)
                    )
                )
            )
        rows = query.order_by(Account.display_name).limit(limit).all()
        summaries: list[AccountSummary] = []
        for account in rows:
            party_type = None
            primary_role = next((role for role in account.roles if role.is_primary), None)
            if primary_role and primary_role.party:
                party_type = primary_role.party.party_type
            summaries.append(
                AccountSummary(
                    account_id=account.id,
                    display_name=account.display_name,
                    account_type=account.account_type,
                    party_type=party_type,
                )
            )
        return summaries

    def _resolve_partial_identity_bridge(
        self,
        policy: Policy,
        customer: Customer,
    ) -> AccountResolution | None:
        if customer.party_id and not customer.account_id:
            party = self.session.get(Party, customer.party_id)
            if party is None:
                return None
            role = (
                self.session.query(AccountPartyRole)
                .filter_by(party_id=party.id, is_primary=True)
                .first()
            )
            if role and role.account_id:
                customer.account_id = role.account_id
                policy.account_id = role.account_id
                return AccountResolution(
                    account_id=role.account_id,
                    party_id=party.id,
                    customer_id=customer.id,
                    confidence="confirmed",
                    match_reason="Reused account from existing party bridge",
                )
            account = Account(
                tenant_id=DEFAULT_TENANT_ID,
                account_type="personal",
                display_name=party.display_name or party.legal_name,
                status="active",
            )
            self.session.add(account)
            self.session.flush()
            self.session.add(
                AccountPartyRole(
                    tenant_id=DEFAULT_TENANT_ID,
                    account_id=account.id,
                    party_id=party.id,
                    role_code="named_insured",
                    is_primary=True,
                )
            )
            customer.account_id = account.id
            policy.account_id = account.id
            return AccountResolution(
                account_id=account.id,
                party_id=party.id,
                customer_id=customer.id,
                confidence="confirmed",
                match_reason="Created account for existing party bridge",
            )

        if customer.account_id and not customer.party_id:
            account = self.session.get(Account, customer.account_id)
            if account is None:
                return None
            role = (
                self.session.query(AccountPartyRole)
                .filter_by(account_id=account.id, is_primary=True)
                .first()
            )
            if role and role.party_id:
                customer.party_id = role.party_id
                policy.account_id = account.id
                return AccountResolution(
                    account_id=account.id,
                    party_id=role.party_id,
                    customer_id=customer.id,
                    confidence="confirmed",
                    match_reason="Reused party from existing account bridge",
                )
            party = Party(
                tenant_id=DEFAULT_TENANT_ID,
                party_type="person",
                legal_name=account.display_name,
                display_name=account.display_name,
                status="active",
            )
            self.session.add(party)
            self.session.flush()
            self.session.add(
                AccountPartyRole(
                    tenant_id=DEFAULT_TENANT_ID,
                    account_id=account.id,
                    party_id=party.id,
                    role_code="named_insured",
                    is_primary=True,
                )
            )
            customer.party_id = party.id
            policy.account_id = account.id
            return AccountResolution(
                account_id=account.id,
                party_id=party.id,
                customer_id=customer.id,
                confidence="confirmed",
                match_reason="Created party for existing account bridge",
            )

        return None

    def _sync_aliases_from_customer(self, party: Party, customer: Customer) -> None:
        for entity in customer.entities or []:
            if not entity.entity_name:
                continue
            alias_type = entity.entity_type or "extraction_alias"
            if alias_type == "personal":
                alias_type = "extraction_alias"
            self.add_party_alias(
                party.id,
                entity.entity_name,
                alias_type,
                source=entity.source or "extraction",
            )

    def _infer_party_type(
        self,
        customer: Customer,
        insured_name: str,
        business_name: str,
        policy_type: str,
    ) -> str:
        if is_organization_name(insured_name) or is_organization_name(business_name):
            return "organization"
        if policy_type and policy_type != "personal_auto":
            for entity in customer.entities or []:
                if (entity.entity_type or "").lower() in {"business", "organization", "dba"}:
                    return "organization"
        if infer_entity_type_for_insured_name(insured_name) == "organization":
            return "organization"
        return "person"

    def add_customer_entity(
        self,
        customer: Customer,
        entity_name: str,
        entity_type: str,
        *,
        source: str = "manual",
    ) -> None:
        CustomerResolver(self.session).add_entity(
            customer,
            entity_name,
            entity_type,
            source=source,
        )
