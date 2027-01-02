"""Framework-neutral policy review and save orchestration."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from core.application.canonical_policy_writer import UnsuccessfulProjectionError
from core.application.coi_summary_save import flatten_reviewed_coi_summary
from core.application.dto.extraction_review import (
    ReviewCollectionOverrides,
    ReviewDispositionResult,
)
from core.application.extraction_runs import ExtractionRunService
from core.application.identity_service import ReviewIdentityDecision
from core.application.policy_normalization import ACCOUNT_TYPE_BY_POLICY, EXISTING_POLICY_STATUSES
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.application.policy_update import UpdateMode
from core.audit import AuditActor
from core.database import Document
from core.logger import logger


@dataclass(frozen=True)
class PolicyReviewPreview:
    duplicate_info: dict[str, Any]
    diff_preview: dict[str, Any] | None
    has_existing_policy: bool
    duplicate_action: str
    prepared_candidate: dict[str, Any] | None = None
    interests_edited: bool = False


@dataclass(frozen=True)
class PolicyReviewSaveResult:
    success: bool
    message: str
    duplicate_action: str
    updated_existing: bool
    no_change: bool = False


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
    update_mode: UpdateMode | None = None
    confirm_existing_update: bool = False
    reviewed_diff_token: str = ""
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
            from core.application.extraction_jobs import JobReviewSaveCommand

            return self._jobs().save_review(
                JobReviewSaveCommand(
                    job_uuid=command.job_uuid,
                    idempotency_key=command.idempotency_key,
                    policy_overrides=command.policy_overrides,
                    collection_overrides=command.collections,
                    duplicate_action=command.duplicate_action,
                    update_mode=command.update_mode,
                    confirm_existing_update=command.confirm_existing_update,
                    reviewed_diff_token=command.reviewed_diff_token,
                    review_identity=identity,
                    commercial_owner_name=command.commercial_owner_name,
                    related_policy_id=command.related_policy_id,
                    relationship_type=command.relationship_type,
                )
            )
        if command.extraction_result is None:
            raise ValueError("Review save requires a job or an extraction payload.")
        from core.application.coi_summary_save import prepare_single_policy_extraction
        from core.application.extraction_review import resolve_review_edits

        source = prepare_single_policy_extraction(command.extraction_result)
        resolved = resolve_review_edits(
            source, command.policy_overrides, command.collections, update_mode=command.update_mode
        )
        return self.save_reviewed(
            resolved,
            original_extraction_result=command.original_extraction_result or source,
            has_existing_policy=command.has_existing_policy,
            duplicate_action=command.duplicate_action,
            commit=command.commit,
            review_identity=identity,
            confirm_customer_id=command.confirm_customer_id,
            deny_customer_match=command.deny_customer_match,
            create_customer_name=command.create_customer_name,
        )

    def skip(self, job_uuid: str, *, idempotency_key: str) -> ReviewDispositionResult:
        return self._jobs().skip_review(job_uuid, idempotency_key=idempotency_key)

    def discard_draft(self, job_uuid: str):
        return self._jobs().discard_review_draft(job_uuid)

    def preview(
        self, extraction_result: dict[str, Any], *, lock_existing: bool = False
    ) -> PolicyReviewPreview:
        from core.application.policy_factory import prepare_extraction_candidate

        duplicate_info = self.queries.detect_duplicate_for_extraction(extraction_result)
        diff_preview = None
        existing_id = duplicate_info.get("existing_policy_id")
        if existing_id:
            existing_policy = self.queries.get_policy_by_id(existing_id)
            if existing_policy:
                if lock_existing:
                    # Hold the reviewed version through the projection write.
                    self.session.refresh(existing_policy, with_for_update=True)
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
            interests_edited="additional_interests"
            in extraction_result.get("_review_collections", ()),
            prepared_candidate=(
                diff_preview["prepared_candidate"]
                if diff_preview
                else prepare_extraction_candidate(extraction_result)
            ),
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
        prepared_preview: PolicyReviewPreview | None = None,
    ) -> PolicyReviewSaveResult:
        extraction_result = flatten_reviewed_coi_summary(extraction_result)
        preview = prepared_preview or self.preview(extraction_result)
        if has_existing_policy is None:
            has_existing_policy = preview.has_existing_policy
        action = (duplicate_action or "").strip() or (
            "update_existing" if has_existing_policy else "create_new"
        )
        if action not in {"update_existing", "create_new"}:
            action = "update_existing" if has_existing_policy else "create_new"
        payload = copy.deepcopy(extraction_result)
        if original_extraction_result is not None:
            payload["_original_extraction_result"] = copy.deepcopy(original_extraction_result)
        payload["_duplicate_action"] = action
        decision = review_identity
        if decision is None and any(
            (
                confirm_customer_id is not None,
                deny_customer_match,
                str(create_customer_name or "").strip(),
            )
        ):
            decision = ReviewIdentityDecision(
                confirm_customer_id=confirm_customer_id,
                deny_customer_match=deny_customer_match,
                create_customer_name=str(create_customer_name or "").strip(),
            )
        if decision is None:
            decision = ReviewIdentityDecision.from_payload(payload)
        try:
            success, message = self.persistence.save_policy_from_extraction(
                payload,
                commit=False,
                review_identity=decision,
                prepared_preview=preview.diff_preview
                or {"prepared_candidate": preview.prepared_candidate},
            )
            no_change = False
            if not success and (message or "") == "No changes detected.":
                success = True
                no_change = True
                message = "No changes detected — the extracted document matches the current policy."
            elif success and "customer assignment" in (message or "").casefold():
                no_change = True

            if not success:
                raise UnsuccessfulProjectionError(message or "")
            if commit:
                self.session.commit()
            return PolicyReviewSaveResult(
                success=True,
                message=message or "",
                duplicate_action=action,
                updated_existing=bool(
                    has_existing_policy and action == "update_existing" and not no_change
                ),
                no_change=no_change,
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

    def create_manual_policy(self, policy_payload: dict[str, Any]) -> tuple[int | None, str]:
        return self.persistence.create_manual_policy(copy.deepcopy(policy_payload), commit=False)

    def save_endorsement(self, payload: dict[str, Any], *, commit: bool = True) -> tuple[bool, str]:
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
