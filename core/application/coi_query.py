"""Read helpers for the Create COI web shell (policy context + holder library)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from core.application.dto.coi import (
    COI_MODES,
    CoiHolderOption,
    CoiPageRead,
    CoiPolicyContext,
)
from core.application.dto.policies import PolicySearchQuery
from core.application.coi_workflow import COIWorkflowService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from modules.coi.holders import DEFAULT_HOLDERS_PATH, build_full_address, load_coi_holders


class CoiQueryService:
    """Build detached Create COI page reads; no PDF or Gmail side effects."""

    def __init__(
        self,
        session: Session,
        *,
        actor: AuditActor | None = None,
        holders_path: str | Path | None = None,
    ) -> None:
        self.session = session
        self.actor = actor
        self.portfolio = PortfolioService(session, actor=actor)
        self.holders_path = Path(holders_path) if holders_path is not None else DEFAULT_HOLDERS_PATH

    def build_page(
        self,
        *,
        policy_id: int | None = None,
        holder_name: str | None = None,
        mode: str = "single",
        search_query: str = "",
        search_page_size: int = 10,
    ) -> CoiPageRead:
        cleaned_mode = (mode or "single").strip().lower()
        if cleaned_mode not in COI_MODES:
            cleaned_mode = "single"
        query = (search_query or "").strip()
        selected_holder = (holder_name or "").strip() or None

        search_results = None
        if query:
            search_results = self.portfolio.list_policy_summaries(
                PolicySearchQuery(query=query, page=1, page_size=search_page_size)
            )

        policy_ctx = None
        missing_policy = False
        if policy_id is not None:
            policy_ctx = self.policy_context(int(policy_id))
            if policy_ctx is None:
                missing_policy = True

        holders = self.list_holders(selected_name=selected_holder)
        if selected_holder and not any(item.selected for item in holders):
            selected_holder = None

        return CoiPageRead(
            mode=cleaned_mode,
            search_query=query,
            selected_policy_id=policy_ctx.policy_id if policy_ctx is not None else None,
            selected_holder_name=selected_holder,
            policy=policy_ctx,
            holders=holders,
            search_results=search_results,
            missing_policy=missing_policy,
        )

    def policy_context(self, policy_id: int) -> CoiPolicyContext | None:
        policy = self.portfolio.get_policy_by_id(int(policy_id))
        if policy is None:
            return None
        payload = COIWorkflowService(
            session=self.session,
            actor=self.actor,
        ).build_generation_payload(policy)
        status = str(getattr(policy, "status", None) or "active").strip().lower() or "active"
        eligible = status not in {"canceled", "rescinded"}
        ineligible_reason = None
        if not eligible:
            ineligible_reason = (
                f"This policy status is {status}; certificate generation may be restricted."
            )
        insured_name = str(payload.get("insured_name") or policy.insured_name or "").strip()
        policy_number = str(payload.get("policy_number") or policy.policy_number or "").strip()
        if not insured_name or not policy_number:
            eligible = False
            ineligible_reason = (
                ineligible_reason
                or "Insured name and policy number are required before composing a COI."
            )
        return CoiPolicyContext(
            policy_id=int(policy.id),
            policy_number=policy_number or "—",
            insured_name=insured_name or "—",
            business_name=getattr(policy, "business_name", None),
            carrier_name=(
                str(payload.get("display_carrier_name") or "").strip()
                or getattr(policy, "carrier_name", None)
            ),
            underwriter_name=getattr(policy, "underwriter_name", None),
            naic_number=(
                str(payload.get("naic_number") or "").strip()
                or getattr(policy, "naic_number", None)
            ),
            policy_type=getattr(policy, "policy_type", None),
            status=status,
            effective_date=payload.get("effective_date") or getattr(policy, "effective_date", None),
            expiration_date=payload.get("expiration_date")
            or getattr(policy, "expiration_date", None),
            insured_address=payload.get("insured_address"),
            insured_city=payload.get("insured_city"),
            insured_state_code=payload.get("insured_state_code"),
            insured_zip=payload.get("insured_zip"),
            vehicle_count=len(getattr(policy, "vehicles", None) or []),
            driver_count=len(getattr(policy, "drivers", None) or []),
            eligible=eligible,
            ineligible_reason=ineligible_reason,
        )

    def list_holders(self, *, selected_name: str | None = None) -> tuple[CoiHolderOption, ...]:
        selected = (selected_name or "").strip()
        selected_key = selected.casefold() if selected else ""
        options: list[CoiHolderOption] = []
        try:
            companies = load_coi_holders(self.holders_path)
        except Exception:
            companies = {}
        for name in sorted(companies.keys(), key=lambda value: value.casefold()):
            record = companies[name]
            summary = build_full_address(
                record.get("address", ""),
                record.get("city", ""),
                record.get("state", ""),
                record.get("zip", ""),
            ).replace("\n", ", ")
            options.append(
                CoiHolderOption(
                    name=name,
                    address_summary=summary or "No address on file",
                    email=str(record.get("email") or "").strip(),
                    selected=bool(selected_key) and name.casefold() == selected_key,
                )
            )
        return tuple(options)
