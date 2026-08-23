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
    flatten_reviewed_coi_summary,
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
from core.application.identity_service import IdentityService, ReviewIdentityDecision
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_transactions import PolicyTransactionService
from core.customer_resolver import CustomerResolver
from core.logger import logger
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
        self._last_persisted_document: Document | None = None

    @property
    def _identity(self) -> IdentityService:
        if self._identity_svc is None:
            self._identity_svc = IdentityService(self.session, actor=self.actor)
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
        return IdentityService(self.session, actor=self.actor).resolve_customer_assignment(
            policy_id=policy_id,
            customer_id=customer_id,
            account_id=account_id,
            expected_version=expected_version,
            idempotency_key=idempotency_key,
            tenant_id=tenant_id,
            correlation_id=correlation_id,
            create_first_name=create_first_name,
            create_last_name=create_last_name,
            create_separate_account=create_separate_account,
        )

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
        review_identity: ReviewIdentityDecision | None = None,
    ) -> tuple[bool, str | None]:
        insured_name = self._insured_name_from_payload(policy, extraction_result)
        if not insured_name:
            return (
                False,
                "Cannot save policy without a named insured. Enter the insured name before saving.",
            )

        is_commercial = self._is_commercial_payload(policy, extraction_result)
        decision = review_identity or ReviewIdentityDecision.from_payload(extraction_result)
        if decision.has_decision:
            return self._identity.apply_review_identity(
                policy=policy,
                confirm_customer_id=decision.confirm_customer_id,
                deny_customer_match=decision.deny_customer_match,
                create_customer_name=decision.create_customer_name,
                extraction_result=extraction_result,
            )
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
    ) -> Document | None:
        document = self._provenance.persist_extraction_document(
            policy,
            extraction_result,
            source_channel=source_channel,
        )
        self._last_persisted_document = document
        return document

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
                review_identity=ctx.review_identity,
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

    def _save_single_extraction_payload(
        self,
        extraction_result,
        review_identity: ReviewIdentityDecision | None = None,
    ):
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
                return (
                    False,
                    "Cannot create a new policy with the same policy number. Edit the policy number or update the existing policy.",
                )
            return self._handle_policy_update(
                existing,
                new_policy,
                extraction_result,
                review_identity=review_identity,
            )

        ctx = PolicySaveContext(
            source="extraction",
            extraction_result=extraction_result,
            review_identity=review_identity,
        )
        return self._finalize_new_policy(new_policy, ctx)

    def _handle_policy_update(
        self,
        existing,
        new_policy,
        extraction_result,
        review_identity: ReviewIdentityDecision | None = None,
    ):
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
                review_identity=review_identity,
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
            review_identity=review_identity,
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

    def save_policy_from_extraction(
        self,
        extraction_result,
        *,
        commit: bool = True,
        review_identity: ReviewIdentityDecision | None = None,
    ):
        """Save extraction data; direct callers commit, UoW callers own transaction."""
        try:
            result = self._save_policy_from_extraction_impl(
                extraction_result,
                review_identity=review_identity,
            )
            if commit:
                self.session.commit()
            return result
        except Exception as exc:
            if commit:
                self.session.rollback()
            logger.warning(
                "Extraction policy save failed ({})",
                type(exc).__name__,
            )
            raise

    def _persist_reviewed_extraction(
        self,
        extraction_result,
        *,
        review_identity: ReviewIdentityDecision | None = None,
    ) -> tuple[bool, str, Policy | None, Document | None]:
        """Reviewed dual-write seam: persist projection and return the exact document."""
        self._last_persisted_document = None
        success, message = self._save_policy_from_extraction_impl(
            extraction_result,
            review_identity=review_identity,
        )
        policy = None
        if success:
            policy_number = (extraction_result.get("policy") or {}).get("policy_number")
            if policy_number:
                policy = self._queries.get_policy_by_number(policy_number)
        return success, message, policy, self._last_persisted_document

    def _save_policy_from_extraction_impl(
        self,
        extraction_result,
        review_identity: ReviewIdentityDecision | None = None,
    ):
        self._enforce_application_active_status(extraction_result)
        if extraction_result.get("policy_data_source") == "endorsement_summary":
            return self.save_endorsement_from_extraction(extraction_result, commit=False)
        # Reviewed saves always carry _duplicate_action. Keep the operator-edited
        # policy block instead of replaying raw COI-summary rows.
        if extraction_result.get("_duplicate_action"):
            extraction_result = flatten_reviewed_coi_summary(extraction_result)
        extraction_result["_related_policy_candidates"] = self._queries.find_related_policies(extraction_result)
        if (
            extraction_result.get("policy_data_source") == "coi_summary"
            and extraction_result.get("coi_summary", {}).get("policies")
            and not extraction_result.get("_duplicate_action")
        ):
            return self._save_policies_from_coi_summary(extraction_result)
        return self._save_single_extraction_payload(
            extraction_result,
            review_identity=review_identity,
        )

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
        skip_reasons: list[str] = []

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
                skip_reasons.append(msg or "Unknown skip reason.")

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
            detail = skip_reasons[0] if skip_reasons else "No savable policy rows."
            return False, f"COI summary save skipped. {skipped_count} entries skipped. {detail}"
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
        self,
        extraction_result,
        related_policy_id,
        relationship_type,
        *,
        commit: bool = True,
        review_identity: ReviewIdentityDecision | None = None,
    ):
        saved_result = self.save_policy_from_extraction(
            extraction_result,
            commit=False,
            review_identity=review_identity,
        )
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
