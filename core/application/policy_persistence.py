"""Policy write/persistence service."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from typing import cast

import pandas as pd
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from core.application.errors import StaleVersionError

from core.application.coi_summary_save import (
    build_coi_summary_extraction_payload,
    group_coi_summary_policies,
)
from core.application.policy_collection_sync import (
    sync_policy_collections_from_dict,
    sync_policy_collections_from_orm,
)
from core.application.policy_factory import (
    create_policy_from_dict,
    create_policy_instance,
    normalize_policy_data,
)
from core.application.policy_query import PolicyQueryService
from core.application.policy_service_support import (
    CRITICAL_CONFIDENCE_FIELDS,
    RECOMMENDED_FOR_COI,
    RELATIONSHIP_CANDIDATE_LIMIT,
    RELATIONSHIP_SCORE_THRESHOLD,
    REQUIRED_FOR_COI,
    PolicySaveContext,
    build_manual_extraction_result,
    classify_update,
    clean_text,
    compute_completeness_score,
    delete_orphan_customer_if_safe,
    record_policy_event,
)
from core.audit import AuditActor, AuditService
from core.application.document_provenance import DocumentProvenanceService
from core.application.identity_service import IdentityService
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_transactions import PolicyTransactionService
from core.customer_resolver import CustomerResolver
from core.database import (
    AdditionalInterest,
    Account,
    AccountAssignmentDecision,
    AccountPartyRole,
    COIEmailOperation,
    Customer,
    Document,
    ExtractionRun,
    Party,
    PartyAlias,
    Policy,
    PolicyEndorsement,
    PolicyRelationship,
    PolicyMaster,
)
from core.history_service import HistoryService
from core.insured_entity import is_organization_name
from core.premium_metadata import PREMIUM_SOURCE_MANUAL, parse_premium_parts
from core.telemetry import TelemetryService, private_hash
from utils.naic_utils import normalize_policy_naic_fields


class PolicyPersistenceService:
    """Policy write operations for UI/API callers."""

    CRITICAL_CONFIDENCE_FIELDS = CRITICAL_CONFIDENCE_FIELDS
    REQUIRED_FOR_COI = REQUIRED_FOR_COI
    RECOMMENDED_FOR_COI = RECOMMENDED_FOR_COI
    RELATIONSHIP_SCORE_THRESHOLD = RELATIONSHIP_SCORE_THRESHOLD
    RELATIONSHIP_CANDIDATE_LIMIT = RELATIONSHIP_CANDIDATE_LIMIT

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.telemetry = TelemetryService(session)
        self.audit = AuditService(session)
        self.actor = actor
        self._queries = PolicyQueryService(session, actor=actor)
        self._identity_svc: IdentityService | None = None
        self._lifecycle_svc: PolicyLifecycleService | None = None
        self._provenance_svc: DocumentProvenanceService | None = None
        self._transaction_svc: PolicyTransactionService | None = None

    @property
    def _identity(self) -> IdentityService:
        if self._identity_svc is None:
            self._identity_svc = IdentityService(self.session)
        return self._identity_svc

    @property
    def _lifecycle(self) -> PolicyLifecycleService:
        if self._lifecycle_svc is None:
            self._lifecycle_svc = PolicyLifecycleService(self.session)
        return self._lifecycle_svc

    @property
    def _provenance(self) -> DocumentProvenanceService:
        if self._provenance_svc is None:
            self._provenance_svc = DocumentProvenanceService(self.session)
        return self._provenance_svc

    @property
    def _transactions(self) -> PolicyTransactionService:
        if self._transaction_svc is None:
            self._transaction_svc = PolicyTransactionService(self.session)
        return self._transaction_svc

    def _record_policy_event(self, event_name: str, **kwargs) -> None:
        record_policy_event(
            self.telemetry,
            self.audit,
            self.actor,
            event_name,
            **kwargs,
        )

    def _assignment_tenant_id(self, policy: Policy, tenant_id: int | None) -> int:
        """Require trusted caller tenant and reject inconsistent persisted context."""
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
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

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
            raise ValueError("New servicing customer must be a person/contact, not a business name.")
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

    def _create_separate_commercial_account(
        self,
        *,
        tenant_id: int,
        policy: Policy,
    ) -> Account:
        named_insured = (policy.insured_name or policy.business_name or "").strip()
        if not named_insured:
            raise ValueError("Creating a separate account requires named insured text on the policy.")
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
    ) -> AccountAssignmentDecision:
        """Apply an explicit operator assignment; names never select identity."""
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
        if not creating_person and customer_id is None and account_id is None and not create_separate_account:
            raise ValueError("Select a servicing customer, a commercial account, or an explicit create action.")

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
        # Fingerprint uses requested inputs, not post-create IDs, so replays match.
        fingerprint_account_id = None if create_separate_account else (
            account_id if account_id is not None else policy.account_id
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
        existing = self.session.query(AccountAssignmentDecision).filter_by(
            tenant_id=tenant_id, idempotency_key=idempotency_key
        ).one_or_none()
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise ValueError("Idempotency key was already used for a different assignment.")
            return existing
        if int(policy.version) != int(expected_version):
            raise StaleVersionError("This policy changed after you opened it. Reload and try again.")

        # Retaining the current account is semantically identical to selecting it
        # unless the operator asked to create a separate commercial account.
        resolved_account_id = (
            None
            if create_separate_account
            else (account_id if account_id is not None else policy.account_id)
        )
        customer = self.session.get(Customer, customer_id) if customer_id is not None else None
        account = self.session.get(Account, resolved_account_id) if resolved_account_id is not None else None
        if customer_id is not None and (
            customer is None or customer.party is None or customer.party.party_type != "person"
            or customer.party.status != "active" or int(customer.party.tenant_id) != tenant_id
        ):
            raise ValueError("Selected servicing customer must be an active person in this tenant.")
        if resolved_account_id is not None:
            active_named_insured = self.session.query(AccountPartyRole).join(Party).filter(
                AccountPartyRole.account_id == resolved_account_id,
                AccountPartyRole.tenant_id == tenant_id,
                AccountPartyRole.role_code == "named_insured",
                AccountPartyRole.ended_at.is_(None),
                Party.party_type == "organization",
                Party.status == "active",
                Party.tenant_id == tenant_id,
            ).first()
            if (
                account is None or account.status != "active" or account.account_type != "commercial"
                or int(account.tenant_id) != tenant_id
                or active_named_insured is None or int(active_named_insured.party.tenant_id) != tenant_id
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

        prior = self.session.query(AccountAssignmentDecision).filter_by(policy_id=policy.id).order_by(AccountAssignmentDecision.id.desc()).first()
        decision = AccountAssignmentDecision(
            tenant_id=tenant_id,
            policy_id=policy.id,
            account_id=resolved_account_id,
            customer_id=customer_id,
            action=action,
            evidence_categories=(
                ["operator_created_person", "operator_created_separate_account"]
                if creating_person and create_separate_account
                else ["operator_created_person"]
                if creating_person
                else ["operator_created_separate_account"]
                if create_separate_account
                else ["operator_selected_ids"]
            ),
            actor_id=actor_id,
            correlation_id=correlation_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            supersedes_id=prior.id if prior else None,
        )
        # Use a savepoint so an idempotency unique-key race can reload without
        # rolling back the caller-owned Unit of Work. Keep audit inside the
        # savepoint so injected failures undo the assignment on SQLite paths
        # that lack an explicit outer transaction.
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
                        raise ValueError("Selected servicing customer must be an active person in this tenant.")
                    contact_role = self.session.query(AccountPartyRole).filter_by(
                        tenant_id=tenant_id, account_id=account.id, party_id=party_id,
                        role_code="servicing_contact", ended_at=None,
                    ).one_or_none()
                    if contact_role is None:
                        contact_role = AccountPartyRole(
                            tenant_id=tenant_id, account_id=account.id, party_id=party_id,
                            role_code="servicing_contact",
                        )
                        self.session.add(contact_role)
                if (
                    policy.policy_master_id is not None
                    and resolved_account_id is not None
                ):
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
                        # Explicit single-policy remastering: replace the master's account.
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
                    "policy_customer_assignment_resolved", policy=policy,
                    correlation_id=correlation_id,
                    metadata={"decision_id": decision.id, "customer_id": customer_id, "account_id": resolved_account_id},
                    commit=False,
                )
        except IntegrityError:
            raced = self.session.query(AccountAssignmentDecision).filter_by(
                tenant_id=tenant_id, idempotency_key=idempotency_key
            ).one_or_none()
            if raced is None:
                raise
            if raced.request_fingerprint != fingerprint:
                raise ValueError("Idempotency key was already used for a different assignment.")
            return raced
        except StaleDataError as exc:
            raise StaleVersionError("This policy changed after you opened it. Reload and try again.") from exc
        return decision

    def create_policy_from_dict(self, data: dict) -> Policy:
        return create_policy_from_dict(data)

    def normalize_policy_data(self, extraction_result: dict) -> dict:
        return normalize_policy_data(extraction_result)

    @classmethod
    def compute_completeness_score(cls, policy_data, document_type):
        return compute_completeness_score(policy_data, document_type)

    def _insured_name_from_payload(self, policy: Policy, extraction_result: dict) -> str:
        policy_block = extraction_result.get("policy") or {}
        return (policy.insured_name or policy_block.get("insured_name") or "").strip()

    def _business_name_from_payload(self, policy: Policy, extraction_result: dict) -> str:
        policy_block = extraction_result.get("policy") or {}
        return (policy.business_name or policy_block.get("business_name") or "").strip()

    def _is_commercial_payload(self, policy: Policy, extraction_result: dict) -> bool:
        policy_type = (
            policy.policy_type
            or (extraction_result.get("classification") or {}).get("policy_type")
            or ""
        ).strip()
        return bool(policy_type and policy_type != "personal_auto")

    def _link_customer_from_extraction(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        resolver: CustomerResolver,
    ) -> tuple[bool, str | None]:
        insured_name = self._insured_name_from_payload(policy, extraction_result)
        if not insured_name:
            return (
                False,
                "Cannot save policy without a named insured. Enter the insured name before saving.",
            )

        is_commercial = self._is_commercial_payload(policy, extraction_result)
        if extraction_result.get("_review_deny_customer_match"):
            policy.customer_id = None
            return True, None
        existing_customer = self.session.get(Customer, policy.customer_id) if policy.customer_id else None
        existing_party = (
            self.session.get(Party, existing_customer.party_id)
            if existing_customer is not None and existing_customer.party_id
            else None
        )
        if is_commercial and existing_customer is not None and (
            is_organization_name(existing_customer.full_name or "")
            or (existing_party is not None and existing_party.party_type != "person")
        ):
            return (
                False,
                "This commercial policy is linked to a legacy organization-backed Customer. "
                "Keep the policy unassigned or choose a person/contact before saving.",
            )
        override_customer_id = extraction_result.get("_review_confirm_customer_id")
        create_customer_name = str(extraction_result.get("_review_create_customer_name") or "").strip()
        if create_customer_name:
            if is_organization_name(create_customer_name):
                return False, "New servicing customer must be a person/contact, not a business name."
            customer = resolver.create_customer(
                full_name=create_customer_name,
                entity_name=create_customer_name,
                entity_type="personal",
            )
            policy.customer_id = customer.id
            return True, None

        if override_customer_id:
            customer = self.session.get(Customer, int(override_customer_id))
            if customer is None:
                return False, "Selected servicing customer was not found."
            customer_party = self.session.get(Party, customer.party_id) if customer.party_id else None
            if is_commercial and (
                is_organization_name(customer.full_name or "")
                or (customer_party is not None and customer_party.party_type != "person")
            ):
                return False, "Servicing customer must be a person/contact, not a business name."
            policy.customer_id = customer.id
            if not is_commercial:
                resolver.add_entity(
                    customer,
                    insured_name,
                    resolver.entity_type_for_insured_name(insured_name),
                    source="manual",
                )
            return True, None

        resolution = resolver.resolve(extraction_result)
        if is_commercial:
            if resolution["confidence"] in {"confirmed", "suggested"}:
                extraction_result["_customer_suggestion"] = {
                    "customer_id": resolution["customer"].id,
                    "reason": resolution["match_reason"],
                }
            # Named-insured text is document evidence, not proof of a servicing
            # person. Commercial saves stay unassigned until operator confirms.
            return True, None

        if resolution["confidence"] == "confirmed":
            customer = resolution["customer"]
            policy.customer_id = customer.id
            resolver.add_entity(
                customer,
                insured_name,
                resolver.entity_type_for_insured_name(insured_name),
                source="extraction",
            )
            return True, None

        if resolution["confidence"] == "suggested":
            extraction_result["_customer_suggestion"] = {
                "customer_id": resolution["customer"].id,
                "reason": resolution["match_reason"],
            }
            return True, None

        # No extracted name, driver, VIN, or address match proves servicing
        # identity. An operator must confirm an existing person, create one,
        # or explicitly save without a Customer.
        return True, None

    def _sync_identity_bridge(self, policy: Policy, extraction_result: dict) -> None:
        customer = self.session.get(Customer, policy.customer_id) if policy.customer_id else None
        if self._is_commercial_payload(policy, extraction_result):
            self._identity.sync_commercial_named_insured(
                policy,
                extraction_result,
                customer=customer,
            )
            return
        if customer is not None:
            self._identity.sync_after_customer_link(
                policy,
                extraction_result,
                customer=customer,
            )

    def _sync_policy_lifecycle(self, policy: Policy) -> None:
        self._lifecycle.ensure_master_and_term(policy)

    def _sync_document_provenance(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        source_channel: str = "extraction",
    ) -> None:
        self._provenance.persist_extraction_document(
            policy,
            extraction_result,
            source_channel=source_channel,
        )

    @staticmethod
    def _is_application_payload(extraction_result: dict) -> bool:
        classification = extraction_result.get("classification") or {}
        policy = extraction_result.get("policy") or {}
        return (
            classification.get("document_type") == "application"
            or policy.get("document_type") == "application"
        )

    def _enforce_application_active_status(self, extraction_result: dict) -> None:
        """Application documents are bound evidence and always save Active."""
        if not self._is_application_payload(extraction_result):
            return
        policy = extraction_result.setdefault("policy", {})
        policy["status"] = "Active"
        policy["policy_status"] = "active"

    def _sync_enterprise_after_policy_change(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        source: str,
        changes: list[dict] | None = None,
    ) -> None:
        self._sync_identity_bridge(policy, extraction_result)
        self._sync_policy_lifecycle(policy)
        self.session.flush()
        self._sync_document_provenance(
            policy,
            extraction_result,
            source_channel=source,
        )
        if changes:
            field_names = [change.get("field") for change in changes if change.get("field")]
            self._transactions.record_manual_edit(
                policy,
                changed_fields=field_names,
            )

    def _finalize_new_policy(
        self,
        policy: Policy,
        ctx: PolicySaveContext,
        *,
        persist_attached: bool = True,
    ) -> tuple[bool, str]:
        if ctx.link_customer:
            resolver = CustomerResolver(self.session)
            ok, error_message = self._link_customer_from_extraction(
                policy,
                ctx.extraction_result,
                resolver=resolver,
            )
            if not ok:
                return False, error_message or "Could not link customer."

        self._sync_identity_bridge(policy, ctx.extraction_result)
        self._sync_policy_lifecycle(policy)

        if persist_attached:
            self.session.add(policy)
        self.session.flush()
        self._sync_document_provenance(
            policy,
            ctx.extraction_result,
            source_channel=ctx.source,
        )
        self._transactions.record_issuance(
            policy,
            change_summary=f"Policy saved from {ctx.source}",
        )

        success_message = (
            "Saved successfully" if ctx.source == "extraction" else "Saved policy manually."
        )
        self._record_policy_event(
            "policy_saved",
            policy=policy,
            commit=False,
            metadata={
                "source": ctx.source,
                "vehicles": len(ctx.extraction_result.get("vehicles") or []),
                "drivers": len(ctx.extraction_result.get("drivers") or []),
                "coverages": len(ctx.extraction_result.get("coverages") or []),
            },
        )
        return True, success_message

    def _save_single_extraction_payload(self, extraction_result):
        new_policy = create_policy_instance(extraction_result)
        duplicate_result = self._queries.detect_duplicate_for_extraction(extraction_result, include_policy=True)
        existing = (
            duplicate_result.get("_policy_object")
            if duplicate_result.get("status") in {"exact_policy_match", "exact_number_carrier_conflict"}
            else None
        )
        duplicate_action = extraction_result.get("_duplicate_action") or "update_existing"

        if existing:
            if duplicate_action == "create_new":
                self._record_policy_event(
                    "policy_save_skipped_duplicate",
                    status="skipped",
                    policy=existing,
                    commit=False,
                    metadata={
                        "reason": "create_new_conflict",
                        "duplicate_action": duplicate_action,
                    },
                )
                return (
                    False,
                    "Cannot create a new policy with the same policy number. Edit the policy number or update the existing policy.",
                )
            return self._handle_policy_update(existing, new_policy, extraction_result)

        ctx = PolicySaveContext(source="extraction", extraction_result=extraction_result)
        return self._finalize_new_policy(new_policy, ctx)

    def _handle_policy_update(self, existing, new_policy, extraction_result):
        history_svc = HistoryService(self.session)
        normalized = normalize_policy_data(extraction_result)
        normalize_policy_naic_fields(normalized["policy"], existing)
        is_changed, changes, collection_changes = history_svc.compare_and_record(
            existing, normalized, source="AI_Re-Extraction", event_type="AI_EXTRACTION"
        )
        resolver = CustomerResolver(self.session)
        if not is_changed:
            customer_before = existing.customer_id
            ok, error_message = self._link_customer_from_extraction(
                existing,
                extraction_result,
                resolver=resolver,
            )
            if not ok:
                return False, error_message
            self._sync_identity_bridge(existing, extraction_result)
            if existing.customer_id != customer_before:
                self.session.flush()
                return True, "Updated customer assignment without policy changes."
            return False, "No changes detected."

        sync_policy_collections_from_orm(existing, new_policy, collection_changes)

        ok, error_message = self._link_customer_from_extraction(
            existing,
            extraction_result,
            resolver=resolver,
        )
        if not ok:
            return False, error_message

        self._sync_identity_bridge(existing, extraction_result)
        self._sync_policy_lifecycle(existing)

        update_type = classify_update(existing, new_policy)
        self._transactions.record_re_extraction_update(existing, update_type)

        existing.updated_at = datetime.utcnow()
        self._sync_document_provenance(
            existing,
            extraction_result,
            source_channel="extraction",
        )
        self._record_policy_event(
            "policy_updated",
            policy=existing,
            commit=False,
            metadata={
                "changes": len(changes),
                "changed_fields": [change.get("field") for change in changes],
                "collection_changes": collection_changes,
                "source": "ai_re_extraction",
            },
        )
        return True, f"Updated existing policy. {len(changes)} changes logged (Version updated)."

    def save_policy_from_extraction(self, extraction_result, *, commit: bool = True):
        """Save extraction data; direct callers commit, UoW callers own transaction."""
        try:
            result = self._save_policy_from_extraction_impl(extraction_result)
            if commit:
                self.session.commit()
            return result
        except Exception as exc:
            if commit:
                self.session.rollback()
                self._record_policy_event(
                    "policy_save_failed",
                    status="failure",
                    metadata={"source": "extraction", "error_class": type(exc).__name__},
                )
            raise

    def _save_policy_from_extraction_impl(self, extraction_result):
        self._enforce_application_active_status(extraction_result)
        if extraction_result.get("policy_data_source") == "endorsement_summary":
            return self.save_endorsement_from_extraction(extraction_result, commit=False)
        extraction_result["_related_policy_candidates"] = self._queries.find_related_policies(extraction_result)
        if extraction_result.get("policy_data_source") == "coi_summary" and extraction_result.get("coi_summary", {}).get("policies"):
            return self._save_policies_from_coi_summary(extraction_result)
        return self._save_single_extraction_payload(extraction_result)

    def save_endorsement_from_extraction(self, extraction_result, *, commit: bool = True):
        endorsement = extraction_result.get("endorsement") or {}
        parent_policy_number = clean_text(endorsement.get("parent_policy_number"))
        if not parent_policy_number:
            return False, "Endorsement missing parent policy number."

        parent = self._queries.get_policy_by_number(parent_policy_number)
        effective_raw = endorsement.get("effective_date")
        effective_dt = pd.to_datetime(effective_raw, errors="coerce")
        endorsement_row = PolicyEndorsement(
            parent_policy_id=parent.id if parent else None,
            parent_policy_number=parent_policy_number,
            endorsement_type=clean_text(endorsement.get("endorsement_type")),
            endorsement_form_number=clean_text(endorsement.get("endorsement_form_number")),
            effective_date=effective_dt.date() if pd.notnull(effective_dt) else None,
            changes_summary=clean_text(endorsement.get("changes_summary")),
            file_hash=clean_text(endorsement.get("file_hash")),
        )
        self.session.add(endorsement_row)
        if parent:
            self._sync_policy_lifecycle(parent)
            self.session.flush()
            self._transactions.record_endorsement(
                parent,
                endorsement_row,
                change_summary=endorsement_row.changes_summary,
            )
            parent.updated_at = datetime.utcnow()
        self._record_policy_event(
            "endorsement_saved",
            commit=False,
            metadata={
                "has_parent": bool(parent),
                "parent_policy_id": parent.id if parent else None,
                "parent_policy_hash": private_hash(parent_policy_number, length=8),
            },
        )
        if commit:
            self.session.commit()
        if parent:
            return True, f"Saved endorsement linked to {parent.policy_number}."
        return True, "Saved endorsement without parent match (manual reconciliation needed)."

    def _save_policies_from_coi_summary(self, extraction_result):
        summary = extraction_result.get("coi_summary") or {}
        group_result = group_coi_summary_policies(summary)
        saved_count = 0
        updated_count = 0
        skipped_count = group_result.skipped_count

        for policy_number, rows in group_result.grouped.items():
            policy_payload = build_coi_summary_extraction_payload(
                policy_number,
                rows,
                summary,
                extraction_result,
            )
            success, msg = self._save_single_extraction_payload(policy_payload)
            if success and msg.startswith("Updated"):
                updated_count += 1
            elif success:
                saved_count += 1
            else:
                skipped_count += 1

        self._record_policy_event(
            "policy_coi_summary_saved",
            commit=False,
            metadata={
                "saved_count": saved_count,
                "updated_count": updated_count,
                "skipped_count": skipped_count,
            },
            count_value=saved_count + updated_count,
        )
        if saved_count == 0 and updated_count == 0:
            return False, f"COI summary save skipped. {skipped_count} entries skipped."
        return True, (
            f"COI summary processed: {saved_count} new, {updated_count} updated, {skipped_count} skipped."
        )

    def save_manual_policy_from_payload(
        self, policy_payload: dict, *, commit: bool = True
    ) -> tuple[bool, str]:
        policy_number = (policy_payload.get("policy_number") or "").strip()
        if not policy_number:
            return False, "Policy number is required."

        existing = self._queries.get_policy_by_number(policy_number)
        if existing:
            self._record_policy_event(
                "policy_save_skipped_duplicate",
                status="skipped",
                policy=existing,
                metadata={"source": "manual"},
            )
            return False, "Skipped duplicate policy number."

        try:
            policy = create_policy_from_dict(policy_payload)
            ctx = PolicySaveContext(
                source="manual",
                extraction_result=build_manual_extraction_result(policy_payload),
            )
            result = self._finalize_new_policy(policy, ctx)
            if commit:
                self.session.commit()
            return result
        except Exception as exc:
            if commit:
                self.session.rollback()
                self._record_policy_event(
                    "policy_save_failed",
                    status="failure",
                    metadata={"source": "manual", "error_class": type(exc).__name__},
                )
            raise

    def save_policy_object(self, policy: Policy, *, commit: bool = True):
        """Low-level save; prefer save_manual_policy_from_payload for UI manual entry."""
        existing = self._queries.get_policy_by_number(policy.policy_number)
        if existing:
            self._record_policy_event(
                "policy_save_skipped_duplicate",
                status="skipped",
                policy=existing,
                metadata={"source": "manual"},
            )
            return False, "Skipped duplicate policy number."

        policy_payload = {
            "policy_number": policy.policy_number,
            "carrier_name": policy.carrier_name,
            "underwriter_name": policy.underwriter_name,
            "naic_number": policy.naic_number,
            "effective_date": policy.effective_date,
            "expiration_date": policy.expiration_date,
            "insured_name": policy.insured_name,
            "business_name": policy.business_name,
            "insured_address": policy.insured_address,
            "insured_city": policy.insured_city,
            "insured_state_code": policy.insured_state_code,
            "insured_zip": policy.insured_zip,
            "premium": policy.premium,
            "policy_type": policy.policy_type,
            "account_type": policy.account_type,
            "classification_confidence": policy.classification_confidence,
            "classification_signals": ["Manual Entry"],
        }
        ctx = PolicySaveContext(
            source="manual",
            extraction_result=build_manual_extraction_result(policy_payload),
            link_customer=not policy.customer_id,
        )
        try:
            result = self._finalize_new_policy(policy, ctx, persist_attached=True)
            if commit:
                self.session.commit()
            return result
        except Exception as exc:
            if commit:
                self.session.rollback()
                self._record_policy_event(
                    "policy_save_failed",
                    status="failure",
                    metadata={"source": "manual", "error_class": type(exc).__name__},
                )
            raise

    def confirm_customer_match(self, policy_id, customer_id):
        policy = self.session.query(Policy).get(policy_id)
        if not policy:
            return
        policy.customer_id = customer_id
        resolver = CustomerResolver(self.session)
        customer = self.session.query(Customer).get(customer_id)
        if not customer:
            return
        insured_name = policy.insured_name or ""
        resolver.add_entity(
            customer,
            insured_name,
            "business"
            if any(t in insured_name.lower() for t in ["llc", "inc", "corp", "ltd"])
            else "personal",
        )
        policy.updated_at = datetime.utcnow()
        self.session.commit()
        self._record_policy_event(
            "policy_customer_match_confirmed",
            policy=policy,
            metadata={"customer_id": customer_id},
        )

    def save_with_relationship(
        self, extraction_result, related_policy_id, relationship_type, *, commit: bool = True
    ):
        saved_result = self.save_policy_from_extraction(extraction_result, commit=False)
        new_policy = self._queries.get_policy_by_number(extraction_result["policy"]["policy_number"])
        if not new_policy:
            return saved_result
        relationship = PolicyRelationship(
            policy_id=new_policy.id,
            related_policy_id=related_policy_id,
            relationship_type=relationship_type,
            confidence="confirmed",
        )
        self.session.add(relationship)
        new_policy.updated_at = datetime.utcnow()

        if relationship_type in ("canceled_replaced", "rewrite"):
            old_policy = self.session.query(Policy).get(related_policy_id)
            old_policy.policy_status = "replaced"
            old_policy.replaced_by_policy_id = new_policy.id
            old_policy.updated_at = datetime.utcnow()

        self.session.flush()
        self._transactions.record_relationship_link(relationship)
        self._record_policy_event(
            "policy_relationship_saved",
            policy=new_policy,
            commit=False,
            metadata={
                "related_policy_id": related_policy_id,
                "relationship_type": relationship_type,
            },
        )
        if commit:
            self.session.commit()
        return saved_result

    def update_policy(
        self,
        policy: Policy,
        updated_data: dict,
        *,
        expected_version: int | None = None,
        commit: bool = True,
    ):
        try:
            return self._update_policy_impl(
                policy,
                updated_data,
                expected_version=expected_version,
                commit=commit,
            )
        except StaleDataError as exc:
            stale_error = StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            )
            if commit:
                self.session.rollback()
                self._record_policy_event(
                    "policy_manual_update_failed",
                    status="failure",
                    policy=policy,
                    metadata={"source": "manual", "error_class": type(stale_error).__name__},
                )
            raise stale_error from exc
        except Exception as exc:
            if commit:
                self.session.rollback()
                self._record_policy_event(
                    "policy_manual_update_failed",
                    status="failure",
                    policy=policy,
                    metadata={"source": "manual", "error_class": type(exc).__name__},
                )
            raise

    def _update_policy_impl(
        self,
        policy: Policy,
        updated_data: dict,
        *,
        expected_version: int | None,
        commit: bool,
    ):
        current_version = cast(int, policy.version)
        if expected_version is not None and current_version != expected_version:
            raise StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            )

        history_svc = HistoryService(self.session)

        if any(k in updated_data for k in ("policy", "vehicles", "drivers", "coverages", "additional_interests")):
            final_payload = updated_data
        else:
            final_payload = {"policy": updated_data}

        normalize_policy_naic_fields(final_payload.setdefault("policy", {}), policy)

        is_changed, changes, collection_changes = history_svc.compare_and_record(
            policy, final_payload, source="Manual_Edit", event_type="MANUAL_EDIT"
        )

        if is_changed:
            if (
                policy.document_type == "application"
                and "status" in (final_payload.get("policy") or {})
            ):
                policy.policy_status = str(policy.status or "").casefold()
            policy.version = current_version + 1
            premium_changed = any(change.get("field") == "premium" for change in changes)
            if premium_changed:
                policy.premium_source = PREMIUM_SOURCE_MANUAL
                amount, currency = parse_premium_parts(policy.premium)
                policy.premium_amount = amount or None
                policy.premium_currency = currency or None

            sync_policy_collections_from_dict(policy, final_payload, collection_changes)

            policy.updated_at = datetime.utcnow()
            self._sync_enterprise_after_policy_change(
                policy,
                final_payload,
                source="manual_edit",
                changes=changes,
            )
            self._record_policy_event(
                "policy_manual_updated",
                policy=policy,
                metadata={
                    "changes": len(changes),
                    "changed_fields": [change.get("field") for change in changes],
                    "collection_changes": collection_changes,
                },
                commit=False,
            )
            self.session.flush()
            if commit:
                self.session.commit()
            return True, f"Updated ({len(changes)} changes logged)."

        self._record_policy_event(
            "policy_manual_update_noop",
            status="skipped",
            policy=policy,
            commit=False,
        )
        if commit:
            self.session.commit()
        return True, "No changes detected."

    def update_vehicle_collection(
        self,
        policy: Policy,
        vehicles: list[dict],
        *,
        expected_version: int,
        commit: bool = True,
    ):
        """Replace only the vehicle collection under policy-level concurrency."""
        return self.update_policy(
            policy,
            {"vehicles": vehicles},
            expected_version=expected_version,
            commit=commit,
        )

    def update_driver_collection(
        self,
        policy: Policy,
        drivers: list[dict],
        *,
        expected_version: int,
        commit: bool = True,
    ):
        """Replace only the driver collection under policy-level concurrency."""
        return self.update_policy(
            policy,
            {"drivers": drivers},
            expected_version=expected_version,
            commit=commit,
        )

    def update_coverage_collection(
        self,
        policy: Policy,
        coverages: list[dict],
        *,
        expected_version: int,
        commit: bool = True,
    ):
        """Replace only the coverage collection under policy-level concurrency."""
        return self.update_policy(
            policy,
            {"coverages": coverages},
            expected_version=expected_version,
            commit=commit,
        )

    def update_additional_interest_collection(
        self,
        policy: Policy,
        additional_interests: list[dict],
        *,
        expected_version: int,
        commit: bool = True,
    ):
        """Replace only additional interests under policy-level concurrency."""
        return self.update_policy(
            policy,
            {"additional_interests": additional_interests},
            expected_version=expected_version,
            commit=commit,
        )

    def delete_policy(
        self,
        policy: Policy,
        *,
        expected_version: int | None = None,
        commit: bool = True,
    ):
        customer_id = policy.customer_id
        policy_number = policy.policy_number
        policy_id = int(policy.id)
        if expected_version is not None and int(policy.version) != expected_version:
            raise StaleVersionError("This policy changed after deletion was opened. Reload and try again.")
        if self.session.query(Policy).filter(Policy.replaced_by_policy_id == policy_id).count():
            raise StaleVersionError("Another policy identifies this policy as its replacement. Remove that link first.")
        try:
            for model in (Document, ExtractionRun, COIEmailOperation):
                self.session.query(model).filter(model.policy_id == policy_id).update(
                    {model.policy_id: None},
                    synchronize_session=False,
                )
            self.session.delete(policy)
            self.session.flush()
            customer_cleanup = delete_orphan_customer_if_safe(self.session, customer_id)
            self._record_policy_event(
                "policy_deleted",
                policy=policy,
                metadata={"source": "manual"},
                commit=False,
            )
            if commit:
                self.session.commit()
        except StaleDataError as exc:
            if commit:
                self.session.rollback()
            raise StaleVersionError(
                "This policy changed while deletion was in progress. Reload and try again."
            ) from exc
        except Exception as exc:
            if commit:
                self.session.rollback()
                self.record_policy_delete_failure(type(exc).__name__)
            raise
        return {
            "deleted_policy_number": policy_number,
            "customer_cleanup": customer_cleanup,
        }

    def record_policy_delete_failure(self, error_class: str, *, commit: bool = True) -> None:
        self._record_policy_event(
            "policy_delete_failed",
            status="failure",
            metadata={"source": "manual", "error_class": error_class},
            commit=commit,
        )
