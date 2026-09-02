"""Framework-neutral policy review and save orchestration."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor
from core.application.canonical_policy_writer import (
    CHANGE_KIND_ISSUANCE,
    CHANGE_KIND_RE_EXTRACTION,
    CanonicalProjectionResult,
    UnsuccessfulProjectionError,
)
from core.application.policy_drafts import (
    ApplyPolicyDraftCommand,
    ApplyPolicyDraftTarget,
    PolicyDraftApplicationService,
    write_savepoint,
)
from core.application.errors import ConflictError
from core.application.dto.extraction_review import ReviewCollectionOverrides, ReviewDispositionResult
from core.application.coi_summary_save import flatten_reviewed_coi_summary
from core.application.identity_service import ReviewIdentityDecision
from core.application.policy_factory import create_policy_instance, normalize_policy_data
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_normalization import ACCOUNT_TYPE_BY_POLICY, EXISTING_POLICY_STATUSES
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.application.extraction_runs import ExtractionRunService
from core.customer_resolver import CustomerResolver
from core.canonical_policy import SOURCE_KIND_DOCUMENT, draft_from_normalized_payload
from core.database import Document, PolicyTerm
from core.logger import logger


@dataclass(frozen=True)
class PolicyReviewPreview:
    duplicate_info: dict[str, Any]
    diff_preview: dict[str, Any] | None
    has_existing_policy: bool
    duplicate_action: str


@dataclass(frozen=True)
class PolicyReviewSaveResult:
    success: bool
    message: str
    duplicate_action: str
    updated_existing: bool


@dataclass(frozen=True)
class PolicyBatchNotice:
    filename: str
    message: str
    level: str = "warning"


@dataclass(frozen=True)
class PolicyBatchSaveResult:
    processed_count: int = 0
    updated_count: int = 0
    skipped_count: int = 0
    review_items: list[dict[str, Any]] = field(default_factory=list)
    notices: list[PolicyBatchNotice] = field(default_factory=list)

    @property
    def summary_message(self) -> str:
        parts: list[str] = []
        if self.processed_count:
            label = "policy" if self.processed_count == 1 else "policies"
            parts.append(f"**{self.processed_count}** new {label} saved")
        if self.updated_count:
            label = "policy" if self.updated_count == 1 else "policies"
            parts.append(f"**{self.updated_count}** existing {label} updated")
        if self.skipped_count:
            parts.append(f"**{self.skipped_count}** skipped or routed to review")
        return " • ".join(parts) if parts else "No changes made."


@dataclass(frozen=True)
class ReviewSaveCommand:
    idempotency_key: str
    extraction_result: dict[str, Any] | None = None
    job_uuid: str | None = None
    policy_overrides: Mapping[str, object] | None = None
    collections: ReviewCollectionOverrides | None = None
    duplicate_action: str | None = None
    confirm_existing_update: bool = False
    review_identity: ReviewIdentityDecision | None = None
    confirm_customer_id: int | None = None
    deny_customer_match: bool = False
    create_customer_name: str = ""
    commercial_owner_name: str = ""
    related_policy_id: int | None = None
    relationship_type: str | None = None
    original_extraction_result: dict[str, Any] | None = None
    has_existing_policy: bool | None = None
    commit: bool = True


class PolicyReviewService:
    """Application service for policy extraction review workflows."""

    def __init__(self, session: Session, actor: AuditActor | None = None, artifact_store=None):
        self.session = session
        self.actor = actor
        self.artifact_store = artifact_store
        self.queries = PolicyQueryService(session, actor=actor)
        self.persistence = PolicyPersistenceService(session, actor=actor)

    def _jobs(self):
        if self.artifact_store is None:
            raise RuntimeError("Job-backed review requires an artifact store.")
        from core.application.extraction_jobs import ExtractionJobService

        return ExtractionJobService(self.session, self.artifact_store, actor=self.actor)

    def save(self, command: ReviewSaveCommand) -> PolicyReviewSaveResult | ReviewDispositionResult:
        identity = command.review_identity
        if identity is None and any(
            (
                command.confirm_customer_id is not None,
                command.deny_customer_match,
                str(command.create_customer_name or "").strip(),
            )
        ):
            identity = ReviewIdentityDecision(
                confirm_customer_id=command.confirm_customer_id,
                deny_customer_match=command.deny_customer_match,
                create_customer_name=str(command.create_customer_name or "").strip(),
            )
        if command.job_uuid:
            return self._jobs()._execute_review_save(
                command.job_uuid,
                idempotency_key=command.idempotency_key,
                policy_overrides=command.policy_overrides,
                collection_overrides=command.collections,
                duplicate_action=command.duplicate_action,
                confirm_existing_update=command.confirm_existing_update,
                confirm_customer_id=(
                    identity.confirm_customer_id if identity is not None else command.confirm_customer_id
                ),
                deny_customer_match=(
                    identity.deny_customer_match if identity is not None else command.deny_customer_match
                ),
                commercial_owner_name=command.commercial_owner_name,
                create_customer_name=(
                    identity.create_customer_name if identity is not None else command.create_customer_name
                ),
                related_policy_id=command.related_policy_id,
                relationship_type=command.relationship_type,
            )
        if command.extraction_result is None:
            raise ValueError("Review save requires a job or an extraction payload.")
        return self.save_reviewed(
            command.extraction_result,
            original_extraction_result=command.original_extraction_result,
            has_existing_policy=command.has_existing_policy,
            duplicate_action=command.duplicate_action,
            commit=command.commit,
            review_identity=identity,
            confirm_customer_id=command.confirm_customer_id,
            deny_customer_match=command.deny_customer_match,
            create_customer_name=command.create_customer_name,
        )

    def skip(self, job_uuid: str, *, idempotency_key: str) -> ReviewDispositionResult:
        return self._jobs()._execute_review_skip(job_uuid, idempotency_key=idempotency_key)

    def discard_draft(self, job_uuid: str):
        return self._jobs()._execute_discard_review_draft(job_uuid)

    def preview(self, extraction_result: dict[str, Any]) -> PolicyReviewPreview:
        duplicate_info = self.queries.detect_duplicate_for_extraction(extraction_result)
        diff_preview = None
        existing_id = duplicate_info.get("existing_policy_id")
        if existing_id:
            existing_policy = self.queries.get_policy_by_id(existing_id)
            if existing_policy:
                diff_preview = self.queries.preview_update_from_extraction(
                    existing_policy,
                    extraction_result,
                )

        duplicate_status = duplicate_info.get("status")
        has_existing_policy = duplicate_status in EXISTING_POLICY_STATUSES
        return PolicyReviewPreview(
            duplicate_info=duplicate_info,
            diff_preview=diff_preview,
            has_existing_policy=has_existing_policy,
            duplicate_action="update_existing" if has_existing_policy else "create_new",
        )

    def save_reviewed(
        self,
        extraction_result: dict[str, Any],
        *,
        original_extraction_result: dict[str, Any] | None = None,
        has_existing_policy: bool | None = None,
        duplicate_action: str | None = None,
        commit: bool = True,
        review_identity: ReviewIdentityDecision | None = None,
        confirm_customer_id: int | None = None,
        deny_customer_match: bool = False,
        create_customer_name: str = "",
    ) -> PolicyReviewSaveResult:
        extraction_result = flatten_reviewed_coi_summary(extraction_result)
        preview = self.preview(extraction_result)
        if has_existing_policy is None:
            has_existing_policy = preview.has_existing_policy
        action = (duplicate_action or "").strip() or (
            "update_existing" if has_existing_policy else "create_new"
        )
        if action not in {"update_existing", "create_new"}:
            action = "update_existing" if has_existing_policy else "create_new"
        payload = flatten_reviewed_coi_summary(copy.deepcopy(extraction_result))
        if original_extraction_result is not None:
            payload["_original_extraction_result"] = copy.deepcopy(original_extraction_result)
        payload["_duplicate_action"] = action
        decision = review_identity
        if decision is None and any(
            (confirm_customer_id is not None, deny_customer_match, str(create_customer_name or "").strip())
        ):
            decision = ReviewIdentityDecision(
                confirm_customer_id=confirm_customer_id,
                deny_customer_match=deny_customer_match,
                create_customer_name=str(create_customer_name or "").strip(),
            )
        if decision is None:
            decision = ReviewIdentityDecision.from_payload(payload)
        if (
            has_existing_policy
            and preview.duplicate_info.get("status") == "exact_policy_match"
            and preview.diff_preview is not None
            and not preview.diff_preview.get("is_changed")
            and action == "update_existing"
        ):
            if decision.has_decision:
                success, message = self.persistence.save_policy_from_extraction(
                    payload,
                    commit=commit,
                    review_identity=decision,
                )
                return PolicyReviewSaveResult(
                    success=bool(success),
                    message=message or "",
                    duplicate_action=action,
                    updated_existing=bool(success),
                )
            policy_id = preview.duplicate_info.get("existing_policy_id")
            if policy_id:
                self.record_noop_match(
                    extraction_result,
                    int(policy_id),
                    commit=commit,
                )
            return PolicyReviewSaveResult(
                success=True,
                message="No changes detected — the extracted document matches the current policy.",
                duplicate_action=action,
                updated_existing=False,
            )
        if action == "create_new" and has_existing_policy:
            try:
                success, message = self.persistence.save_policy_from_extraction(
                    payload,
                    commit=False,
                    review_identity=decision,
                )
            except Exception as exc:
                if commit:
                    self.session.rollback()
                logger.warning(
                    "Reviewed policy save failed ({})",
                    type(exc).__name__,
                )
                raise
            if not success:
                if commit:
                    self.session.rollback()
                    return PolicyReviewSaveResult(
                        success=False,
                        message=message or "",
                        duplicate_action=action,
                        updated_existing=False,
                    )
                raise UnsuccessfulProjectionError(message or "")
            if commit:
                self.session.commit()
            return PolicyReviewSaveResult(
                success=True,
                message=message or "",
                duplicate_action=action,
                updated_existing=False,
            )
        if payload.get("policy_data_source") == "endorsement_summary":
            success, message = self.persistence.save_policy_from_extraction(
                payload,
                commit=commit,
                review_identity=decision,
            )
            return PolicyReviewSaveResult(
                success=bool(success),
                message=message or "",
                duplicate_action=action,
                updated_existing=False,
            )
        return self._save_reviewed_through_writer(
            payload,
            action=action,
            has_existing_policy=bool(has_existing_policy),
            preview=preview,
            review_identity=decision,
            commit=commit,
        )

    def _save_reviewed_through_writer(
        self,
        payload: dict[str, Any],
        *,
        action: str,
        has_existing_policy: bool,
        preview: PolicyReviewPreview,
        review_identity: ReviewIdentityDecision | None,
        commit: bool,
    ) -> PolicyReviewSaveResult:
        try:
            # This savepoint also covers reviewed-create term/master setup,
            # which occurs before the source-neutral application service.
            with write_savepoint(self.session):
                if has_existing_policy:
                    result = self._write_reviewed_update(
                        payload,
                        preview=preview,
                        review_identity=review_identity,
                    )
                else:
                    result = self._write_reviewed_create(
                        payload,
                        review_identity=review_identity,
                    )
                if not result.success:
                    raise UnsuccessfulProjectionError(result.message or "")
            if commit:
                self.session.commit()
            return PolicyReviewSaveResult(
                success=True,
                message=result.message or "",
                duplicate_action=action,
                updated_existing=bool(
                    has_existing_policy
                    and action == "update_existing"
                    and not result.no_change
                ),
            )
        except UnsuccessfulProjectionError as exc:
            if commit:
                self.session.rollback()
                return PolicyReviewSaveResult(
                    success=False,
                    message=str(exc) or "",
                    duplicate_action=action,
                    updated_existing=False,
                )
            raise
        except Exception as exc:
            if commit:
                self.session.rollback()
            logger.warning(
                "Reviewed policy save failed ({})",
                type(exc).__name__,
            )
            raise

    def _write_reviewed_create(
        self,
        payload: dict[str, Any],
        *,
        review_identity: ReviewIdentityDecision | None,
    ) -> CanonicalProjectionResult:
        transient = create_policy_instance(payload)
        PolicyLifecycleService(self.session).ensure_master_and_term(transient)
        self.session.flush()
        if transient.policy_term_id is None:
            raise ValueError("Reviewed create could not establish a policy term.")
        term = self.session.get(PolicyTerm, transient.policy_term_id)
        if term is None:
            raise ValueError("Reviewed create could not load the established policy term.")
        draft = self._draft_from_reviewed_payload(payload, tenant_id=int(term.tenant_id))
        sidecar = self._reviewed_sidecar(payload)

        def projection_callback(
            canonical_projection: Mapping[str, Any],
        ) -> CanonicalProjectionResult:
            return self._persist_canonical_projection(
                canonical_projection,
                sidecar,
                policy_term=term,
                review_identity=review_identity,
                record_transaction=False,
            )

        return PolicyDraftApplicationService(self.session, actor=self.actor).apply(
            ApplyPolicyDraftCommand(
                draft=draft,
                target=ApplyPolicyDraftTarget(policy_term_id=int(term.id)),
                change_kind=CHANGE_KIND_ISSUANCE,
            ),
            projection_callback,
        )

    def _write_reviewed_update(
        self,
        payload: dict[str, Any],
        *,
        preview: PolicyReviewPreview,
        review_identity: ReviewIdentityDecision | None,
    ) -> CanonicalProjectionResult:
        policy_id = preview.duplicate_info.get("existing_policy_id")
        existing = self.queries.get_policy_by_id(policy_id) if policy_id else None
        if existing is None or existing.policy_term_id is None:
            raise ConflictError(
                "latest policy revision is required before updating the projection"
            )
        term = self.session.get(PolicyTerm, existing.policy_term_id)
        if term is None:
            raise ConflictError(
                "latest policy revision is required before updating the projection"
            )
        draft = self._draft_from_reviewed_payload(payload, tenant_id=int(term.tenant_id))
        sidecar = self._reviewed_sidecar(payload)

        def projection_callback(
            canonical_projection: Mapping[str, Any],
        ) -> CanonicalProjectionResult:
            return self._persist_canonical_projection(
                canonical_projection,
                sidecar,
                policy_term=term,
                existing_policy=existing,
                review_identity=review_identity,
                record_transaction=False,
            )

        def no_op_callback() -> CanonicalProjectionResult:
            resolver = CustomerResolver(self.session)
            ok, error_message = self.persistence._link_customer_from_extraction(
                existing,
                payload,
                resolver=resolver,
                review_identity=review_identity,
            )
            if not ok:
                return CanonicalProjectionResult(
                    success=False,
                    message=error_message or "",
                )
            self.persistence._sync_identity_bridge(existing, payload)
            run_id = payload.get("_extraction_run_id")
            if isinstance(run_id, int) and not isinstance(run_id, bool) and run_id > 0:
                source_hash = payload.get("_source_document_sha256")
                document = None
                if source_hash:
                    document = (
                        self.session.query(Document)
                        .filter_by(policy_id=existing.id, sha256=str(source_hash))
                        .order_by(Document.id.desc())
                        .first()
                    )
                ExtractionRunService(self.session, actor=self.actor).record_noop_match(
                    run_id,
                    policy_id=int(existing.id),
                    document_id=(int(document.id) if document is not None else None),
                    commit=False,
                )
            self.session.flush()
            return CanonicalProjectionResult(
                success=True,
                message="No changes detected.",
                policy=existing,
                no_change=True,
            )

        return PolicyDraftApplicationService(self.session, actor=self.actor).apply(
            ApplyPolicyDraftCommand(
                draft=draft,
                target=ApplyPolicyDraftTarget(
                    policy_term_id=int(term.id),
                    existing_policy_id=int(existing.id),
                ),
                change_kind=CHANGE_KIND_RE_EXTRACTION,
            ),
            projection_callback,
            no_op_callback=no_op_callback,
        )

    # Operational top-level keys that may travel with a reviewed extraction but
    # are not canonical policy content. Anything not listed here is excluded
    # from the sidecar, so future or malformed extraction fields cannot cross
    # the application boundary.
    _REVIEWED_OPERATIONAL_TOP_KEYS = frozenset(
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
    _REVIEWED_FORMATTING_EXCEPTION = "policy_number"
    _REVIEWED_OPERATIONAL_POLICY_KEYS = frozenset(
        {
            "policy_type",
            "document_type",
            "classification_confidence",
            "classification_signals",
            "field_confidences",
            "premium_audit_flag",
            "status",
            "policy_status",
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

    def _reviewed_sidecar(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Return an explicitly allowlisted operational sidecar.

        Canonical content (policy scalar facts, child collections, and product
        extensions) is taken from the canonical draft, not from the sidecar.
        The sidecar carries only the operational metadata the current
        persistence layer needs: classification, document/run/hash provenance,
        review identity context, confidence scores, status, and the duplicate
        action. The raw ``policy_number`` is preserved as a narrow formatting
        exception because the operational ``Policy.policy_number`` column keeps
        caller formatting while the canonical writer validates the normalized
        value.
        """
        sidecar: dict[str, Any] = {}
        for key in self._REVIEWED_OPERATIONAL_TOP_KEYS:
            if key in payload:
                sidecar[key] = copy.deepcopy(payload[key])

        raw_policy = payload.get("policy") or {}
        sidecar_policy: dict[str, Any] = {}
        if self._REVIEWED_FORMATTING_EXCEPTION in raw_policy:
            sidecar_policy[self._REVIEWED_FORMATTING_EXCEPTION] = raw_policy[
                self._REVIEWED_FORMATTING_EXCEPTION
            ]
        for key in self._REVIEWED_OPERATIONAL_POLICY_KEYS:
            if key in raw_policy:
                sidecar_policy[key] = copy.deepcopy(raw_policy[key])
        sidecar["policy"] = sidecar_policy

        return sidecar

    def _persist_canonical_projection(
        self,
        canonical_projection: Mapping[str, Any],
        sidecar: Mapping[str, Any],
        *,
        policy_term: PolicyTerm,
        existing_policy: Policy | None = None,
        review_identity: ReviewIdentityDecision | None = None,
        record_transaction: bool = False,
    ) -> CanonicalProjectionResult:
        return self.persistence._persist_canonical_projection(
            canonical_projection,
            self._apply_canonical_projection_to_sidecar(canonical_projection, sidecar),
            policy_term=policy_term,
            existing_policy=existing_policy,
            review_identity=review_identity,
            source="extraction",
            record_transaction=record_transaction,
        )

    def _apply_canonical_projection_to_sidecar(
        self,
        canonical_projection: Mapping[str, Any],
        sidecar: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Build an extraction-shaped payload with canonical content + sidecar metadata.

        The canonical projection is authoritative for policy scalar fields and
        child collections. Only explicitly allowlisted operational keys from
        the sidecar are merged into the final payload. The raw ``policy_number``
        is the documented narrow exception: it carries the caller's formatting
        into the operational projection while the canonical writer validates
        the normalized value.
        """
        payload = copy.deepcopy(dict(canonical_projection))

        # Overlay allowlisted top-level operational metadata.
        for key in self._REVIEWED_OPERATIONAL_TOP_KEYS:
            if key in sidecar:
                payload[key] = copy.deepcopy(sidecar[key])

        canonical_policy = dict(canonical_projection.get("policy") or {})
        sidecar_policy = dict(sidecar.get("policy") or {})

        # Preserve the original policy number formatting in the operational
        # projection. The canonical writer still validates against the
        # normalized canonical value.
        raw_policy_number = sidecar_policy.get(self._REVIEWED_FORMATTING_EXCEPTION)
        if raw_policy_number is not None:
            canonical_policy[self._REVIEWED_FORMATTING_EXCEPTION] = raw_policy_number

        # Overlay allowlisted operational ``policy`` block keys. Canonical
        # scalar facts are already present, so the sidecar cannot replace them.
        for key, value in sidecar_policy.items():
            if key in self._REVIEWED_OPERATIONAL_POLICY_KEYS:
                canonical_policy[key] = copy.deepcopy(value)
        payload["policy"] = canonical_policy

        payload["vehicles"] = list(canonical_projection.get("vehicles", []))
        payload["drivers"] = list(canonical_projection.get("drivers", []))
        payload["coverages"] = list(canonical_projection.get("coverages", []))
        payload["additional_interests"] = list(
            canonical_projection.get("additional_interests", [])
        )
        payload["product_extensions"] = dict(
            canonical_projection.get("product_extensions", {})
        )
        return payload

    def _draft_from_reviewed_payload(
        self,
        payload: dict[str, Any],
        *,
        tenant_id: int,
    ):
        normalized = normalize_policy_data(copy.deepcopy(payload), skip_nhtsa=True)
        run_id = payload.get("_extraction_run_id")
        if not isinstance(run_id, int) or isinstance(run_id, bool) or run_id < 1:
            run_id = None
        digest = payload.get("_source_document_sha256")
        if not isinstance(digest, str) or not digest.strip():
            digest = None
        return draft_from_normalized_payload(
            {
                "tenant_id": tenant_id,
                "source": {
                    "source_kind": SOURCE_KIND_DOCUMENT,
                    "source_system": "extraction",
                    "actor_user_id": (
                        self.actor.user_id if self.actor is not None else None
                    ),
                    "extraction_run_id": run_id,
                    "source_document_sha256": digest,
                    "document_type": (payload.get("classification") or {}).get(
                        "document_type"
                    ),
                },
                "policy": normalized["policy"],
                "vehicles": normalized["vehicles"],
                "drivers": normalized["drivers"],
                "coverages": normalized["coverages"],
                "additional_interests": normalized["additional_interests"],
                "product_extensions": payload.get("product_extensions", {}),
            }
        )

    def record_noop_match(
        self,
        extraction_result: dict[str, Any],
        policy_id: int,
        *,
        commit: bool = True,
    ) -> None:
        """Record a traceable exact re-extraction match without mutating policy data."""
        duplicate_info = self.queries.detect_duplicate_for_extraction(extraction_result)
        if (
            duplicate_info.get("status") != "exact_policy_match"
            or duplicate_info.get("existing_policy_id") != policy_id
        ):
            raise ValueError("No-op matching is limited to an exact existing-policy match.")
        policy = self.queries.get_policy_by_id(policy_id)
        if policy is None:
            raise ValueError("Matched policy no longer exists.")
        preview = self.queries.preview_update_from_extraction(policy, extraction_result)
        if preview.get("is_changed"):
            raise ValueError("No-op matching requires a canonically unchanged policy preview.")

        source_hash = extraction_result.get("_source_document_sha256")
        document = None
        if source_hash:
            document = (
                self.session.query(Document)
                .filter_by(policy_id=policy_id, sha256=str(source_hash))
                .order_by(Document.id.desc())
                .first()
            )
        ExtractionRunService(self.session, actor=self.actor).record_noop_match(
            extraction_result.get("_extraction_run_id"),
            policy_id=policy_id,
            document_id=document.id if document is not None else None,
            commit=commit,
        )

    def save_manual_policy(
        self, policy_payload: dict[str, Any], *, commit: bool = True
    ) -> tuple[bool, str]:
        return self.persistence.save_manual_policy_from_payload(
            copy.deepcopy(policy_payload), commit=commit
        )

    def save_endorsement(
        self, payload: dict[str, Any], *, commit: bool = True
    ) -> tuple[bool, str]:
        return self.persistence.save_endorsement_from_extraction(
            copy.deepcopy(payload), commit=commit
        )

    def search_policies(
        self,
        term: str | None = None,
        *,
        limit: int = 5000,
        offset: int = 0,
    ):
        return self.queries.search_policies(term, limit=limit, offset=offset)

    def get_policy_by_number(self, policy_number: str):
        return self.queries.get_policy_by_number(policy_number)

    def save_with_relationship(
        self,
        extraction_result: dict[str, Any],
        related_policy_id: int,
        relationship_type: str,
        *,
        commit: bool = True,
        review_identity: ReviewIdentityDecision | None = None,
    ) -> tuple[bool, str]:
        return self.persistence.save_with_relationship(
            copy.deepcopy(extraction_result),
            related_policy_id,
            relationship_type,
            commit=commit,
            review_identity=review_identity,
        )

    def completeness_score(self, policy_data, document_type) -> int:
        return self.persistence.compute_completeness_score(policy_data, document_type)

    def account_type_for_policy_type(self, policy_type: str) -> str:
        return ACCOUNT_TYPE_BY_POLICY.get(policy_type, "Commercial")

    def save_extracted_batch(self, items: list[dict[str, Any]]) -> PolicyBatchSaveResult:
        processed_count = 0
        updated_count = 0
        skipped_count = 0
        review_items: list[dict[str, Any]] = []
        notices: list[PolicyBatchNotice] = []

        for item in items:
            filename = str(item.get("filename") or "uploaded document")
            data = item.get("data") or {}
            if data.get("extractable") is False:
                skipped_count += 1
                notices.append(
                    PolicyBatchNotice(
                        filename=filename,
                        message=f"Skipped {filename}: {data.get('message', 'document not extractable')}",
                    )
                )
                continue

            duplicate_info = self.queries.detect_duplicate_for_extraction(data)
            if duplicate_info.get("status") == "exact_number_carrier_conflict":
                review_items.append(item)
                skipped_count += 1
                notices.append(
                    PolicyBatchNotice(
                        filename=filename,
                        message=f"Sent {filename} to review: {duplicate_info.get('reason')}",
                    )
                )
                continue

            success, message = self.persistence.save_policy_from_extraction(copy.deepcopy(data))
            if success:
                if duplicate_info.get("status") == "exact_policy_match":
                    updated_count += 1
                else:
                    processed_count += 1
            else:
                skipped_count += 1
                notices.append(
                    PolicyBatchNotice(
                        filename=filename,
                        message=message or f"Skipped {filename}.",
                    )
                )

        return PolicyBatchSaveResult(
            processed_count=processed_count,
            updated_count=updated_count,
            skipped_count=skipped_count,
            review_items=review_items,
            notices=notices,
        )
