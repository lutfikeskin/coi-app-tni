"""Party/account identity service for enterprise database evolution."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
    StaleVersionError,
)
from core.application.policy_service_support import record_policy_event
from core.audit import AuditActor, AuditService
from core.customer_resolver import CustomerResolver
from core.database import (
    Account,
    AccountAssignmentDecision,
    AccountPartyRole,
    Customer,
    Party,
    PartyAlias,
    Policy,
    PolicyMaster,
)
from core.insured_entity import infer_entity_type_for_insured_name, is_organization_name
from core.telemetry import TelemetryService

DEFAULT_TENANT_ID = 1
ALLOWED_ALTERNATE_ENTITY_TYPES = frozenset({"business", "dba", "maiden_name", "personal"})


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


@dataclass(frozen=True)
class ReviewIdentityDecision:
    confirm_customer_id: int | None = None
    deny_customer_match: bool = False
    create_customer_name: str = ""

    @property
    def has_decision(self) -> bool:
        return (
            self.confirm_customer_id is not None
            or self.deny_customer_match
            or bool(self.create_customer_name.strip())
        )

    @classmethod
    def from_payload(cls, payload: dict | None) -> ReviewIdentityDecision:
        data = payload if isinstance(payload, dict) else {}
        raw_confirm = data.get("_review_confirm_customer_id")
        confirm_id = None
        if raw_confirm is not None:
            try:
                confirm_id = int(raw_confirm)
            except (TypeError, ValueError):
                confirm_id = None
        return cls(
            confirm_customer_id=confirm_id,
            deny_customer_match=bool(data.get("_review_deny_customer_match")),
            create_customer_name=str(data.get("_review_create_customer_name") or "").strip(),
        )


class IdentityService:
    def __init__(self, session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)

    def _record_policy_event(self, event_name: str, **kwargs) -> None:
        record_policy_event(
            self.telemetry,
            self.audit,
            self.actor,
            event_name,
            **kwargs,
        )

    def apply_review_identity(
        self,
        *,
        policy: Policy,
        confirm_customer_id: int | None,
        deny_customer_match: bool,
        create_customer_name: str,
        extraction_result: dict | None = None,
        tenant_id: int | None = None,
    ) -> tuple[bool, str | None]:
        """Apply one explicit review identity choice. Names never prove identity."""
        create_name = (create_customer_name or "").strip()
        selected = sum(
            (confirm_customer_id is not None, bool(deny_customer_match), bool(create_name))
        )
        if selected == 0:
            return True, None
        if selected > 1:
            return (
                False,
                "Choose one customer action: existing customer, new servicing customer, or save without customer.",
            )

        payload = extraction_result if isinstance(extraction_result, dict) else {}
        policy_block = payload.get("policy") or {}
        insured_name = (policy.insured_name or policy_block.get("insured_name") or "").strip()
        policy_type = (
            policy.policy_type or (payload.get("classification") or {}).get("policy_type") or ""
        ).strip()
        is_commercial = bool(policy_type and policy_type != "personal_auto")
        resolver = CustomerResolver(self.session)

        if deny_customer_match:
            policy.customer_id = None
            return True, None

        if create_name:
            if is_organization_name(create_name):
                return (
                    False,
                    "New servicing customer must be a person/contact, not a business name.",
                )
            customer = resolver.create_customer(
                full_name=create_name,
                entity_name=create_name,
                entity_type="personal",
            )
            policy.customer_id = customer.id
            return True, None

        customer = self.session.get(Customer, int(confirm_customer_id))
        if customer is None:
            return False, "Selected servicing customer was not found."
        customer_party = self.session.get(Party, customer.party_id) if customer.party_id else None
        if is_commercial and (
            is_organization_name(customer.full_name or "")
            or (customer_party is not None and customer_party.party_type != "person")
        ):
            return False, "Servicing customer must be a person/contact, not a business name."
        try:
            resolved_tenant_id = self._review_tenant_id(policy, tenant_id)
        except ValueError:
            return False, "Selected servicing customer was not found."
        if customer_party is None:
            # Customers created from review get their person party from the
            # identity bridge later; create it now so the tenant/party check
            # below applies to them the same way it does to bridged customers.
            self._ensure_customer_person_party(customer, tenant_id=resolved_tenant_id)
        if not self._require_tenant_person(customer, resolved_tenant_id):
            return False, "Selected servicing customer was not found."
        policy.customer_id = customer.id
        if not is_commercial and insured_name:
            resolver.add_entity(
                customer,
                insured_name,
                resolver.entity_type_for_insured_name(insured_name),
                source="manual",
            )
        return True, None

    def resolve_customer_assignment(
        self,
        *,
        policy_id: int,
        customer_id: int | None,
        account_id: int | None,
        expected_version: int,
        idempotency_key: str,
        tenant_id: int | None,
        correlation_id: str | None = None,
        create_first_name: str = "",
        create_last_name: str = "",
        create_separate_account: bool = False,
        evidence_categories: Sequence[str] = (),
    ) -> AccountAssignmentDecision:
        """Apply an explicit operator assignment; names never select identity.

        ``evidence_categories`` are appended to the recorded decision's
        evidence (for example ``bitrix_deal_contact``). They are provenance,
        not part of the request, so they do not change the idempotency
        fingerprint.
        """
        if not idempotency_key:
            raise ValueError("An idempotency key is required.")
        first_name = (create_first_name or "").strip()
        last_name = (create_last_name or "").strip()
        creating_person = bool(first_name or last_name)
        if creating_person and customer_id is not None:
            raise ValueError("Choose either an existing customer or create a new person.")
        if create_separate_account and account_id is not None:
            raise ValueError("Choose either an existing account or create a separate account.")
        if creating_person and (not first_name or not last_name):
            raise ValueError("New servicing customer requires first and last name.")
        if (
            not creating_person
            and customer_id is None
            and account_id is None
            and not create_separate_account
        ):
            raise ValueError(
                "Select a servicing customer, a commercial account, or an explicit create action."
            )

        policy = self.session.get(Policy, policy_id)
        if policy is None:
            raise ValueError("Policy not found.")
        tenant_id = self._assignment_tenant_id(policy, tenant_id)
        actor_id = getattr(self.actor, "user_id", None)
        action = (
            "create_person_and_separate_account"
            if creating_person and create_separate_account
            else "create_person"
            if creating_person
            else "create_separate_account"
            if create_separate_account
            else "explicit_assignment"
        )
        fingerprint_account_id = (
            None
            if create_separate_account
            else (account_id if account_id is not None else policy.account_id)
        )
        fingerprint = self._assignment_fingerprint(
            policy_id=policy.id,
            customer_id=None if creating_person else customer_id,
            account_id=fingerprint_account_id,
            actor_id=actor_id,
            action=action,
            create_first_name=first_name.lower(),
            create_last_name=last_name.lower(),
            create_separate_account=create_separate_account,
        )
        existing = (
            self.session.query(AccountAssignmentDecision)
            .filter_by(tenant_id=tenant_id, idempotency_key=idempotency_key)
            .one_or_none()
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise ValueError("Idempotency key was already used for a different assignment.")
            return existing
        if int(policy.version) != int(expected_version):
            raise StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            )

        resolved_account_id = (
            None
            if create_separate_account
            else (account_id if account_id is not None else policy.account_id)
        )
        customer = self.session.get(Customer, customer_id) if customer_id is not None else None
        account = (
            self.session.get(Account, resolved_account_id)
            if resolved_account_id is not None
            else None
        )
        if customer_id is not None and (
            customer is None or not self._require_tenant_person(customer, tenant_id)
        ):
            raise ValueError("Selected servicing customer must be an active person in this tenant.")
        if resolved_account_id is not None:
            active_named_insured = (
                self.session.query(AccountPartyRole)
                .join(Party)
                .filter(
                    AccountPartyRole.account_id == resolved_account_id,
                    AccountPartyRole.tenant_id == tenant_id,
                    AccountPartyRole.role_code == "named_insured",
                    AccountPartyRole.ended_at.is_(None),
                    Party.party_type == "organization",
                    Party.status == "active",
                    Party.tenant_id == tenant_id,
                )
                .first()
            )
            if (
                account is None
                or account.status != "active"
                or account.account_type != "commercial"
                or int(account.tenant_id) != tenant_id
                or active_named_insured is None
                or int(active_named_insured.party.tenant_id) != tenant_id
            ):
                raise ValueError("Selected commercial account is not active named-insured account.")
        if policy.policy_master_id is not None:
            master_account_id = policy.policy_master.account_id if policy.policy_master else None
            shared_master = (
                self.session.query(Policy)
                .filter(Policy.policy_master_id == policy.policy_master_id)
                .count()
                > 1
            )
            if create_separate_account and master_account_id is not None and shared_master:
                raise ValueError(
                    "Cannot create a separate account while other policies share this policy master."
                )
            if (
                resolved_account_id is not None
                and master_account_id is not None
                and master_account_id != resolved_account_id
                and not create_separate_account
            ):
                raise ValueError("Selected account conflicts with policy master.")

        prior = (
            self.session.query(AccountAssignmentDecision)
            .filter_by(policy_id=policy.id)
            .order_by(AccountAssignmentDecision.id.desc())
            .first()
        )
        decision = AccountAssignmentDecision(
            tenant_id=tenant_id,
            policy_id=policy.id,
            account_id=resolved_account_id,
            customer_id=customer_id,
            action=action,
            evidence_categories=[
                *(
                    ["operator_created_person", "operator_created_separate_account"]
                    if creating_person and create_separate_account
                    else ["operator_created_person"]
                    if creating_person
                    else ["operator_created_separate_account"]
                    if create_separate_account
                    else ["operator_selected_ids"]
                ),
                *(str(category) for category in evidence_categories if str(category).strip()),
            ],
            actor_id=actor_id,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            supersedes_id=prior.id if prior else None,
        )
        try:
            with self.session.begin_nested():
                if creating_person:
                    customer = self._create_assignment_person(
                        tenant_id=tenant_id,
                        first_name=first_name,
                        last_name=last_name,
                    )
                    customer_id = customer.id
                    decision.customer_id = customer_id
                if create_separate_account:
                    account = self._create_separate_commercial_account(
                        tenant_id=tenant_id,
                        policy=policy,
                    )
                    resolved_account_id = account.id
                    decision.account_id = resolved_account_id
                self.session.add(decision)
                if customer is not None and account is not None:
                    party_id = customer.party_id
                    if party_id is None:
                        raise ValueError(
                            "Selected servicing customer must be an active person in this tenant."
                        )
                    contact_role = (
                        self.session.query(AccountPartyRole)
                        .filter_by(
                            tenant_id=tenant_id,
                            account_id=account.id,
                            party_id=party_id,
                            role_code="servicing_contact",
                            ended_at=None,
                        )
                        .one_or_none()
                    )
                    if contact_role is None:
                        contact_role = AccountPartyRole(
                            tenant_id=tenant_id,
                            account_id=account.id,
                            party_id=party_id,
                            role_code="servicing_contact",
                        )
                        self.session.add(contact_role)
                if policy.policy_master_id is not None and resolved_account_id is not None:
                    if policy.policy_master.account_id is None:
                        claimed = self.session.execute(
                            update(PolicyMaster)
                            .where(PolicyMaster.id == policy.policy_master_id)
                            .where(PolicyMaster.account_id.is_(None))
                            .values(account_id=resolved_account_id)
                        ).rowcount
                        if not claimed:
                            self.session.refresh(policy.policy_master)
                            if policy.policy_master.account_id != resolved_account_id:
                                raise ValueError("Selected account conflicts with policy master.")
                    elif create_separate_account:
                        self.session.execute(
                            update(PolicyMaster)
                            .where(PolicyMaster.id == policy.policy_master_id)
                            .values(account_id=resolved_account_id)
                        )
                if customer_id is not None or creating_person:
                    policy.customer_id = customer_id
                if account_id is not None or create_separate_account:
                    policy.account_id = resolved_account_id
                policy.version += 1
                self.session.flush()
                self._record_policy_event(
                    "policy_customer_assignment_resolved",
                    policy=policy,
                    correlation_id=correlation_id,
                    metadata={
                        "decision_id": decision.id,
                        "customer_id": customer_id,
                        "account_id": resolved_account_id,
                    },
                    commit=False,
                )
        except IntegrityError:
            raced = (
                self.session.query(AccountAssignmentDecision)
                .filter_by(tenant_id=tenant_id, idempotency_key=idempotency_key)
                .one_or_none()
            )
            if raced is None:
                raise
            if raced.request_fingerprint != fingerprint:
                raise ValueError("Idempotency key was already used for a different assignment.")
            return raced
        except StaleDataError as exc:
            raise StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            ) from exc
        return decision

    def bulk_resolve_customer_assignment(
        self,
        *,
        policy_ids: list[int],
        customer_id: int | None,
        account_id: int | None,
        tenant_id: int | None,
        correlation_id: str | None = None,
    ) -> list[AccountAssignmentDecision]:
        """Apply the same customer/account assignment to multiple policies."""
        if not policy_ids:
            return []
        results = []
        for pid in policy_ids:
            policy = self.session.get(Policy, pid)
            if policy is None or policy.customer_id is not None:
                continue
            key = f"bulk-{correlation_id or 'none'}-{pid}"
            try:
                decision = self.resolve_customer_assignment(
                    policy_id=pid,
                    customer_id=customer_id,
                    account_id=account_id,
                    expected_version=int(policy.version),
                    idempotency_key=key,
                    tenant_id=tenant_id,
                    correlation_id=correlation_id,
                )
                results.append(decision)
            except (ValueError, StaleVersionError):
                continue
        return results

    def _assignment_tenant_id(self, policy: Policy, tenant_id: int | None) -> int:
        if tenant_id is None or int(tenant_id) < 1:
            raise ValueError("Assignment requires trusted tenant context.")
        resolved = int(tenant_id)
        if policy.policy_master is not None and int(policy.policy_master.tenant_id) != resolved:
            raise ValueError("Policy is outside the active tenant.")
        if policy.account_id is not None:
            account = self.session.get(Account, policy.account_id)
            if account is not None and int(account.tenant_id) != resolved:
                raise ValueError("Policy is outside the active tenant.")
        return resolved

    def _review_tenant_id(self, policy: Policy, tenant_id: int | None) -> int:
        """Tenant for a review decision: the caller's term tenant, else the policy's own."""
        if tenant_id is not None:
            return self._assignment_tenant_id(policy, tenant_id)
        if policy.policy_master is not None:
            return int(policy.policy_master.tenant_id)
        if policy.policy_master_id is not None:
            master = self.session.get(PolicyMaster, policy.policy_master_id)
            if master is not None:
                return int(master.tenant_id)
        if policy.account_id is not None:
            account = self.session.get(Account, policy.account_id)
            if account is not None:
                return int(account.tenant_id)
        if policy.tenant_id is not None:
            return int(policy.tenant_id)
        return DEFAULT_TENANT_ID

    @staticmethod
    def _require_tenant_person(customer: Customer, tenant_id: int) -> bool:
        """True only when the customer is an active person party inside ``tenant_id``."""
        party = customer.party
        return (
            party is not None
            and party.party_type == "person"
            and party.status == "active"
            and int(party.tenant_id) == int(tenant_id)
        )

    @staticmethod
    def _assignment_fingerprint(
        *,
        policy_id: int,
        customer_id: int | None,
        account_id: int | None,
        actor_id: int | None,
        action: str,
        create_first_name: str = "",
        create_last_name: str = "",
        create_separate_account: bool = False,
    ) -> str:
        payload = {
            "policy_id": policy_id,
            "customer_id": customer_id,
            "account_id": account_id,
            "actor_id": actor_id,
            "command": action,
            "create_first_name": create_first_name,
            "create_last_name": create_last_name,
            "create_separate_account": bool(create_separate_account),
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def _create_assignment_person(
        self,
        *,
        tenant_id: int,
        first_name: str,
        last_name: str,
    ) -> Customer:
        first = first_name.strip()
        last = last_name.strip()
        if not first or not last:
            raise ValueError("New servicing customer requires first and last name.")
        full_name = f"{first} {last}"
        if is_organization_name(full_name):
            raise ValueError(
                "New servicing customer must be a person/contact, not a business name."
            )
        customer = Customer(full_name=full_name)
        self.session.add(customer)
        self.session.flush()
        party = Party(
            tenant_id=tenant_id,
            party_type="person",
            legal_name=full_name,
            display_name=full_name,
            status="active",
        )
        self.session.add(party)
        self.session.flush()
        customer.party_id = party.id
        return customer

    def ensure_customer_for_party(self, *, tenant_id: int, party_id: int) -> Customer:
        """Return the Customer bridge for an active person party, creating it if missing."""
        party = self.session.get(Party, party_id)
        if (
            party is None
            or int(party.tenant_id) != int(tenant_id)
            or party.party_type != "person"
            or party.status != "active"
        ):
            raise ValueError("Servicing customer must be an active person in this tenant.")
        customer = (
            self.session.query(Customer)
            .filter(Customer.party_id == party.id)
            .order_by(Customer.id)
            .first()
        )
        if customer is None:
            customer = Customer(full_name=party.display_name, party_id=party.id)
            self.session.add(customer)
            self.session.flush()
        return customer

    def _create_separate_commercial_account(
        self,
        *,
        tenant_id: int,
        policy: Policy,
    ) -> Account:
        named_insured = (policy.insured_name or policy.business_name or "").strip()
        if not named_insured:
            raise ValueError(
                "Creating a separate account requires named insured text on the policy."
            )
        party = Party(
            tenant_id=tenant_id,
            party_type="organization",
            legal_name=named_insured,
            display_name=named_insured,
            status="active",
        )
        self.session.add(party)
        self.session.flush()
        account = Account(
            tenant_id=tenant_id,
            account_type="commercial",
            display_name=named_insured,
            status="active",
        )
        self.session.add(account)
        self.session.flush()
        self.session.add(
            AccountPartyRole(
                tenant_id=tenant_id,
                account_id=account.id,
                party_id=party.id,
                role_code="named_insured",
                is_primary=True,
            )
        )
        self.session.flush()
        return account

    def sync_after_customer_link(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        customer: Customer | None,
        tenant_id: int | None = None,
    ) -> AccountResolution | None:
        if customer is None:
            return None
        tenant = self._review_tenant_id(policy, tenant_id)
        if customer.account_id and customer.party_id:
            # A complete legacy bridge is reused only when both ends sit in the
            # policy's tenant; an ID-only bridge would otherwise span tenants.
            bridged_account = self.session.get(Account, customer.account_id)
            bridged_party = self.session.get(Party, customer.party_id)
            if bridged_account is not None:
                self._require_same_tenant(int(bridged_account.tenant_id), tenant, "account")
            if bridged_party is not None:
                self._require_same_tenant(int(bridged_party.tenant_id), tenant, "party")
            policy.account_id = customer.account_id
            return AccountResolution(
                account_id=customer.account_id,
                party_id=customer.party_id,
                customer_id=customer.id,
                confidence="confirmed",
                match_reason="Existing legacy identity bridge",
            )

        partial_resolution = self._resolve_partial_identity_bridge(
            policy, customer, tenant_id=tenant
        )
        if partial_resolution is not None:
            return partial_resolution

        policy_block = extraction_result.get("policy") or {}
        classification = extraction_result.get("classification") or {}
        insured_name = (
            policy.insured_name or policy_block.get("insured_name") or customer.full_name or ""
        ).strip()
        business_name = (policy.business_name or policy_block.get("business_name") or "").strip()
        policy_type = (policy.policy_type or classification.get("policy_type") or "").strip()

        party_type = self._infer_party_type(customer, insured_name, business_name, policy_type)
        account_type = (
            "commercial" if policy_type and policy_type != "personal_auto" else "personal"
        )
        if party_type == "organization":
            account_type = "commercial"

        display_name = insured_name or business_name or customer.full_name
        party = Party(
            tenant_id=tenant,
            party_type=party_type,
            legal_name=display_name,
            display_name=display_name,
            status="active",
        )
        self.session.add(party)
        self.session.flush()

        account = Account(
            tenant_id=tenant,
            account_type=account_type,
            display_name=display_name,
            status="active",
        )
        self.session.add(account)
        self.session.flush()

        self.session.add(
            AccountPartyRole(
                tenant_id=tenant,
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

    def sync_commercial_named_insured(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        customer: Customer | None,
    ) -> AccountResolution:
        """Link commercial policy to its named-insured account, not Customer account."""
        tenant = self._review_tenant_id(policy, None)
        policy_block = extraction_result.get("policy") or {}
        named_insured = (
            policy.insured_name
            or policy.business_name
            or policy_block.get("insured_name")
            or policy_block.get("business_name")
            or ""
        ).strip()
        if not named_insured:
            raise ApplicationValidationError("Commercial policy requires a named insured.")

        # An account ID already linked to this policy is durable policy context.
        # A matching name on another policy is only a candidate and must never
        # select an account without an explicit operator choice.
        account = self.session.get(Account, policy.account_id) if policy.account_id else None
        role = None
        if account is not None:
            self._require_same_tenant(int(account.tenant_id), tenant, "account")
            role = (
                self.session.query(AccountPartyRole)
                .filter_by(
                    account_id=account.id,
                    role_code="named_insured",
                    ended_at=None,
                )
                .first()
            )
        if account is not None and role is None and account.status != "active":
            raise ApplicationValidationError(
                "The linked commercial account is inactive and needs remediation before saving."
            )
        if role is None:
            named_party = Party(
                tenant_id=tenant,
                party_type="organization",
                legal_name=named_insured,
                display_name=named_insured,
                status="active",
            )
            self.session.add(named_party)
            self.session.flush()
            if account is None:
                account = Account(
                    tenant_id=tenant,
                    account_type="commercial",
                    display_name=named_insured,
                    status="active",
                )
                self.session.add(account)
                self.session.flush()
            self.session.add(
                AccountPartyRole(
                    tenant_id=tenant,
                    account_id=account.id,
                    party_id=named_party.id,
                    role_code="named_insured",
                    is_primary=True,
                )
            )
            self.session.flush()
        else:
            named_party = role.party

        policy.account_id = account.id
        if customer is not None:
            contact_party = self._ensure_customer_person_party(customer, tenant_id=tenant)
            contact_role = (
                self.session.query(AccountPartyRole)
                .filter_by(
                    account_id=account.id,
                    party_id=contact_party.id,
                    role_code="servicing_contact",
                    ended_at=None,
                )
                .first()
            )
            if contact_role is None:
                self.session.add(
                    AccountPartyRole(
                        tenant_id=tenant,
                        account_id=account.id,
                        party_id=contact_party.id,
                        role_code="servicing_contact",
                        is_primary=False,
                    )
                )
        return AccountResolution(
            account_id=account.id,
            party_id=named_party.id,
            customer_id=customer.id if customer else None,
            confidence="confirmed" if customer else "unassigned",
            match_reason="Commercial named insured account linked",
        )

    @staticmethod
    def _require_same_tenant(existing: int, expected: int, kind: str) -> None:
        """Refuse to bridge across tenants; the identity graph must stay in one tenant."""
        if int(existing) != int(expected):
            raise ApplicationValidationError(
                f"The customer's existing {kind} belongs to another tenant and cannot be linked."
            )

    def _ensure_customer_person_party(
        self, customer: Customer, *, tenant_id: int = DEFAULT_TENANT_ID
    ) -> Party:
        party = self.session.get(Party, customer.party_id) if customer.party_id else None
        if party is not None and party.party_type == "person":
            self._require_same_tenant(int(party.tenant_id), tenant_id, "party")
            return party
        display_name = (customer.full_name or "").strip()
        if not display_name:
            raise ApplicationValidationError("Servicing contact requires a personal name.")
        party = Party(
            tenant_id=int(tenant_id),
            party_type="person",
            legal_name=display_name,
            display_name=display_name,
            status="active",
        )
        self.session.add(party)
        self.session.flush()
        customer.party_id = party.id
        return party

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
            self.session.query(PartyAlias).filter_by(party_id=party_id, alias_text=clean).first()
        )
        if exists:
            return
        party = self.session.get(Party, party_id)
        self.session.add(
            PartyAlias(
                tenant_id=int(party.tenant_id) if party is not None else DEFAULT_TENANT_ID,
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
        *,
        tenant_id: int = DEFAULT_TENANT_ID,
    ) -> AccountResolution | None:
        if customer.party_id and not customer.account_id:
            party = self.session.get(Party, customer.party_id)
            if party is None:
                return None
            self._require_same_tenant(int(party.tenant_id), tenant_id, "party")
            role = (
                self.session.query(AccountPartyRole)
                .filter_by(party_id=party.id, is_primary=True)
                .first()
            )
            if role and role.account_id:
                linked_account = self.session.get(Account, role.account_id)
                self._require_same_tenant(int(role.tenant_id), tenant_id, "role")
                if linked_account is not None:
                    self._require_same_tenant(int(linked_account.tenant_id), tenant_id, "account")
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
                tenant_id=int(tenant_id),
                account_type="personal",
                display_name=party.display_name or party.legal_name,
                status="active",
            )
            self.session.add(account)
            self.session.flush()
            self.session.add(
                AccountPartyRole(
                    tenant_id=int(tenant_id),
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
            self._require_same_tenant(int(account.tenant_id), tenant_id, "account")
            role = (
                self.session.query(AccountPartyRole)
                .filter_by(account_id=account.id, is_primary=True)
                .first()
            )
            if role and role.party_id:
                linked_party = self.session.get(Party, role.party_id)
                self._require_same_tenant(int(role.tenant_id), tenant_id, "role")
                if linked_party is not None:
                    self._require_same_tenant(int(linked_party.tenant_id), tenant_id, "party")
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
                tenant_id=int(tenant_id),
                party_type="person",
                legal_name=account.display_name,
                display_name=account.display_name,
                status="active",
            )
            self.session.add(party)
            self.session.flush()
            self.session.add(
                AccountPartyRole(
                    tenant_id=int(tenant_id),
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

    def repair_customer_personal_name(
        self,
        customer_id: int,
        full_name: str,
        expected_version: int,
    ) -> Customer:
        customer = self._require_customer(customer_id)
        self._assert_expected_version(customer, expected_version)
        clean_name = (full_name or "").strip()
        if not clean_name:
            raise ApplicationValidationError(
                "Personal name is required.",
                field_errors=(FieldError(field="full_name", message="Personal name is required."),),
            )

        customer.full_name = clean_name
        customer.needs_real_name_entry = False
        self.add_customer_entity(customer, clean_name, "personal", source="manual")
        self._bump_customer_version(customer)
        self._record_identity_audit(
            "customer.personal_name_repaired",
            customer=customer,
            metadata={"full_name": clean_name},
        )
        self.session.flush()
        return customer

    def add_customer_alternate_entity(
        self,
        customer_id: int,
        entity_name: str,
        entity_type: str,
        expected_version: int,
    ) -> Customer:
        customer = self._require_customer(customer_id)
        self._assert_expected_version(customer, expected_version)
        clean_name = (entity_name or "").strip()
        clean_type = (entity_type or "").strip().lower()
        if not clean_name:
            raise ApplicationValidationError(
                "Entity name is required.",
                field_errors=(FieldError(field="entity_name", message="Entity name is required."),),
            )
        if clean_type not in ALLOWED_ALTERNATE_ENTITY_TYPES:
            raise ApplicationValidationError(
                "Unsupported entity type.",
                field_errors=(
                    FieldError(
                        field="entity_type",
                        message="Entity type must be one of: business, dba, maiden_name, personal.",
                    ),
                ),
            )

        self.add_customer_entity(customer, clean_name, clean_type, source="manual")
        self._bump_customer_version(customer)
        self._record_identity_audit(
            "customer.alternate_entity_added",
            customer=customer,
            metadata={"entity_name": clean_name, "entity_type": clean_type},
        )
        self.session.flush()
        return customer

    def _require_customer(self, customer_id: int) -> Customer:
        customer = self.session.query(Customer).filter(Customer.id == customer_id).one_or_none()
        if customer is None:
            raise ResourceNotFoundError("Customer not found.")
        return customer

    def _assert_expected_version(self, customer: Customer, expected_version: int) -> None:
        current_version = cast(int, customer.version or 1)
        if int(expected_version) != current_version:
            raise StaleVersionError(
                "This customer changed after you opened it. Reload and try again."
            )

    def _bump_customer_version(self, customer: Customer) -> None:
        current_version = cast(int, customer.version or 1)
        customer.version = current_version + 1

    def _record_identity_audit(
        self,
        action: str,
        *,
        customer: Customer,
        metadata: dict | None = None,
        outcome: str = "success",
    ) -> None:
        self.audit.record(
            action,
            category="database",
            outcome=outcome,
            actor=self.actor,
            object_type="customer",
            object_id=customer.id,
            metadata=metadata,
            commit=False,
        )
