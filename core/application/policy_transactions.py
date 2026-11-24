"""Policy transaction ledger helpers."""

from __future__ import annotations

from datetime import datetime

from core.database import (
    Policy,
    PolicyEndorsement,
    PolicyLink,
    PolicyRelationship,
    PolicyTerm,
    PolicyTransaction,
)

DEFAULT_TENANT_ID = 1


class PolicyTransactionService:
    def __init__(self, session):
        self.session = session

    def record_issuance(
        self, policy: Policy, *, change_summary: str | None = None
    ) -> PolicyTransaction | None:
        if not policy.policy_term_id:
            return None
        return self._add_transaction(
            policy_term_id=policy.policy_term_id,
            transaction_type="issuance",
            change_summary=change_summary or "Policy saved from extraction",
        )

    def record_endorsement(
        self,
        policy: Policy,
        endorsement: PolicyEndorsement,
        *,
        change_summary: str | None = None,
    ) -> PolicyTransaction | None:
        if not policy.policy_term_id:
            return None
        payload = {
            "endorsement_id": endorsement.id,
            "endorsement_type": endorsement.endorsement_type,
            "endorsement_form_number": endorsement.endorsement_form_number,
            "file_hash": endorsement.file_hash,
        }
        return self._add_transaction(
            policy_term_id=policy.policy_term_id,
            transaction_type="endorsement",
            change_summary=change_summary or endorsement.changes_summary,
            raw_payload=payload,
            effective_at=endorsement.effective_date,
        )

    def record_re_extraction_update(
        self,
        policy: Policy,
        update_type: str,
    ) -> PolicyTransaction | None:
        if not policy.policy_term_id:
            return None
        return self._add_transaction(
            policy_term_id=policy.policy_term_id,
            transaction_type="re_extraction",
            change_summary=f"AI re-extraction: {update_type}",
            raw_payload={"update_type": update_type},
        )

    def record_manual_edit(
        self,
        policy: Policy,
        *,
        changed_fields: list[str] | None = None,
    ) -> PolicyTransaction | None:
        if not policy.policy_term_id:
            return None
        fields = [field for field in (changed_fields or []) if field]
        summary = "Manual edit"
        if fields:
            summary = f"Manual edit: {', '.join(fields)}"
        return self._add_transaction(
            policy_term_id=policy.policy_term_id,
            transaction_type="manual_edit",
            change_summary=summary,
            raw_payload={"changed_fields": fields},
        )

    def record_relationship_link(self, relationship: PolicyRelationship) -> PolicyLink | None:
        from_policy = self.session.get(Policy, relationship.policy_id)
        to_policy = self.session.get(Policy, relationship.related_policy_id)
        if not from_policy or not to_policy:
            return None
        if not from_policy.policy_master_id or not to_policy.policy_master_id:
            return None
        if from_policy.policy_master_id == to_policy.policy_master_id:
            return None

        link_type = relationship.relationship_type or "related"
        if link_type in {"renewal", "rewrite", "canceled_replaced", "cancel_replace"}:
            mapped = (
                "renewal"
                if link_type == "renewal"
                else "rewrite"
                if link_type == "rewrite"
                else "cancel_replace"
            )
        else:
            mapped = "related"

        exists = (
            self.session.query(PolicyLink)
            .filter_by(
                from_master_id=from_policy.policy_master_id,
                to_master_id=to_policy.policy_master_id,
                link_type=mapped,
            )
            .first()
        )
        if exists:
            return exists

        link_tenant_id = (
            int(from_policy.tenant_id) if from_policy.tenant_id is not None else DEFAULT_TENANT_ID
        )
        link = PolicyLink(
            tenant_id=link_tenant_id,
            from_master_id=from_policy.policy_master_id,
            to_master_id=to_policy.policy_master_id,
            link_type=mapped,
        )
        self.session.add(link)
        self.session.flush()
        return link

    def _add_transaction(
        self,
        *,
        policy_term_id: int,
        transaction_type: str,
        change_summary: str | None,
        raw_payload: dict | None = None,
        effective_at=None,
    ) -> PolicyTransaction:
        term = self.session.get(PolicyTerm, policy_term_id)
        txn_tenant_id = (
            int(term.tenant_id)
            if term is not None and term.tenant_id is not None
            else DEFAULT_TENANT_ID
        )
        txn = PolicyTransaction(
            tenant_id=txn_tenant_id,
            policy_term_id=policy_term_id,
            transaction_type=transaction_type,
            transaction_status="posted",
            transaction_effective_at=effective_at or datetime.utcnow(),
            change_summary=change_summary,
            raw_payload=raw_payload,
        )
        self.session.add(txn)
        self.session.flush()
        return txn
