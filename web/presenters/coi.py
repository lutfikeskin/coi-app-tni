"""Display models for the Create COI policy + holder shell and composition jobs."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4
from urllib.parse import urlencode

from core.application.dto.coi import CoiCompositionJobRead, CoiPageRead, CoiPolicyContext
from core.application.dto.policies import PolicySummary


@dataclass(frozen=True)
class CoiSearchResultView:
    policy_id: int
    policy_number: str
    insured_name: str
    carrier: str
    status: str
    select_action: str


@dataclass(frozen=True)
class CoiHolderView:
    name: str
    address_summary: str
    email: str
    selected: bool
    select_action: str


@dataclass(frozen=True)
class CoiPolicyContextView:
    policy_id: int
    policy_number: str
    insured_name: str
    business_name: str
    carrier_name: str
    underwriter_name: str
    naic_number: str
    policy_type: str
    status: str
    effective_date: str
    expiration_date: str
    insured_address_line: str
    vehicle_count: str
    driver_count: str
    eligible: bool
    ineligible_reason: str
    detail_href: str


@dataclass(frozen=True)
class CreateCoiView:
    mode: str
    search_query: str
    selected_policy_id: int | None
    selected_holder_name: str
    policy: CoiPolicyContextView | None
    holders: tuple[CoiHolderView, ...]
    search_results: tuple[CoiSearchResultView, ...]
    missing_policy: bool
    notice: str
    page_note: str
    search_action: str
    select_policy_action: str
    select_holder_action: str
    generate_action: str
    can_generate: bool
    generate_idempotency_key: str
    validation_errors: tuple[str, ...]
    validation_warnings: tuple[str, ...]
    mode_single_href: str
    mode_bulk_href: str
    clear_policy_href: str


@dataclass(frozen=True)
class CreateCoiJobView:
    job_uuid: str
    status: str
    policy_id: int | None
    policy_number: str
    insured_name: str
    holder_name: str
    coi_type: str
    filename: str
    warnings: tuple[str, ...]
    byte_count: str
    expires_at: str
    artifact_ready: bool
    download_href: str
    preview_href: str
    back_href: str
    page_note: str


def _fmt_date(value) -> str:
    if value is None:
        return "—"
    return value.strftime("%Y-%m-%d")


def _fmt_optional(value) -> str:
    text = str(value or "").strip()
    return text if text else "—"


def _address_line(policy: CoiPolicyContext) -> str:
    parts = [
        str(policy.insured_address or "").strip(),
        str(policy.insured_city or "").strip(),
        " ".join(
            p
            for p in (
                str(policy.insured_state_code or "").strip(),
                str(policy.insured_zip or "").strip(),
            )
            if p
        ).strip(),
    ]
    compact = ", ".join(p for p in parts if p)
    return compact if compact else "—"


def _page_query(
    *,
    policy_id: int | None,
    holder: str | None,
    mode: str,
    query: str = "",
) -> str:
    params: dict[str, str] = {}
    if policy_id is not None:
        params["policy_id"] = str(int(policy_id))
    if holder:
        params["holder"] = holder
    if mode and mode != "single":
        params["mode"] = mode
    if query:
        params["query"] = query
    return urlencode(params)


def present_create_coi(page: CoiPageRead, *, notice: str = "") -> CreateCoiView:
    policy_view = None
    if page.policy is not None:
        policy = page.policy
        policy_view = CoiPolicyContextView(
            policy_id=policy.policy_id,
            policy_number=_fmt_optional(policy.policy_number),
            insured_name=_fmt_optional(policy.insured_name),
            business_name=_fmt_optional(policy.business_name),
            carrier_name=_fmt_optional(policy.carrier_name),
            underwriter_name=_fmt_optional(policy.underwriter_name),
            naic_number=_fmt_optional(policy.naic_number),
            policy_type=_fmt_optional(policy.policy_type),
            status=_fmt_optional(policy.status),
            effective_date=_fmt_date(policy.effective_date),
            expiration_date=_fmt_date(policy.expiration_date),
            insured_address_line=_address_line(policy),
            vehicle_count=str(policy.vehicle_count),
            driver_count=str(policy.driver_count),
            eligible=policy.eligible,
            ineligible_reason=policy.ineligible_reason or "",
            detail_href=f"/database/policies/{policy.policy_id}?back=/coi/create",
        )

    search_results: list[CoiSearchResultView] = []
    if page.search_results is not None:
        for item in page.search_results.items:
            assert isinstance(item, PolicySummary)
            search_results.append(
                CoiSearchResultView(
                    policy_id=item.id,
                    policy_number=item.policy_number or "No policy number",
                    insured_name=item.insured_name or "—",
                    carrier=item.carrier_name or "Carrier not recorded",
                    status=item.status or "—",
                    select_action="/coi/create/select-policy",
                )
            )

    holders = tuple(
        CoiHolderView(
            name=holder.name,
            address_summary=holder.address_summary,
            email=holder.email,
            selected=holder.selected,
            select_action="/coi/create/select-holder",
        )
        for holder in page.holders
    )

    base_policy_id = page.selected_policy_id
    base_holder = page.selected_holder_name
    mode = page.mode or "single"
    can_generate = bool(
        policy_view is not None
        and policy_view.eligible
        and base_holder
        and mode == "single"
    )
    return CreateCoiView(
        mode=mode,
        search_query=page.search_query or "",
        selected_policy_id=base_policy_id,
        selected_holder_name=base_holder or "",
        policy=policy_view,
        holders=holders,
        search_results=tuple(search_results),
        missing_policy=page.missing_policy,
        notice=notice or page.notice or "",
        page_note=(
            "Select a policy and certificate holder, then generate a single PDF. "
            "Coverage editors, bulk ZIP, and Gmail drafts remain in Streamlit "
            "until later Wave 4 increments."
        ),
        search_action="/coi/create",
        select_policy_action="/coi/create/select-policy",
        select_holder_action="/coi/create/select-holder",
        generate_action="/coi/create/generate",
        can_generate=can_generate,
        generate_idempotency_key=str(uuid4()),
        validation_errors=page.validation_errors,
        validation_warnings=page.validation_warnings,
        mode_single_href="/coi/create?"
        + _page_query(
            policy_id=base_policy_id,
            holder=base_holder,
            mode="single",
            query=page.search_query,
        ),
        mode_bulk_href="/coi/create?"
        + _page_query(
            policy_id=base_policy_id,
            holder=base_holder,
            mode="bulk",
            query=page.search_query,
        ),
        clear_policy_href="/coi/create?"
        + _page_query(
            policy_id=None,
            holder=base_holder,
            mode=mode,
            query="",
        ),
    )


def present_create_coi_job(detail: CoiCompositionJobRead) -> CreateCoiJobView:
    back_params = _page_query(
        policy_id=detail.policy_id,
        holder=detail.holder_name or None,
        mode="single",
    )
    return CreateCoiJobView(
        job_uuid=detail.job_uuid,
        status=detail.status,
        policy_id=detail.policy_id,
        policy_number=_fmt_optional(detail.policy_number),
        insured_name=_fmt_optional(detail.insured_name),
        holder_name=_fmt_optional(detail.holder_name),
        coi_type=_fmt_optional(detail.coi_type),
        filename=_fmt_optional(detail.filename),
        warnings=detail.warnings,
        byte_count=str(detail.byte_count) if detail.byte_count is not None else "—",
        expires_at=_fmt_date(detail.expires_at.date()) if detail.expires_at else "—",
        artifact_ready=detail.artifact_ready,
        download_href=f"/coi/create/jobs/{detail.job_uuid}/artifact",
        preview_href=f"/coi/create/jobs/{detail.job_uuid}/preview",
        back_href=f"/coi/create?{back_params}" if back_params else "/coi/create",
        page_note=(
            "This certificate PDF is a short-lived private artifact. "
            "Gmail delivery and bulk ZIP remain in Streamlit / later increments."
        ),
    )


def create_coi_redirect_url(
    *,
    policy_id: int | None = None,
    holder: str | None = None,
    mode: str = "single",
) -> str:
    query = _page_query(policy_id=policy_id, holder=holder, mode=mode)
    return f"/coi/create?{query}" if query else "/coi/create"
