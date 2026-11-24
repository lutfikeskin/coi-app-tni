"""Policy write/persistence service."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, cast

import pandas as pd
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from core.application.canonical_policy_writer import (
    CHANGE_KIND_COI_INTEREST_ADDED,
    CHANGE_KIND_ISSUANCE,
    CHANGE_KIND_MANUAL_EDIT,
    CHANGE_KIND_PREMIUM_SYNC,
    CHANGE_KIND_RE_EXTRACTION,
    CanonicalProjectionResult,
    UnsuccessfulProjectionError,
)
from core.application.coi_summary_save import (
    flatten_reviewed_coi_summary,
    prepare_single_policy_extraction,
)
from core.application.document_provenance import DocumentProvenanceService
from core.application.errors import (
    ApplicationValidationError,
    ConflictError,
    StaleVersionError,
)
from core.application.extraction_runs import ExtractionRunService
from core.application.identity_service import IdentityService, ReviewIdentityDecision
from core.application.policy_collection_sync import sync_policy_collections_from_dict
from core.application.policy_drafts import (
    ApplyPolicyDraftCommand,
    ApplyPolicyDraftTarget,
    PolicyDraftApplicationService,
    write_savepoint,
)
from core.application.policy_factory import (
    create_policy_from_dict,
    normalize_policy_data,
    prepare_extraction_candidate,
)
from core.application.policy_lifecycle import (
    DEFAULT_TENANT_ID,
    PolicyLifecycleService,
    sync_policy_status_fields,
)
from core.application.policy_normalization import validate_extraction_candidate
from core.application.policy_query import PolicyQueryService
from core.application.policy_service_support import (
    CRITICAL_CONFIDENCE_FIELDS,
    RECOMMENDED_FOR_COI,
    RELATIONSHIP_CANDIDATE_LIMIT,
    RELATIONSHIP_SCORE_THRESHOLD,
    REQUIRED_FOR_COI,
    build_manual_extraction_result,
    clean_text,
    compute_completeness_score,
    delete_orphan_customer_if_safe,
    record_policy_event,
)
from core.application.policy_transactions import PolicyTransactionService
from core.audit import AuditActor, AuditService
from core.canonical_policy import (
    SOURCE_KIND_DOCUMENT,
    SOURCE_KIND_IMPORT,
    SOURCE_KIND_MANUAL,
    SourceProvenance,
    draft_from_normalized_payload,
    snapshot_from_policy_projection,
    snapshot_to_policy_projection,
)
from core.collection_compare import additional_interest_compare_sig
from core.customer_resolver import CustomerResolver
from core.database import (
    AccountAssignmentDecision,
    COIEmailOperation,
    Customer,
    Document,
    ExtractionRun,
    Party,
    Policy,
    PolicyEndorsement,
    PolicyRelationship,
    PolicyTerm,
)
from core.history_service import HistoryService
from core.insured_entity import is_organization_name
from core.logger import logger
from core.premium_metadata import (
    PREMIUM_SOURCE_BITRIX,
    PREMIUM_SOURCE_MANUAL,
    parse_premium_parts,
)
from core.telemetry import TelemetryService, private_hash
from utils.naic_utils import normalize_policy_naic_fields
from utils.policy_number_utils import normalize_policy_number_for_matching
from utils.vehicle_display import normalize_vehicle_record


class PolicyPersistenceService:
    """Policy write operations for UI/API callers."""

    # Operational top-level keys that may travel with a payload but are not
    # canonical policy content. Anything not listed here is excluded from the
    # sidecar, so future or malformed extraction fields cannot cross the
    # application boundary.
    _OPERATIONAL_TOP_KEYS = frozenset(
        {
            "_duplicate_action",
            "_extraction_run_id",
            "_source_document_sha256",
            "_source_filename",
            "_original_extraction_result",
            "_review_confirm_customer_id",
            "_review_deny_customer_match",
            "_review_create_customer_name",
            "policy_data_source",
            "classification",
            "audits",
            "extraction_audit",
            "compliance",
            "field_evidence",
        }
    )

    # Operational ``policy`` block keys that are not canonical scalar facts.
    # The raw ``policy_number`` is the one documented formatting exception.
    _FORMATTING_EXCEPTION = "policy_number"
    _OPERATIONAL_POLICY_KEYS = frozenset(
        {
            "policy_type",
            "document_type",
            "classification_confidence",
            "classification_signals",
            "field_confidences",
            "premium_audit_flag",
            "status",
            "policy_status",
            "customer_id",
            "account_id",
            "master_policy_number",
            "certificate_number",
            "carrier_name_confidence",
            "underwriter_name_confidence",
            "policy_number_confidence",
            "effective_date_confidence",
            "expiration_date_confidence",
            "insured_name_confidence",
            "premium_confidence",
            "liability_limit_confidence",
            "cargo_limit_confidence",
        }
    )

    _CANONICAL_COLLECTION_KEYS = frozenset(
        {"vehicles", "drivers", "coverages", "additional_interests"}
    )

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
        tenant_id: int | None = None,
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
                tenant_id=tenant_id,
            )
        existing_customer = (
            self.session.get(Customer, policy.customer_id) if policy.customer_id else None
        )
        existing_party = (
            self.session.get(Party, existing_customer.party_id)
            if existing_customer is not None and existing_customer.party_id
            else None
        )
        if (
            is_commercial
            and existing_customer is not None
            and (
                is_organization_name(existing_customer.full_name or "")
                or (existing_party is not None and existing_party.party_type != "person")
            )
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

    def _sync_policy_lifecycle(
        self,
        policy: Policy,
        *,
        tenant_id: int | None = None,
    ) -> None:
        self._lifecycle.ensure_master_and_term(policy, tenant_id=tenant_id)

    @staticmethod
    def _resolve_payload_tenant_id(payload: Mapping[str, Any]) -> int:
        raw = payload.get("tenant_id")
        if raw is None:
            for block_key in ("policy", "endorsement"):
                block = payload.get(block_key)
                if isinstance(block, Mapping) and block.get("tenant_id") is not None:
                    raw = block.get("tenant_id")
                    break
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            return raw
        return DEFAULT_TENANT_ID

    def _sync_document_provenance(
        self,
        policy: Policy,
        extraction_result: dict,
        *,
        source_channel: str = "extraction",
        tenant_id: int | None = None,
    ) -> Document | None:
        document = self._provenance.persist_extraction_document(
            policy,
            extraction_result,
            source_channel=source_channel,
            tenant_id=tenant_id,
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

    def _save_single_extraction_payload(
        self,
        extraction_result,
        review_identity: ReviewIdentityDecision | None = None,
        prepared_preview: dict | None = None,
    ) -> tuple[bool, str]:
        payload_tenant_id = self._resolve_payload_tenant_id(extraction_result)
        duplicate_result = self._queries.detect_duplicate_for_extraction(
            extraction_result,
            include_policy=True,
            tenant_id=payload_tenant_id,
        )
        existing = (
            duplicate_result.get("_policy_object")
            if duplicate_result.get("status")
            in {"exact_policy_match", "exact_number_carrier_conflict"}
            else None
        )
        duplicate_action = extraction_result.get("_duplicate_action") or "update_existing"

        if existing:
            if duplicate_action == "create_new":
                return (
                    False,
                    "Cannot create a new policy with the same policy number. Edit the policy number or update the existing policy.",
                )
            customer_before = existing.customer_id
            # An existing legacy policy must never be upgraded implicitly by a
            # normal write. Resolve only an already-linked term here; the
            # canonical writer will reject a missing revision baseline before
            # invoking projection persistence.
            if existing.policy_term_id is None:
                raise ConflictError(
                    "latest policy revision is required before updating the projection"
                )
            term = self.session.get(PolicyTerm, existing.policy_term_id)
            if term is None:
                raise ConflictError(
                    "latest policy revision is required before updating the projection"
                )

        if (
            prepared_preview is not None
            and prepared_preview.get("prepared_policy_id") == (existing.id if existing else None)
            and (
                existing is None
                or prepared_preview.get("prepared_policy_version") == existing.version
            )
        ):
            canonical_payload = prepared_preview["prepared_candidate"]
        else:
            canonical_payload = prepare_extraction_candidate(extraction_result, existing)
        validate_extraction_candidate(canonical_payload)

        if existing:
            result = self._apply_canonical_write(
                canonical_payload,
                extraction_result,
                policy_term=term,
                existing_policy=existing,
                change_kind=CHANGE_KIND_RE_EXTRACTION,
                source_kind=SOURCE_KIND_DOCUMENT,
                source_system="extraction",
                review_identity=review_identity,
            )
            if result.success and result.no_change and existing.customer_id != customer_before:
                return True, "Updated customer assignment without policy changes."
            return self._result_tuple_from_canonical(result, updated=True)

        new_policy = create_policy_from_dict(
            self._flatten_payload_to_policy_dict(canonical_payload),
            canonical=True,
        )
        term = self._ensure_term(new_policy, tenant_id=payload_tenant_id)
        result = self._apply_canonical_write(
            canonical_payload,
            extraction_result,
            policy_term=term,
            change_kind=CHANGE_KIND_ISSUANCE,
            source_kind=SOURCE_KIND_DOCUMENT,
            source_system="extraction",
            review_identity=review_identity,
        )
        return self._result_tuple_from_canonical(result, updated=False)

    def save_policy_from_extraction(
        self,
        extraction_result,
        *,
        commit: bool = True,
        review_identity: ReviewIdentityDecision | None = None,
        prepared_preview: dict | None = None,
    ):
        """Save extraction data; direct callers commit, UoW callers own transaction."""
        try:
            # The nested transaction covers term/master creation for a new
            # policy as well as the canonical projection/revision write.
            with write_savepoint(self.session):
                result = self._save_policy_from_extraction_impl(
                    extraction_result,
                    review_identity=review_identity,
                    prepared_preview=prepared_preview,
                )
            if commit:
                self.session.commit()
            return result
        except UnsuccessfulProjectionError as exc:
            if commit:
                self.session.rollback()
            return False, exc.message or str(exc) or "Policy projection failed."
        except Exception as exc:
            if commit:
                self.session.rollback()
            logger.warning(
                "Extraction policy save failed ({})",
                type(exc).__name__,
            )
            raise

    def _save_policy_from_extraction_impl(
        self,
        extraction_result,
        review_identity: ReviewIdentityDecision | None = None,
        prepared_preview: dict | None = None,
    ):
        self._enforce_application_active_status(extraction_result)
        if extraction_result.get("policy_data_source") == "endorsement_summary":
            return self.save_endorsement_from_extraction(extraction_result, commit=False)
        # Reviewed saves always carry _duplicate_action. Keep the operator-edited
        # policy block instead of replaying raw COI-summary rows.
        if extraction_result.get("_duplicate_action"):
            extraction_result = flatten_reviewed_coi_summary(extraction_result)
        else:
            extraction_result = prepare_single_policy_extraction(extraction_result)
        extraction_result["_related_policy_candidates"] = self._queries.find_related_policies(
            extraction_result
        )
        return self._save_single_extraction_payload(
            extraction_result,
            review_identity=review_identity,
            prepared_preview=prepared_preview,
        )

    def save_endorsement_from_extraction(self, extraction_result, *, commit: bool = True):
        endorsement = extraction_result.get("endorsement") or {}
        parent_policy_number = clean_text(endorsement.get("parent_policy_number"))
        if not parent_policy_number:
            return False, "Endorsement missing parent policy number."

        payload_tenant_id = self._resolve_payload_tenant_id(extraction_result)
        parent = self._queries.get_policy_by_number(
            parent_policy_number,
            tenant_id=payload_tenant_id,
        )
        endorsement_tenant_id = (
            int(parent.tenant_id)
            if parent is not None and parent.tenant_id is not None
            else payload_tenant_id
        )
        effective_raw = endorsement.get("effective_date")
        effective_dt = pd.to_datetime(effective_raw, errors="coerce")
        endorsement_row = PolicyEndorsement(
            tenant_id=endorsement_tenant_id,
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
            self._sync_policy_lifecycle(parent, tenant_id=endorsement_tenant_id)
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
                "parent_policy_hash": private_hash(parent_policy_number),
            },
        )
        if commit:
            self.session.commit()
        if parent:
            return True, f"Saved endorsement linked to {parent.policy_number}."
        return True, "Saved endorsement without parent match (manual reconciliation needed)."

    def save_manual_policy_from_payload(
        self, policy_payload: dict, *, commit: bool = True
    ) -> tuple[bool, str]:
        policy_number = (policy_payload.get("policy_number") or "").strip()
        if not policy_number:
            return False, "Policy number is required."

        payload_tenant_id = self._resolve_payload_tenant_id(policy_payload)
        existing = self._queries.get_policy_by_number(
            policy_number,
            tenant_id=payload_tenant_id,
            effective_date=policy_payload.get("effective_date"),
            expiration_date=policy_payload.get("expiration_date"),
            master_policy_number=policy_payload.get("master_policy_number"),
            certificate_number=policy_payload.get("certificate_number"),
        )
        if existing:
            self._record_policy_event(
                "policy_save_skipped_duplicate",
                status="skipped",
                policy=existing,
                metadata={"source": "manual"},
            )
            return False, "Skipped duplicate policy number."

        try:
            with write_savepoint(self.session):
                extraction_result = build_manual_extraction_result(policy_payload)
                canonical_payload = normalize_policy_data(extraction_result, skip_nhtsa=True)
                normalize_policy_naic_fields(canonical_payload.setdefault("policy", {}), None)
                new_policy = create_policy_from_dict(
                    self._flatten_payload_to_policy_dict(canonical_payload),
                    canonical=True,
                )
                term = self._ensure_term(new_policy, tenant_id=payload_tenant_id)
                result = self._apply_canonical_write(
                    canonical_payload,
                    extraction_result,
                    policy_term=term,
                    change_kind=CHANGE_KIND_ISSUANCE,
                    source_kind=SOURCE_KIND_MANUAL,
                    source_system="manual",
                )
                if not result.success:
                    return False, result.message or ""
            if commit:
                self.session.commit()
            return True, "Saved policy manually."
        except UnsuccessfulProjectionError as exc:
            if commit:
                self.session.rollback()
            return False, exc.message or str(exc) or "Policy projection failed."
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
        policy_tenant_id = (
            int(policy.tenant_id) if policy.tenant_id is not None else DEFAULT_TENANT_ID
        )
        existing = self._queries.get_policy_by_number(
            policy.policy_number,
            tenant_id=policy_tenant_id,
            effective_date=policy.effective_date,
            expiration_date=policy.expiration_date,
            master_policy_number=policy.master_policy_number,
            certificate_number=policy.certificate_number,
        )
        if existing:
            self._record_policy_event(
                "policy_save_skipped_duplicate",
                status="skipped",
                policy=existing,
                metadata={"source": "manual"},
            )
            return False, "Skipped duplicate policy number."

        try:
            with write_savepoint(self.session):
                extraction_result = self._extraction_result_from_policy_object(policy)
                canonical_payload = normalize_policy_data(extraction_result, skip_nhtsa=True)
                normalize_policy_naic_fields(canonical_payload.setdefault("policy", {}), None)
                new_policy = create_policy_from_dict(
                    self._flatten_payload_to_policy_dict(canonical_payload),
                    canonical=True,
                )
                term = self._ensure_term(new_policy, tenant_id=policy_tenant_id)
                result = self._apply_canonical_write(
                    canonical_payload,
                    extraction_result,
                    policy_term=term,
                    change_kind=CHANGE_KIND_ISSUANCE,
                    source_kind=SOURCE_KIND_MANUAL,
                    source_system="manual",
                )
                if not result.success:
                    return False, result.message or ""
            if commit:
                self.session.commit()
            return True, "Saved policy manually."
        except UnsuccessfulProjectionError as exc:
            if commit:
                self.session.rollback()
            return False, exc.message or str(exc) or "Policy projection failed."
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
        with write_savepoint(self.session):
            saved_result = self.save_policy_from_extraction(
                extraction_result,
                commit=False,
                review_identity=review_identity,
            )
            policy_block = extraction_result.get("policy") or {}
            new_policy = self._queries.get_policy_by_number(
                policy_block.get("policy_number"),
                tenant_id=self._resolve_payload_tenant_id(extraction_result),
                effective_date=policy_block.get("effective_date"),
                expiration_date=policy_block.get("expiration_date"),
                master_policy_number=policy_block.get("master_policy_number"),
                certificate_number=policy_block.get("certificate_number"),
            )
            if not new_policy:
                return saved_result
            relationship = PolicyRelationship(
                tenant_id=int(new_policy.tenant_id)
                if new_policy.tenant_id is not None
                else DEFAULT_TENANT_ID,
                policy_id=new_policy.id,
                related_policy_id=related_policy_id,
                relationship_type=relationship_type,
                confidence="confirmed",
            )
            self.session.add(relationship)
            new_policy.updated_at = datetime.utcnow()

            if relationship_type in ("canceled_replaced", "rewrite"):
                old_policy = self.session.query(Policy).get(related_policy_id)
                if old_policy is not None:
                    sync_policy_status_fields(old_policy, policy_status="replaced")
                    old_policy.replaced_by_policy_id = new_policy.id
                    old_policy.updated_at = datetime.utcnow()
                    if old_policy.policy_master_id and old_policy.policy_term_id:
                        self._sync_policy_lifecycle(old_policy)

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
        # Lifecycle state is not part of CanonicalPolicySnapshot v1. Reject it
        # outside the savepoint/error-event path so authority violations cannot
        # mutate the projection or leave audit/telemetry side effects.
        self._reject_lifecycle_status_change(policy, updated_data)
        try:
            with write_savepoint(self.session):
                result = self._update_policy_impl(
                    policy,
                    updated_data,
                    expected_version=expected_version,
                    commit=False,
                )
            if commit:
                self.session.commit()
            return result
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
        except ConflictError:
            # Baseline and authority conflicts are fail-closed guards, not
            # successful manual operations. Do not create a failure event
            # after rollback: commit=True and commit=False must leave the
            # caller-visible write surface untouched.
            if commit:
                self.session.rollback()
            raise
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

    @staticmethod
    def _reject_lifecycle_status_change(policy: Policy, updated_data: Mapping[str, Any]) -> None:
        nested_policy_data = updated_data.get("policy")
        lifecycle_mappings = [updated_data]
        if isinstance(nested_policy_data, Mapping):
            lifecycle_mappings.append(nested_policy_data)

        for policy_data in lifecycle_mappings:
            has_status_change = (
                "status" in policy_data and policy_data["status"] != policy.status
            ) or (
                "policy_status" in policy_data
                and str(policy_data["policy_status"] or "").casefold()
                != str(policy.policy_status or "").casefold()
            )
            if has_status_change:
                raise ApplicationValidationError(
                    "lifecycle status edits must use the policy lifecycle authority"
                )

    def _update_policy_impl(
        self,
        policy: Policy,
        updated_data: dict,
        *,
        expected_version: int | None,
        commit: bool,
    ) -> tuple[bool, str]:
        self._reject_lifecycle_status_change(policy, updated_data)
        current_version = cast(int, policy.version)
        if expected_version is not None and current_version != expected_version:
            raise StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            )
        database_version = (
            self.session.query(Policy.version).filter(Policy.id == policy.id).scalar()
        )
        if database_version is None:
            raise StaleVersionError("This policy no longer exists. Reload and try again.")
        if int(database_version) != current_version:
            raise StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            )

        # A normal canonical-content update cannot enter revision authority
        # from a legacy policy. The deployment-time M5 backfill is the only
        # supported way to create that baseline.
        if policy.policy_term_id is None:
            raise ConflictError("latest policy revision is required before updating the projection")

        if any(
            k in updated_data
            for k in ("policy", "vehicles", "drivers", "coverages", "additional_interests")
        ):
            final_payload = dict(updated_data)
        else:
            final_payload = {"policy": dict(updated_data)}

        policy_block = final_payload.setdefault("policy", {})
        normalize_policy_naic_fields(policy_block, policy)
        if "premium" in policy_block:
            policy_block["premium_amount"], policy_block["premium_currency"] = parse_premium_parts(
                policy_block["premium"]
            )

        term = self.session.get(PolicyTerm, policy.policy_term_id)
        if term is None:
            raise ConflictError("latest policy revision is required before updating the projection")
        sidecar = self._manual_sidecar_from_policy(policy, overlay=final_payload)
        canonical_payload = self._build_full_canonical_payload_from_policy(
            policy,
            term,
            overlay=final_payload,
            source_kind=SOURCE_KIND_MANUAL,
            source_system="manual_edit",
        )
        result = self._apply_canonical_write(
            canonical_payload,
            sidecar,
            policy_term=term,
            existing_policy=policy,
            change_kind=CHANGE_KIND_MANUAL_EDIT,
            source_kind=SOURCE_KIND_MANUAL,
            source_system="manual_edit",
        )
        if not result.success:
            return False, result.message or ""
        if result.no_change:
            self._record_policy_event(
                "policy_manual_update_noop",
                status="skipped",
                policy=policy,
                commit=False,
            )
            if commit:
                self.session.commit()
            return True, "No changes detected."
        if commit:
            self.session.commit()
        return True, "Updated."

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
            raise StaleVersionError(
                "This policy changed after deletion was opened. Reload and try again."
            )
        if self.session.query(Policy).filter(Policy.replaced_by_policy_id == policy_id).count():
            raise StaleVersionError(
                "Another policy identifies this policy as its replacement. Remove that link first."
            )
        try:
            for model in (Document, ExtractionRun, COIEmailOperation):
                self.session.query(model).filter(model.policy_id == policy_id).update(
                    {model.policy_id: None},
                    synchronize_session=False,
                )
            # Clear self-referential supersedes_id links before deleting non-nullable
            # AccountAssignmentDecision rows referencing this policy.
            self.session.query(AccountAssignmentDecision).filter(
                AccountAssignmentDecision.policy_id == policy_id
            ).update(
                {AccountAssignmentDecision.supersedes_id: None},
                synchronize_session=False,
            )
            self.session.query(AccountAssignmentDecision).filter(
                AccountAssignmentDecision.policy_id == policy_id
            ).delete(synchronize_session=False)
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

    # Canonical writer helpers ------------------------------------------------

    def _ensure_term(self, policy: Policy, *, tenant_id: int | None = None) -> PolicyTerm:
        """Ensure the policy is linked to a master/term and return the term."""
        if not policy.policy_term_id:
            self._lifecycle.ensure_master_and_term(policy, tenant_id=tenant_id)
        term = self.session.get(PolicyTerm, policy.policy_term_id)
        if term is None:
            raise ValueError("policy term could not be established")
        return term

    def _apply_canonical_write(
        self,
        canonical_payload: Mapping[str, Any],
        sidecar: Mapping[str, Any],
        *,
        policy_term: PolicyTerm,
        existing_policy: Policy | None = None,
        change_kind: str,
        source_kind: str = SOURCE_KIND_IMPORT,
        source_system: str = "extraction",
        review_identity: ReviewIdentityDecision | None = None,
        correlation_id: str | None = None,
        effective_at: datetime | None = None,
    ) -> CanonicalProjectionResult:
        """Route a canonical full-replacement payload through the canonical writer."""
        tenant_id = int(policy_term.tenant_id)
        # Normalization intentionally returns only canonical content. Carry the
        # small, already-allowlisted provenance fields from the sidecar so the
        # revision and document link retain source identity without allowing
        # operational payload fields to cross the canonical boundary.
        draft_payload = dict(canonical_payload)
        for key in ("_extraction_run_id", "_source_document_sha256"):
            if key not in draft_payload and key in sidecar:
                draft_payload[key] = sidecar[key]
        draft = self._draft_from_canonical_payload(
            draft_payload,
            tenant_id=tenant_id,
            source_kind=source_kind,
            source_system=source_system,
            correlation_id=correlation_id,
        )
        normalized_sidecar = dict(sidecar)
        sidecar_policy = sidecar.get("policy") or {}
        merged_policy = {**sidecar_policy, **(canonical_payload.get("policy") or {})}
        if self._FORMATTING_EXCEPTION in merged_policy:
            merged_policy[self._FORMATTING_EXCEPTION] = self._policy_number_as_written(
                sidecar_policy, merged_policy[self._FORMATTING_EXCEPTION]
            )
        normalized_sidecar["policy"] = merged_policy
        sidecar = self._operational_sidecar(
            normalized_sidecar,
            allow_assignments=source_system != "extraction",
        )
        if source_system == "extraction":
            sidecar["extraction_extras"] = canonical_payload.get("extraction_extras")
        projection_callback = self._canonical_projection_callback(
            sidecar=sidecar,
            policy_term=policy_term,
            existing_policy=existing_policy,
            review_identity=review_identity,
            source=source_system,
        )

        def _no_op_callback() -> CanonicalProjectionResult:
            # Canonical no-ops may still carry an explicit customer decision
            # from extraction review. Apply only that noncanonical identity
            # operation; never run the full projection callback.
            if existing_policy is not None and source_system == "extraction":
                if review_identity is not None and review_identity.has_decision:
                    resolver = CustomerResolver(self.session)
                    ok, error_message = self._link_customer_from_extraction(
                        existing_policy,
                        dict(sidecar),
                        resolver=resolver,
                        review_identity=review_identity,
                        tenant_id=tenant_id,
                    )
                    if not ok:
                        return CanonicalProjectionResult(
                            success=False,
                            message=error_message or "",
                        )
                    self._sync_identity_bridge(existing_policy, dict(sidecar))
                run_id = sidecar.get("_extraction_run_id")
                if isinstance(run_id, int) and not isinstance(run_id, bool) and run_id > 0:
                    source_hash = sidecar.get("_source_document_sha256")
                    document = None
                    if source_hash:
                        document = (
                            self.session.query(Document)
                            .filter_by(
                                policy_id=existing_policy.id,
                                sha256=str(source_hash),
                            )
                            .order_by(Document.id.desc())
                            .first()
                        )
                    ExtractionRunService(self.session, actor=self.actor).record_noop_match(
                        run_id,
                        policy_id=int(existing_policy.id),
                        document_id=(int(document.id) if document is not None else None),
                        commit=False,
                    )
                self.session.flush()
            return CanonicalProjectionResult(
                success=True,
                message="No changes detected.",
                policy=existing_policy,
                no_change=True,
            )

        target = ApplyPolicyDraftTarget(
            policy_term_id=int(policy_term.id),
            existing_policy_id=int(existing_policy.id) if existing_policy is not None else None,
        )
        return PolicyDraftApplicationService(self.session, actor=self.actor).apply(
            ApplyPolicyDraftCommand(
                draft=draft,
                target=target,
                change_kind=change_kind,
                effective_at=effective_at,
            ),
            projection_callback,
            no_op_callback=_no_op_callback,
        )

    @classmethod
    def _policy_number_as_written(
        cls, sidecar_policy: Mapping[str, Any], canonical_number: Any
    ) -> Any:
        """The policy number to store on the policy.

        A payload rebuilt from the canonical snapshot carries the number in its
        matching form (letters and digits only). When the sidecar has the number
        as written and it is the same number, keep it, so an edit, a Bitrix
        premium import or a COI never rewrites "CA-7713042-05" as "CA771304205".
        A different number is never taken from the sidecar.
        """
        written = sidecar_policy.get(cls._FORMATTING_EXCEPTION)
        if not isinstance(written, str) or not written.strip():
            return canonical_number
        if normalize_policy_number_for_matching(written) != normalize_policy_number_for_matching(
            canonical_number
        ):
            return canonical_number
        return written

    def _operational_sidecar(
        self,
        payload: Mapping[str, Any],
        *,
        allow_assignments: bool = False,
    ) -> dict[str, Any]:
        """Return the explicitly allowlisted noncanonical extraction metadata."""
        sidecar: dict[str, Any] = {}
        for key in self._OPERATIONAL_TOP_KEYS:
            if key in payload:
                sidecar[key] = copy.deepcopy(payload[key])

        raw_policy = payload.get("policy") or {}
        sidecar_policy: dict[str, Any] = {}
        if self._FORMATTING_EXCEPTION in raw_policy:
            sidecar_policy[self._FORMATTING_EXCEPTION] = raw_policy[self._FORMATTING_EXCEPTION]
        for key in self._OPERATIONAL_POLICY_KEYS:
            if key in {"customer_id", "account_id"} and not allow_assignments:
                continue
            if key in raw_policy:
                sidecar_policy[key] = copy.deepcopy(raw_policy[key])
        sidecar["policy"] = sidecar_policy
        return sidecar

    def _draft_from_canonical_payload(
        self,
        canonical_payload: Mapping[str, Any],
        *,
        tenant_id: int,
        source_kind: str,
        source_system: str,
        correlation_id: str | None = None,
    ):
        provenance = SourceProvenance(
            source_kind=source_kind,
            source_system=source_system,
            occurred_at=datetime.utcnow().isoformat(),
            actor_user_id=self.actor.user_id if self.actor is not None else None,
            correlation_id=correlation_id,
            document_type=(canonical_payload.get("classification") or {}).get("document_type"),
            extraction_run_id=canonical_payload.get("_extraction_run_id"),
            source_document_sha256=canonical_payload.get("_source_document_sha256"),
        )
        return draft_from_normalized_payload(
            canonical_payload,
            source=provenance,
            tenant_id=tenant_id,
        )

    def _canonical_projection_callback(
        self,
        *,
        sidecar: Mapping[str, Any],
        policy_term: PolicyTerm,
        existing_policy: Policy | None,
        review_identity: ReviewIdentityDecision | None,
        source: str,
    ):
        def _callback(canonical_projection: Mapping[str, Any]) -> CanonicalProjectionResult:
            return self._persist_canonical_projection(
                canonical_projection,
                self._apply_canonical_projection_to_sidecar(canonical_projection, sidecar),
                policy_term=policy_term,
                existing_policy=existing_policy,
                review_identity=review_identity,
                source=source,
                record_transaction=False,
            )

        return _callback

    def _persist_canonical_projection(
        self,
        canonical_projection: Mapping[str, Any],
        sidecar: Mapping[str, Any],
        *,
        policy_term: PolicyTerm,
        existing_policy: Policy | None = None,
        review_identity: ReviewIdentityDecision | None = None,
        source: str = "extraction",
        record_transaction: bool = False,
    ) -> CanonicalProjectionResult:
        """Persist a canonical projection without creating PolicyTransaction rows."""
        # Canonical v1 writes never record PolicyTransaction rows.
        _ = record_transaction
        if existing_policy is None:
            return self._apply_canonical_new_policy(
                sidecar,
                policy_term=policy_term,
                review_identity=review_identity,
                source=source,
            )
        return self._apply_canonical_update(
            existing_policy,
            sidecar,
            policy_term=policy_term,
            review_identity=review_identity,
            source=source,
        )

    def _apply_canonical_projection_to_sidecar(
        self,
        canonical_projection: Mapping[str, Any],
        sidecar: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Merge a canonical projection with an explicitly allowlisted sidecar."""
        payload: dict[str, Any] = copy.deepcopy(dict(canonical_projection))
        canonical_policy = dict(payload.get("policy") or {})
        sidecar_policy = dict(sidecar.get("policy") or {})
        raw_policy_number = sidecar_policy.get(self._FORMATTING_EXCEPTION)
        if raw_policy_number is not None:
            canonical_policy[self._FORMATTING_EXCEPTION] = raw_policy_number
        for key, value in sidecar_policy.items():
            if key in self._OPERATIONAL_POLICY_KEYS:
                canonical_policy[key] = copy.deepcopy(value)
        payload["policy"] = canonical_policy
        for key in self._OPERATIONAL_TOP_KEYS:
            if key in sidecar:
                payload[key] = copy.deepcopy(sidecar[key])
        if "extraction_extras" in sidecar:
            payload["extraction_extras"] = sidecar["extraction_extras"]
        for key in self._CANONICAL_COLLECTION_KEYS:
            payload[key] = list(canonical_projection.get(key, []))
        payload["product_extensions"] = dict(canonical_projection.get("product_extensions", {}))
        return payload

    def _apply_canonical_new_policy(
        self,
        payload: Mapping[str, Any],
        *,
        policy_term: PolicyTerm,
        review_identity: ReviewIdentityDecision | None = None,
        source: str = "extraction",
    ) -> CanonicalProjectionResult:
        term_tenant_id = int(policy_term.tenant_id)
        flat = self._flatten_payload_to_policy_dict(payload)
        flat["tenant_id"] = term_tenant_id
        policy = create_policy_from_dict(flat, canonical=True)
        policy.tenant_id = term_tenant_id
        for child in (
            *policy.vehicles,
            *policy.drivers,
            *policy.coverages,
            *policy.additional_interests,
        ):
            child.tenant_id = term_tenant_id
        policy.policy_master_id = policy_term.policy_master_id
        policy.policy_term_id = policy_term.id
        policy.policy_number_normalized = normalize_policy_number_for_matching(policy.policy_number)
        policy.policy_data_source = flat.get("policy_data_source") or source
        policy.customer_id = flat.get("customer_id")
        policy.account_id = flat.get("account_id")

        resolver = CustomerResolver(self.session)
        ok, error_message = self._link_customer_from_extraction(
            policy,
            dict(payload),
            resolver=resolver,
            review_identity=review_identity,
            tenant_id=int(policy_term.tenant_id),
        )
        if not ok:
            return CanonicalProjectionResult(success=False, message=error_message or "")

        self._sync_identity_bridge(policy, dict(payload))
        self.session.add(policy)
        self.session.flush()
        self._sync_policy_lifecycle(policy, tenant_id=int(policy_term.tenant_id))
        self.session.flush()
        document = self._sync_document_provenance(
            policy,
            dict(payload),
            source_channel=source,
            tenant_id=int(policy_term.tenant_id),
        )
        self._record_policy_event(
            "policy_saved",
            policy=policy,
            commit=False,
            metadata={
                "source": source,
                "vehicles": len(payload.get("vehicles") or []),
                "drivers": len(payload.get("drivers") or []),
                "coverages": len(payload.get("coverages") or []),
            },
        )
        return CanonicalProjectionResult(
            success=True,
            message="Saved successfully" if source == "extraction" else "Saved policy manually.",
            policy=policy,
            document=document,
        )

    def _apply_canonical_update(
        self,
        policy: Policy,
        payload: Mapping[str, Any],
        *,
        policy_term: PolicyTerm,
        review_identity: ReviewIdentityDecision | None = None,
        source: str = "extraction",
    ) -> CanonicalProjectionResult:
        current_version = cast(int, policy.version)
        policy_block = dict(payload.get("policy") or {})
        normalize_policy_naic_fields(policy_block, policy)
        _, preview_changes, preview_collection_changes = HistoryService(
            self.session
        ).preview_changes(policy, dict(payload))
        changed_fields = [
            str(change.get("field")) for change in preview_changes if change.get("field")
        ]
        changed_fields.extend(
            name
            for name, changed in preview_collection_changes.items()
            if changed and name not in changed_fields
        )

        scalar_fields = {
            "policy_number",
            "master_policy_number",
            "certificate_number",
            "carrier_name",
            "underwriter_name",
            "naic_number",
            "effective_date",
            "expiration_date",
            "account_type",
            "insured_name",
            "business_name",
            "insured_address",
            "insured_city",
            "insured_state_code",
            "insured_zip",
            "premium",
            "premium_amount",
            "premium_currency",
            "premium_source",
            "state",
            "financial_responsibility_name",
            "policy_type",
        }
        for field in scalar_fields:
            if field not in policy_block:
                continue
            value = policy_block[field]
            if field in {"effective_date", "expiration_date"}:
                if isinstance(value, str) and value:
                    dt = pd.to_datetime(value, errors="coerce")
                    value = dt.date() if pd.notnull(dt) else None
                elif not isinstance(value, (date, type(None))):
                    value = None
            elif field in {"master_policy_number", "certificate_number"}:
                value = str(value or "").strip() or None
            setattr(policy, field, value)
        policy.policy_number_normalized = normalize_policy_number_for_matching(policy.policy_number)
        if (
            source != "extraction"
            and "account_id" in policy_block
            and policy_block["account_id"] is not None
        ):
            policy.account_id = policy_block["account_id"]
        if "policy_status" in policy_block or "status" in policy_block:
            sync_policy_status_fields(
                policy,
                policy_status=policy_block.get("policy_status"),
                status=policy_block.get("status"),
            )

        if source == "manual_edit" and "premium" in policy_block and policy.premium:
            policy.premium_source = PREMIUM_SOURCE_MANUAL
        if (
            source == "bitrix_premium_import"
            and "premium" in policy_block
            and "premium_source" not in policy_block
        ):
            policy.premium_source = PREMIUM_SOURCE_BITRIX

        policy.version = current_version + 1

        collection_changes = {
            "vehicles": True,
            "drivers": True,
            "coverages": True,
            "additional_interests": True,
        }
        sync_policy_collections_from_dict(
            policy,
            dict(payload),
            collection_changes,
            normalize_vehicles=False,
        )
        if source == "extraction" and "extraction_extras" in payload:
            previous = json.loads(policy.extraction_extras or "{}")
            incoming = json.loads(payload.get("extraction_extras") or "{}")
            for namespace in (
                "policy_data_source",
                "compliance",
                "audits",
                "extraction_audit",
                "policy_ontology",
                "vehicles_ontology",
                "coverages_ontology",
            ):
                previous.pop(namespace, None)
            incoming.pop(
                "product_extensions", None
            )  # Only the canonical payload owns this namespace.
            previous.update(incoming)
            policy.extraction_extras = json.dumps(previous, sort_keys=True)
        if "product_extensions" in payload:
            self._store_product_extensions(policy, payload.get("product_extensions"))

        # Re-extraction preserves identity unless the operator explicitly changes it.
        if source == "extraction" and review_identity is not None and review_identity.has_decision:
            resolver = CustomerResolver(self.session)
            ok, error_message = self._link_customer_from_extraction(
                policy,
                dict(payload),
                resolver=resolver,
                review_identity=review_identity,
                tenant_id=int(policy_term.tenant_id),
            )
            if not ok:
                return CanonicalProjectionResult(success=False, message=error_message or "")

        if source != "extraction" or (review_identity is not None and review_identity.has_decision):
            self._sync_identity_bridge(policy, dict(payload))
        self._sync_policy_lifecycle(policy, tenant_id=int(policy_term.tenant_id))
        self.session.flush()
        document = self._sync_document_provenance(
            policy,
            dict(payload),
            source_channel=source,
            tenant_id=int(policy_term.tenant_id),
        )
        policy.updated_at = datetime.utcnow()

        event_name = "policy_manual_updated" if source == "manual_edit" else "policy_updated"
        self._record_policy_event(
            event_name,
            policy=policy,
            commit=False,
            metadata={
                "source": source,
                "changed_fields": changed_fields,
            },
        )
        return CanonicalProjectionResult(
            success=True,
            message="Updated existing policy.",
            policy=policy,
            document=document,
        )

    def _flatten_payload_to_policy_dict(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        flat = dict(payload.get("policy") or {})
        for key in self._CANONICAL_COLLECTION_KEYS:
            flat[key] = list(payload.get(key, []))
        flat["product_extensions"] = dict(payload.get("product_extensions", {}))
        if "policy_data_source" in payload:
            flat["policy_data_source"] = payload["policy_data_source"]
        elif "policy_data_source" not in flat:
            flat["policy_data_source"] = None
        if "extraction_extras" in payload:
            flat["extraction_extras"] = payload["extraction_extras"]
        return flat

    def _build_full_canonical_payload_from_policy(
        self,
        policy: Policy,
        term: PolicyTerm,
        overlay: Mapping[str, Any] | None = None,
        *,
        source_kind: str = SOURCE_KIND_IMPORT,
        source_system: str = "projection",
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """Build a full canonical replacement payload from the current projection."""
        product_extensions = self._product_extensions_from_policy(policy)
        snapshot = snapshot_from_policy_projection(
            policy,
            int(term.tenant_id),
            SourceProvenance(
                source_kind=source_kind,
                source_system=source_system,
                actor_user_id=self.actor.user_id if self.actor is not None else None,
                correlation_id=correlation_id,
            ),
            vehicles=list(policy.vehicles),
            drivers=list(policy.drivers),
            coverages=list(policy.coverages),
            additional_interests=list(policy.additional_interests),
            product_extensions=product_extensions,
        )
        payload = snapshot_to_policy_projection(snapshot)
        if overlay:
            for key, value in overlay.items():
                if key == "policy" and isinstance(value, Mapping):
                    policy_block = dict(payload.get("policy") or {})
                    policy_block.update(dict(value))
                    payload["policy"] = policy_block
                elif key == "vehicles" and isinstance(value, (list, tuple)):
                    payload[key] = [
                        normalize_vehicle_record(row, skip_nhtsa=True)
                        if isinstance(row, Mapping)
                        else row
                        for row in value
                    ]
                else:
                    payload[key] = value
        return payload

    def _product_extensions_from_policy(self, policy: Policy) -> dict[str, Any]:
        extras_text = getattr(policy, "extraction_extras", None)
        if not extras_text:
            return {}
        try:
            parsed = json.loads(str(extras_text))
        except (json.JSONDecodeError, TypeError):
            return {}
        if not isinstance(parsed, Mapping):
            return {}
        product_extensions = parsed.get("product_extensions", {})
        return dict(product_extensions) if product_extensions else {}

    def _store_product_extensions(self, policy: Policy, value: Any) -> None:
        """Persist the canonical extension namespace without replacing extras."""
        try:
            parsed = json.loads(str(policy.extraction_extras or "{}"))
        except (json.JSONDecodeError, TypeError):
            parsed = {}
        if not isinstance(parsed, dict):
            parsed = {}
        parsed["product_extensions"] = copy.deepcopy(
            dict(value) if isinstance(value, Mapping) else {}
        )
        policy.extraction_extras = json.dumps(
            parsed,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )

    def _manual_sidecar_from_policy(
        self,
        policy: Policy,
        overlay: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        sidecar: dict[str, Any] = {}
        sidecar_policy: dict[str, Any] = {self._FORMATTING_EXCEPTION: policy.policy_number}
        for key in self._OPERATIONAL_POLICY_KEYS:
            value = getattr(policy, key, None)
            if value is not None:
                sidecar_policy[key] = value
        if overlay:
            overlay_policy = overlay.get("policy") if isinstance(overlay, Mapping) else None
            if isinstance(overlay_policy, Mapping):
                if self._FORMATTING_EXCEPTION in overlay_policy:
                    sidecar_policy[self._FORMATTING_EXCEPTION] = overlay_policy[
                        self._FORMATTING_EXCEPTION
                    ]
                for key in self._OPERATIONAL_POLICY_KEYS:
                    if key in overlay_policy:
                        sidecar_policy[key] = overlay_policy[key]
            for key in self._OPERATIONAL_TOP_KEYS:
                if key in overlay:
                    sidecar[key] = overlay[key]
        sidecar["policy"] = sidecar_policy
        return sidecar

    def _extraction_result_from_policy_object(self, policy: Policy) -> dict[str, Any]:
        """Flatten an existing transient Policy into an extraction-shaped payload."""
        policy_payload = {
            "policy_number": policy.policy_number,
            "master_policy_number": policy.master_policy_number,
            "certificate_number": policy.certificate_number,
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
            "premium_amount": policy.premium_amount,
            "premium_currency": policy.premium_currency,
            "premium_source": policy.premium_source,
            "state": policy.state,
            "financial_responsibility_name": policy.financial_responsibility_name,
            "account_type": policy.account_type,
            "policy_type": policy.policy_type,
            "document_type": policy.document_type,
            "classification_confidence": policy.classification_confidence,
            "classification_signals": policy.classification_signals,
            "field_confidences": policy.field_confidences,
            "customer_id": policy.customer_id,
            "account_id": policy.account_id,
            "status": policy.status,
            "policy_status": policy.policy_status,
        }
        if policy.tenant_id is not None:
            policy_payload["tenant_id"] = int(policy.tenant_id)
        extraction_result = build_manual_extraction_result(policy_payload)
        extraction_result["vehicles"] = [
            {
                "year": v.year,
                "make": v.make,
                "model": v.model,
                "vin": v.vin,
                "gvw": v.gvw,
                "vehicle_type": v.vehicle_type,
                "chassis": v.chassis,
                "body": v.body,
            }
            for v in policy.vehicles
        ]
        extraction_result["drivers"] = [
            {
                "full_name": d.full_name,
                "license_number": d.license_number,
                "is_excluded": d.is_excluded,
            }
            for d in policy.drivers
        ]
        extraction_result["coverages"] = [
            {
                "coverage_code": c.coverage_code,
                "family": c.family,
                "type": c.type,
                "per_person": c.per_person,
                "per_accident": c.per_accident,
                "per_occurrence": c.per_occurrence,
                "combined_single_limit": c.combined_single_limit,
                "aggregate": c.aggregate,
                "deductible": c.deductible,
                "limit_descriptor": c.limit_descriptor,
                "vehicle_vin": (c.vehicle.vin if c.vehicle is not None else None),
            }
            for c in policy.coverages
        ]
        extraction_result["additional_interests"] = [
            {
                "name": a.name,
                "address": a.address,
                "interest_type": a.interest_type,
            }
            for a in policy.additional_interests
        ]
        extraction_result["product_extensions"] = self._product_extensions_from_policy(policy)
        return extraction_result

    def _result_tuple_from_canonical(
        self,
        result: CanonicalProjectionResult,
        *,
        updated: bool = False,
    ) -> tuple[bool, str]:
        if not result.success:
            return False, result.message or ""
        if result.no_change:
            return False, "No changes detected."
        if updated:
            return True, "Updated existing policy."
        return True, "Saved successfully"

    def apply_bitrix_premium_update(
        self,
        policy: Policy,
        match: Any,
        premium_payload: dict,
        synced_at: datetime,
    ) -> CanonicalProjectionResult:
        """Canonical premium sync from Bitrix. Does not record a PolicyTransaction."""
        if not policy.policy_term_id:
            return CanonicalProjectionResult(
                success=False,
                message="Policy has no term; cannot record canonical premium sync.",
            )
        term = self._ensure_term(policy)
        overlay = {"policy": premium_payload}
        sidecar = self._manual_sidecar_from_policy(policy, overlay=overlay)
        canonical_payload = self._build_full_canonical_payload_from_policy(
            policy,
            term,
            overlay=overlay,
            source_kind=SOURCE_KIND_IMPORT,
            source_system="bitrix_premium_import",
        )
        return self._apply_canonical_write(
            canonical_payload,
            sidecar,
            policy_term=term,
            existing_policy=policy,
            change_kind=CHANGE_KIND_PREMIUM_SYNC,
            source_kind=SOURCE_KIND_IMPORT,
            source_system="bitrix_premium_import",
            effective_at=synced_at,
        )

    def record_coi_generated_interest(
        self,
        policy: Policy,
        candidate: dict,
        *,
        correlation_id: str | None = None,
        interest_type: str | None = None,
    ) -> tuple[bool, str, int | None]:
        """Canonical COI-generated additional interest. Does not record a PolicyTransaction."""
        if not policy.policy_term_id:
            return False, "Policy has no term; cannot record canonical additional interest.", None
        if interest_type is not None:
            candidate["interest_type"] = interest_type
        term = self._ensure_term(policy)
        existing = [
            {
                "name": interest.name,
                "address": interest.address,
                "interest_type": interest.interest_type,
            }
            for interest in policy.additional_interests
        ]
        additional_interests = existing + [dict(candidate)]
        overlay = {"additional_interests": additional_interests}
        sidecar = self._manual_sidecar_from_policy(policy, overlay=overlay)
        canonical_payload = self._build_full_canonical_payload_from_policy(
            policy,
            term,
            overlay=overlay,
            source_kind=SOURCE_KIND_MANUAL,
            source_system="coi",
            correlation_id=correlation_id,
        )
        result = self._apply_canonical_write(
            canonical_payload,
            sidecar,
            policy_term=term,
            existing_policy=policy,
            change_kind=CHANGE_KIND_COI_INTEREST_ADDED,
            source_kind=SOURCE_KIND_MANUAL,
            source_system="coi",
            correlation_id=correlation_id,
        )
        if not result.success:
            return False, result.message or "", None
        if result.no_change:
            return False, "No changes detected.", None
        candidate_sig = additional_interest_compare_sig(candidate)
        for interest in result.policy.additional_interests:
            if additional_interest_compare_sig(interest) == candidate_sig:
                return True, "Additional interest recorded.", interest.id
        return True, "Additional interest recorded.", None

    def record_policy_delete_failure(self, error_class: str, *, commit: bool = True) -> None:
        self._record_policy_event(
            "policy_delete_failed",
            status="failure",
            metadata={"source": "manual", "error_class": error_class},
            commit=commit,
        )
