"""Display models for the Create Cancellation Request page."""

from __future__ import annotations

from dataclasses import dataclass, replace
from urllib.parse import urlencode

from core.application.dto.coi import CoiPolicyContext
from core.application.dto.policies import PolicySummary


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
    search_total: int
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
    # A policy is selected but no preview exists yet: offer the Preview button.
    # Opening the page never generates one (that would write on a GET).
    can_preview: bool = False
    # Rendered into a whole page after a native (non-HTMX) submit: keep a
    # button to preview again, since edits cannot trigger one there.
    native: bool = False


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


def _sanitize_policy_for_form(policy: CoiPolicyContext | None) -> CoiPolicyContext | None:
    if policy is None:
        return None
    return replace(
        policy,
        insured_name=policy.insured_name or "",
        carrier_name=policy.carrier_name or "",
        naic_number=policy.naic_number or "",
        insured_address=policy.insured_address or "",
        insured_city=policy.insured_city or "",
        insured_state_code=policy.insured_state_code or "",
        insured_zip=policy.insured_zip or "",
    )


def present_cancellation(
    *,
    search_query: str,
    selected_policy_id: int | None,
    policy: CoiPolicyContext | None,
    search_items: tuple[PolicySummary, ...],
    search_total: int = 0,
    default_policy_type: str = "",
    agency_code: str = "",
    missing_policy: bool = False,
    notice: str = "",
    default_cancellation_date: str = "",
) -> CancellationPage:
    base_qs = urlencode({"query": search_query}) if search_query else ""
    return CancellationPage(
        search_query=search_query,
        search_total=max(search_total, len(search_items)),
        selected_policy_id=selected_policy_id,
        policy=_sanitize_policy_for_form(policy),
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
    # The stored preview carries the policy, insured name and correlation id;
    # the download URL identifies only the preview.
    return CancellationPreviewPanel(
        ok=not errors,
        preview_href=f"/cancellation/create/artifact/{preview_key}",
        download_href=f"/cancellation/create/artifact/{preview_key}/download",
        filename=filename,
        errors=errors,
        warnings=warnings,
        has_last_good=True,
    )
