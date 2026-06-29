"""Framework-neutral policy review and save orchestration."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from core.audit import AuditActor
from core.application.policy_services import ACCOUNT_TYPE_BY_POLICY, PolicyPersistenceService


EXISTING_POLICY_STATUSES = {
    "exact_policy_match",
    "exact_number_carrier_conflict",
}


@dataclass(frozen=True)
class PolicyReviewPreview:
    duplicate_info: dict[str, Any]
    diff_preview: dict[str, Any] | None
    has_existing_policy: bool
    duplicate_action: str
    primary_label: str
    next_label: str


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
        return " * ".join(parts) if parts else "No changes made."


class PolicyReviewService:
    """Application service for policy extraction review workflows."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.persistence = PolicyPersistenceService(session, actor=actor)

    def preview(self, extraction_result: dict[str, Any]) -> PolicyReviewPreview:
        duplicate_info = self.persistence.detect_duplicate_for_extraction(extraction_result)
        diff_preview = None
        existing_id = duplicate_info.get("existing_policy_id")
        if existing_id:
            existing_policy = self.persistence.get_policy_by_id(existing_id)
            if existing_policy:
                diff_preview = self.persistence.preview_update_from_extraction(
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
            primary_label="Update Current Policy" if has_existing_policy else "Create New Policy",
            next_label="Update & Next" if has_existing_policy else "Create & Next",
        )

    def save_reviewed(
        self,
        extraction_result: dict[str, Any],
        *,
        has_existing_policy: bool | None = None,
    ) -> PolicyReviewSaveResult:
        if has_existing_policy is None:
            has_existing_policy = self.preview(extraction_result).has_existing_policy
        duplicate_action = "update_existing" if has_existing_policy else "create_new"
        payload = copy.deepcopy(extraction_result)
        payload["_duplicate_action"] = duplicate_action
        success, message = self.persistence.save_policy_from_extraction(payload)
        return PolicyReviewSaveResult(
            success=bool(success),
            message=message or "",
            duplicate_action=duplicate_action,
            updated_existing=bool(has_existing_policy and success),
        )

    def save_with_relationship(
        self,
        extraction_result: dict[str, Any],
        related_policy_id: int,
        relationship_type: str,
    ) -> tuple[bool, str]:
        return self.persistence.save_with_relationship(
            copy.deepcopy(extraction_result),
            related_policy_id,
            relationship_type,
        )

    def save_manual_policy(self, policy_payload: dict[str, Any]) -> tuple[bool, str]:
        policy = self.persistence.create_policy_from_dict(copy.deepcopy(policy_payload))
        return self.persistence.save_policy_object(policy)

    def save_endorsement(self, payload: dict[str, Any]) -> tuple[bool, str]:
        return self.persistence.save_policy_from_extraction(copy.deepcopy(payload))

    def search_policies(self, term: str | None = None, *, limit: int = 100, offset: int = 0):
        return self.persistence.search_policies(term, limit=limit, offset=offset)

    def get_policy_by_number(self, policy_number: str):
        return self.persistence.get_policy_by_number(policy_number)

    @classmethod
    def completeness_score(cls, policy_data: dict[str, Any], document_type: str | None) -> dict[str, Any]:
        return PolicyPersistenceService.compute_completeness_score(policy_data, document_type)

    @staticmethod
    def account_type_for_policy_type(policy_type: str) -> str:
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

            duplicate_info = self.persistence.detect_duplicate_for_extraction(data)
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
