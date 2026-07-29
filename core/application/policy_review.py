"""Framework-neutral policy review and save orchestration."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor
from core.application.policy_normalization import ACCOUNT_TYPE_BY_POLICY, EXISTING_POLICY_STATUSES
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.application.extraction_runs import ExtractionRunService
from core.database import Document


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


class PolicyReviewService:
    """Application service for policy extraction review workflows."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.queries = PolicyQueryService(session, actor=actor)
        self.persistence = PolicyPersistenceService(session, actor=actor)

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
    ) -> PolicyReviewSaveResult:
        preview = self.preview(extraction_result)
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
        has_assignment_decision = any(
            (
                payload.get("_review_confirm_customer_id") is not None,
                bool(str(payload.get("_review_create_customer_name") or "").strip()),
                bool(payload.get("_review_deny_customer_match")),
            )
        )
        if (
            has_existing_policy
            and preview.duplicate_info.get("status") == "exact_policy_match"
            and preview.diff_preview is not None
            and not preview.diff_preview.get("is_changed")
            and action == "update_existing"
        ):
            if has_assignment_decision:
                success, message = self.persistence.save_policy_from_extraction(
                    payload, commit=commit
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
        success, message = self.persistence.save_policy_from_extraction(
            payload, commit=commit
        )
        return PolicyReviewSaveResult(
            success=bool(success),
            message=message or "",
            duplicate_action=action,
            updated_existing=bool(has_existing_policy and success and action == "update_existing"),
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
    ) -> tuple[bool, str]:
        return self.persistence.save_with_relationship(
            copy.deepcopy(extraction_result),
            related_policy_id,
            relationship_type,
            commit=commit,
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
