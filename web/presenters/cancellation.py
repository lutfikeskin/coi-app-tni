"""Display models for the Create Cancellation Request page."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from core.application.dto.coi import CoiPolicyContext
from core.application.dto.policies import PolicySummary
from modules.cancellation.generator import (
    agency_code_for_carrier,
    default_account_type_label,
)


@dataclass(frozen=True)
class CancellationSearchResultView:
    policy_id: int
    policy_number: str
    insured_name: str
    carrier: str
    status: str
    select_action: str


@dataclass(frozen=True)
class CancellationPage:
    search_query: str
    selected_policy_id: int | None
    policy: CoiPolicyContext | None
    search_results: tuple[CancellationSearchResultView, ...]
    missing_policy: bool
    notice: str
    search_action: str
    select_action: str
    preview_action: str
    page_note: str
    default_cancellation_date: str
    default_policy_type: str
    agency_code: str
    clear_policy_href: str


@dataclass(frozen=True)
class CancellationPreviewPanel:
    ok: bool
    preview_href: str
    download_href: str
    filename: str
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    has_last_good: bool


def present_search_results(
    items: tuple[PolicySummary, ...],
    *,
    select_action: str,
) -> tuple[CancellationSearchResultView, ...]:
    return tuple(
        CancellationSearchResultView(
            policy_id=item.id,
            policy_number=item.policy_number or "No policy number",
            insured_name=item.insured_name or "—",
            carrier=item.carrier_name or "Carrier not recorded",
            status=item.status or "—",
            select_action=select_action,
        )
        for item in items
    )


def _policy_type_default(policy) -> str:
    return default_account_type_label(getattr(policy, "account_type", None))


def _agency_code_default(policy) -> str:
    from core.application.coi_workflow import COIWorkflowService
    payload = COIWorkflowService().build_generation_payload(policy)
    return agency_code_for_carrier(
        payload.get("carrier_name"),
        payload.get("display_carrier_name"),
        payload.get("underwriter_name"),
    )


def present_cancellation(
    *,
    search_query: str,
    selected_policy_id: int | None,
    policy: CoiPolicyContext | None,
    search_items: tuple[PolicySummary, ...],
    policy_orm=None,
    missing_policy: bool = False,
    notice: str = "",
    default_cancellation_date: str = "",
) -> CancellationPage:
    base_qs = urlencode({"query": search_query}) if search_query else ""
    default_policy_type = _policy_type_default(policy_orm) if policy_orm else ""
    agency_code = _agency_code_default(policy_orm) if policy_orm else ""
    return CancellationPage(
        search_query=search_query,
        selected_policy_id=selected_policy_id,
        policy=policy,
        search_results=present_search_results(
            search_items,
            select_action="/cancellation/create/select-policy",
        ),
        missing_policy=missing_policy,
        notice=notice,
        search_action="/cancellation/create" + (f"?{base_qs}" if base_qs else ""),
        select_action="/cancellation/create/select-policy",
        preview_action="/cancellation/create/preview",
        page_note="Generate a cancellation request using data from an existing policy.",
        default_cancellation_date=default_cancellation_date,
        default_policy_type=default_policy_type,
        agency_code=agency_code,
        clear_policy_href="/cancellation/create",
    )


def present_preview(
    *,
    preview_key: str,
    filename: str,
    policy_id: int,
    insured_name: str,
    correlation_id: str,
    errors: tuple[str, ...] = (),
    warnings: tuple[str, ...] = (),
) -> CancellationPreviewPanel:
    from urllib.parse import urlencode
    download_qs = urlencode(
        {
            "policy_id": str(policy_id),
            "insured_name": str(insured_name or ""),
            "correlation_id": correlation_id,
        }
    )
    return CancellationPreviewPanel(
        ok=not errors,
        preview_href=f"/cancellation/create/artifact/{preview_key}",
        download_href=f"/cancellation/create/artifact/{preview_key}/download?{download_qs}",
        filename=filename,
        errors=errors,
        warnings=warnings,
        has_last_good=True,
    )
