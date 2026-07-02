"""Policy write/persistence service."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
from sqlalchemy.orm import Session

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
    clean_limit_text,
    clean_text,
    compute_completeness_score,
    delete_orphan_customer_if_safe,
    merge_coi_policy_rows,
    record_carrier_profile_if_high_confidence,
    record_policy_event,
)
from core.audit import AuditActor, AuditService
from core.coverage_persistence import append_coverage_from_dict, clone_coverage_row, norm_vin
from core.application.document_provenance import DocumentProvenanceService
from core.application.identity_service import IdentityService
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_transactions import PolicyTransactionService
from core.customer_resolver import CustomerResolver
from core.database import (
    AdditionalInterest,
    Account,
    Customer,
    Driver,
    Party,
    PartyAlias,
    Policy,
    PolicyEndorsement,
    PolicyRelationship,
    Vehicle,
)
from core.history_service import HistoryService
from core.policy_limits import derive_coverage_flags
from core.premium_metadata import PREMIUM_SOURCE_MANUAL, parse_premium_parts
from core.telemetry import TelemetryService, private_hash
from utils.naic_utils import normalize_policy_naic_fields
from utils.vehicle_display import normalize_vehicle_record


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

        override_customer_id = extraction_result.get("_review_confirm_customer_id")
        owner_name_override = (extraction_result.get("_review_commercial_owner_name") or "").strip()
        business_name = self._business_name_from_payload(policy, extraction_result)

        if override_customer_id:
            customer = self.session.get(Customer, int(override_customer_id))
            if customer:
                policy.customer_id = customer.id
                resolver.add_entity(
                    customer,
                    insured_name,
                    resolver.entity_type_for_insured_name(insured_name),
                    source="manual",
                )
            return True, None

        resolution = resolver.resolve(extraction_result)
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

        policy_type = (
            policy.policy_type
            or (extraction_result.get("classification") or {}).get("policy_type")
            or ""
        ).strip()
        if policy_type == "personal_auto":
            customer = resolver.create_customer(
                full_name=insured_name,
                entity_name=insured_name,
                entity_type="personal",
            )
            policy.customer_id = customer.id
            return True, None

        customer = resolver.create_customer_for_commercial(
            insured_name,
            business_name=business_name,
            owner_name_override=owner_name_override,
        )
        policy.customer_id = customer.id
        return True, None

    def _sync_identity_bridge(self, policy: Policy, extraction_result: dict) -> None:
        if not policy.customer_id:
            return
        customer = self.session.get(Customer, policy.customer_id)
        if not customer:
            return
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

        if policy.customer_id:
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

        self.session.commit()
        if ctx.source == "extraction":
            record_carrier_profile_if_high_confidence(ctx.extraction_result, policy)

        success_message = (
            "Saved successfully" if ctx.source == "extraction" else "Saved policy manually."
        )
        self._record_policy_event(
            "policy_saved",
            policy=policy,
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
        if not is_changed:
            return False, "No changes detected."

        if collection_changes["vehicles"]:
            existing.vehicles.clear()
            for vehicle in new_policy.vehicles:
                existing.vehicles.append(
                    Vehicle(
                        year=vehicle.year,
                        make=vehicle.make,
                        model=vehicle.model,
                        vin=vehicle.vin,
                        gvw=vehicle.gvw,
                        vehicle_type=vehicle.vehicle_type,
                        chassis=vehicle.chassis,
                        body=vehicle.body,
                    )
                )

        if collection_changes["coverages"]:
            existing.coverages.clear()
            vin_map_existing = {
                str(vehicle.vin).strip().upper(): vehicle
                for vehicle in existing.vehicles
                if getattr(vehicle, "vin", None)
            }
            for coverage in new_policy.coverages:
                matched_vehicle = None
                if coverage.vehicle is not None and getattr(coverage.vehicle, "vin", None):
                    matched_vehicle = vin_map_existing.get(str(coverage.vehicle.vin).strip().upper())
                existing.coverages.append(clone_coverage_row(coverage, vehicle=matched_vehicle))
            derive_coverage_flags(existing)

        if collection_changes["drivers"]:
            existing.drivers.clear()
            for driver in new_policy.drivers:
                existing.drivers.append(
                    Driver(
                        full_name=driver.full_name,
                        license_number=driver.license_number,
                        is_excluded=driver.is_excluded,
                    )
                )

        if collection_changes["additional_interests"]:
            existing.additional_interests.clear()
            for interest in new_policy.additional_interests:
                existing.additional_interests.append(
                    AdditionalInterest(
                        name=interest.name,
                        address=interest.address,
                        interest_type=interest.interest_type,
                    )
                )

        resolver = CustomerResolver(self.session)
        ok, error_message = self._link_customer_from_extraction(
            existing,
            extraction_result,
            resolver=resolver,
        )
        if not ok:
            return False, error_message

        if existing.customer_id:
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
        self.session.commit()
        record_carrier_profile_if_high_confidence(extraction_result, existing)
        self._record_policy_event(
            "policy_updated",
            policy=existing,
            metadata={
                "changes": len(changes),
                "changed_fields": [change.get("field") for change in changes],
                "collection_changes": collection_changes,
                "source": "ai_re_extraction",
            },
        )
        return True, f"Updated existing policy. {len(changes)} changes logged (Version updated)."

    def save_policy_from_extraction(self, extraction_result):
        try:
            return self._save_policy_from_extraction_impl(extraction_result)
        except Exception as exc:
            self.session.rollback()
            self._record_policy_event(
                "policy_save_failed",
                status="failure",
                metadata={"source": "extraction", "error_class": type(exc).__name__},
            )
            raise

    def _save_policy_from_extraction_impl(self, extraction_result):
        if extraction_result.get("policy_data_source") == "endorsement_summary":
            return self.save_endorsement_from_extraction(extraction_result)
        extraction_result["_related_policy_candidates"] = self._queries.find_related_policies(extraction_result)
        if extraction_result.get("policy_data_source") == "coi_summary" and extraction_result.get("coi_summary", {}).get("policies"):
            return self._save_policies_from_coi_summary(extraction_result)
        return self._save_single_extraction_payload(extraction_result)

    def save_endorsement_from_extraction(self, extraction_result):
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
            PolicyTransactionService(self.session).record_endorsement(
                parent,
                endorsement_row,
                change_summary=endorsement_row.changes_summary,
            )
            parent.updated_at = datetime.utcnow()
        self.session.commit()
        self._record_policy_event(
            "endorsement_saved",
            metadata={
                "has_parent": bool(parent),
                "parent_policy_id": parent.id if parent else None,
                "parent_policy_hash": private_hash(parent_policy_number, length=8),
            },
        )
        if parent:
            return True, f"Saved endorsement linked to {parent.policy_number}."
        return True, "Saved endorsement without parent match (manual reconciliation needed)."

    def _save_policies_from_coi_summary(self, extraction_result):
        summary = extraction_result.get("coi_summary") or {}
        policies = summary.get("policies") or []
        saved_count = 0
        updated_count = 0
        skipped_count = 0

        grouped: dict[str, list[dict]] = {}
        for row in policies:
            if not isinstance(row, dict):
                continue
            policy_number = clean_text(row.get("policy_number"))
            if not policy_number:
                skipped_count += 1
                continue
            grouped.setdefault(policy_number, []).append(row)

        for policy_number, rows in grouped.items():
            merged_row = merge_coi_policy_rows(rows)
            limits = merged_row.get("limits") if isinstance(merged_row.get("limits"), dict) else {}
            insured_summary = summary.get("insured") if isinstance(summary.get("insured"), dict) else {}

            policy_payload = {
                "policy": {
                    "carrier_name": merged_row.get("carrier_name"),
                    "underwriter_name": merged_row.get("underwriter_name"),
                    "carrier_name_confidence": merged_row.get("carrier_name_confidence"),
                    "naic_number": merged_row.get("naic_number"),
                    "policy_number": policy_number,
                    "policy_number_confidence": merged_row.get("policy_number_confidence"),
                    "effective_date": merged_row.get("effective_date"),
                    "effective_date_confidence": merged_row.get("effective_date_confidence"),
                    "expiration_date": merged_row.get("expiration_date"),
                    "expiration_date_confidence": merged_row.get("expiration_date_confidence"),
                    "insured_name": clean_text(merged_row.get("insured_name")) or clean_text(insured_summary.get("name")),
                    "insured_name_confidence": merged_row.get("insured_name_confidence"),
                    "insured_address": clean_text(insured_summary.get("address")),
                    "insured_city": clean_text(insured_summary.get("city")),
                    "insured_state_code": clean_text(insured_summary.get("state_code") or insured_summary.get("state")),
                    "insured_zip": clean_text(insured_summary.get("zip")),
                    "premium": clean_text(merged_row.get("premium")),
                    "premium_confidence": merged_row.get("premium_confidence"),
                    "financial_responsibility_name": clean_text((summary.get("producer") or {}).get("name")),
                    "liability_limit": clean_limit_text(limits.get("liability_limit")),
                    "liability_limit_confidence": clean_text(limits.get("liability_limit_confidence")),
                    "general_liability_limit": clean_limit_text(limits.get("general_liability_limit")),
                    "cargo_limit": clean_limit_text(limits.get("cargo_limit")),
                    "cargo_limit_confidence": clean_text(limits.get("cargo_limit_confidence")),
                    "cargo_deductible": clean_limit_text(limits.get("cargo_deductible")),
                    "um_uim_limit": clean_limit_text(limits.get("um_uim_limit")),
                    "med_pay_limit": clean_limit_text(limits.get("med_pay_limit")),
                    "pip_limit": clean_limit_text(limits.get("pip_limit")),
                    "comp_deductible": clean_limit_text(limits.get("comp_deductible")),
                    "coll_deductible": clean_limit_text(limits.get("coll_deductible")),
                    "policy_type": merged_row.get("policy_type") or extraction_result.get("classification", {}).get("policy_type") or "unknown",
                    "has_general_liability": bool(
                        clean_limit_text(limits.get("general_liability_limit"))
                        or "general" in str(merged_row.get("policy_type") or "").lower()
                    ),
                    "has_auto_liability": bool(
                        clean_limit_text(limits.get("liability_limit"))
                        or "auto" in str(merged_row.get("policy_type") or "").lower()
                    ),
                    "document_type": extraction_result.get("classification", {}).get("document_type"),
                    "classification_confidence": extraction_result.get("classification", {}).get("confidence"),
                    "classification_signals": extraction_result.get("classification", {}).get("signals", []),
                },
                "vehicles": extraction_result.get("vehicles", []),
                "drivers": extraction_result.get("drivers", []),
                "coverages": extraction_result.get("coverages", []),
                "additional_interests": extraction_result.get("additional_interests", []),
                "policy_data_source": "coi_summary",
                "compliance": extraction_result.get("compliance") or {},
                "coi_summary": {**summary, "merged_row_count": len(rows)},
            }

            from modules.extraction.coverage_backfill import synthesize_missing_coverages

            synth = synthesize_missing_coverages(
                existing=policy_payload.get("coverages", []) or [],
                flat=policy_payload["policy"],
                policy_type=policy_payload["policy"].get("policy_type"),
            )
            if synth:
                covs_list = list(policy_payload.get("coverages") or [])
                audit_entries = []
                for entry in synth:
                    src = entry.pop("_backfill_source", None)
                    covs_list.append(entry)
                    audit_entries.append({
                        "coverage_code": entry.get("coverage_code"),
                        "source": src,
                    })
                policy_payload["coverages"] = covs_list
                policy_payload["extraction_audit"] = {"backfilled_coverages": audit_entries}

            success, msg = self._save_single_extraction_payload(policy_payload)
            if success and msg.startswith("Updated"):
                updated_count += 1
            elif success:
                saved_count += 1
            else:
                skipped_count += 1

        self._record_policy_event(
            "policy_coi_summary_saved",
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

    def save_manual_policy_from_payload(self, policy_payload: dict) -> tuple[bool, str]:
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
            return self._finalize_new_policy(policy, ctx)
        except Exception as exc:
            self.session.rollback()
            self._record_policy_event(
                "policy_save_failed",
                status="failure",
                metadata={"source": "manual", "error_class": type(exc).__name__},
            )
            raise

    def save_policy_object(self, policy: Policy):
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
            return self._finalize_new_policy(policy, ctx, persist_attached=True)
        except Exception as exc:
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

    def save_with_relationship(self, extraction_result, related_policy_id, relationship_type):
        saved_result = self.save_policy_from_extraction(extraction_result)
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

        self.session.commit()
        self._record_policy_event(
            "policy_relationship_saved",
            policy=new_policy,
            metadata={
                "related_policy_id": related_policy_id,
                "relationship_type": relationship_type,
            },
        )
        return saved_result

    def update_policy(self, policy: Policy, updated_data: dict):
        try:
            return self._update_policy_impl(policy, updated_data)
        except Exception as exc:
            self.session.rollback()
            self._record_policy_event(
                "policy_manual_update_failed",
                status="failure",
                policy=policy,
                metadata={"source": "manual", "error_class": type(exc).__name__},
            )
            raise

    def _update_policy_impl(self, policy: Policy, updated_data: dict):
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
            premium_changed = any(change.get("field") == "premium" for change in changes)
            if premium_changed:
                policy.premium_source = PREMIUM_SOURCE_MANUAL
                amount, currency = parse_premium_parts(policy.premium)
                policy.premium_amount = amount or None
                policy.premium_currency = currency or None

            if collection_changes.get("vehicles"):
                new_vehs = final_payload.get("vehicles", [])
                policy.vehicles.clear()
                for v in new_vehs:
                    if isinstance(v, dict):
                        v = normalize_vehicle_record(v)
                    policy.vehicles.append(
                        Vehicle(
                            year=v.get("year"),
                            make=v.get("make"),
                            model=v.get("model"),
                            vin=v.get("vin"),
                            gvw=v.get("gvw"),
                            vehicle_type=v.get("type") or v.get("vehicle_type"),
                            chassis=v.get("chassis"),
                            body=v.get("body"),
                        )
                    )

            if collection_changes.get("drivers"):
                new_drvs = final_payload.get("drivers", [])
                policy.drivers.clear()
                for d in new_drvs:
                    policy.drivers.append(
                        Driver(
                            full_name=d.get("full_name"),
                            license_number=d.get("license_number"),
                            is_excluded=d.get("is_excluded"),
                        )
                    )

            if collection_changes.get("additional_interests"):
                new_ais = final_payload.get("additional_interests", [])
                policy.additional_interests.clear()
                for a in new_ais:
                    policy.additional_interests.append(
                        AdditionalInterest(
                            name=a.get("name"),
                            address=a.get("address"),
                            interest_type=a.get("interest_type"),
                        )
                    )

            if collection_changes.get("coverages"):
                new_covs = final_payload.get("coverages", [])
                policy.coverages.clear()
                vin_to_vehicle = {}
                for veh in policy.vehicles:
                    nv = norm_vin(getattr(veh, "vin", None))
                    if nv:
                        vin_to_vehicle[nv] = veh
                for c in new_covs:
                    if isinstance(c, dict):
                        append_coverage_from_dict(policy, c, vin_to_vehicle)
                derive_coverage_flags(policy)

            policy.updated_at = datetime.utcnow()
            self.session.commit()
            self._record_policy_event(
                "policy_manual_updated",
                policy=policy,
                metadata={
                    "changes": len(changes),
                    "changed_fields": [change.get("field") for change in changes],
                    "collection_changes": collection_changes,
                },
            )
            return True, f"Updated ({len(changes)} changes logged)."
        self._record_policy_event(
            "policy_manual_update_noop",
            status="skipped",
            policy=policy,
        )
        return True, "No changes detected."

    def delete_policy(self, policy: Policy):
        customer_id = policy.customer_id
        policy_number = policy.policy_number
        policy_id = policy.id
        try:
            self.session.delete(policy)
            self.session.flush()
            customer_cleanup = delete_orphan_customer_if_safe(self.session, customer_id)
            self.session.commit()
        except Exception as exc:
            self.session.rollback()
            self._record_policy_event(
                "policy_delete_failed",
                status="failure",
                metadata={"source": "manual", "error_class": type(exc).__name__},
            )
            raise
        self.telemetry.record_event(
            "policy_deleted",
            category="policy",
            status="success",
            object_type="policy",
            object_id=policy_id,
            metadata={"source": "manual"},
        )
        self.audit.record(
            "policy.deleted",
            category="policy",
            outcome="success",
            actor=self.actor,
            object_type="policy",
            object_id=policy_id,
            metadata={"source": "manual"},
        )
        return {
            "deleted_policy_number": policy_number,
            "customer_cleanup": customer_cleanup,
        }
