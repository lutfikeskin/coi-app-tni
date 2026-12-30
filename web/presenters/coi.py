"""Display models for the Create COI policy + holder shell and composition jobs."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode
from uuid import uuid4

from core import business_time
from core.application.coi_composition import (
    COI_GENERATE_BULK_ZIP_JOB_TYPE,
    MAX_BULK_HOLDERS,
)
from core.application.coi_coverage_overrides import WEB_GL_LIMITS_OPTIONS
from core.application.coi_gmail_drafts import CoiBulkDraftState, CoiSingleDraftState
from core.application.coi_own_name import (
    COI_HOLDER_SOURCE_INSURED,
    OWN_NAME_COI_TYPE,
    is_own_name,
)
from core.application.dto.coi import (
    COI_DESC_FONT_SIZES,
    COI_TYPES,
    CoiComposeDefaults,
    CoiCompositionJobRead,
    CoiHolderRecord,
    CoiHolderSearchRead,
    CoiPageRead,
    CoiPolicyContext,
    CoiPreviewRead,
    CoiSlot,
    CoiVehicleOption,
)
from core.application.dto.policies import PolicySummary
from core.application.policy_normalization import format_policy_type_label
from modules.coi.holders import build_full_address
from web.presenters.gmail import GmailStatusView

DEFAULT_WEB_COI_TYPE = "Additional Insured"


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
    select_label: str


@dataclass(frozen=True)
class CoiHolderEditView:
    """Edit form for the selected library holder.

    ``values`` are what the inputs show (the submitted values after a refused
    edit); ``expected`` are the stored values, sent back so an edit made
    against a holder that changed meanwhile is refused.
    """

    action: str
    values: CoiHolderRecord
    expected: CoiHolderRecord
    cancel_href: str
    errors: tuple[str, ...] = ()

    @property
    def is_open(self) -> bool:
        return bool(self.errors)


@dataclass(frozen=True)
class CoiHolderSearchView:
    mode: str
    selected_policy_id: int | None
    selected_holder_names: tuple[str, ...]
    selected_holder_count: int
    max_bulk_holders: int
    holder_search_query: str
    holder_match_count: int
    holder_has_more: bool
    holder_result_limit: int
    holder_search_action: str
    holders: tuple[CoiHolderView, ...]
    select_holder_action: str


@dataclass(frozen=True)
class CoiVehicleOptionView:
    id: int
    label: str
    selected: bool


@dataclass(frozen=True)
class CoiGlCustomFieldView:
    name: str
    label: str
    value: str


@dataclass(frozen=True)
class CoiComposeView:
    has_general_liability: bool
    gl_limits_preset: str
    gl_preset_options: tuple[str, ...]
    has_auto_liability: bool
    liability_limit: str
    has_cargo: bool
    cargo_limit: str
    cargo_deductible: str
    has_reefer: bool
    reefer_limit: str
    reefer_deductible: str
    slots: tuple[CoiSlot, ...]
    exclusions: tuple[str, ...]
    simple_auto: bool
    own_damage: bool
    recorded_gl: bool
    ntl_options: tuple[tuple[str, str], ...]
    gl_options: tuple[tuple[str, str], ...]
    ntl_source: str
    gl_source: str
    include_physical_damage: bool
    damage_issue: str
    damage_scheduled: bool
    comp_deductible: str
    coll_deductible: str
    description: str
    description_dirty: bool
    desc_font_size: int
    desc_font_size_options: tuple[int, ...]
    cargo_disabled: bool
    vehicles: tuple[CoiVehicleOptionView, ...]
    show_vehicles: bool
    gl_custom_fields: tuple[CoiGlCustomFieldView, ...]
    show_editor: bool
    warn_gl: bool
    warn_auto: bool
    warn_cargo: bool
    warn_reefer: bool
    hint_gl: bool
    hint_auto: bool
    hint_cargo: bool
    hint_reefer: bool
    insured_name: str
    insured_address: str
    insured_city: str
    insured_state_code: str
    insured_zip: str
    carrier_name: str
    naic_number: str
    holder_name: str
    holder_address: str
    holder_city: str
    holder_state: str
    holder_zip: str
    holder_email: str


@dataclass(frozen=True)
class CoiDriverView:
    full_name: str
    status_label: str
    license_label: str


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
    drivers: tuple[CoiDriverView, ...]
    eligible: bool
    ineligible_reason: str
    detail_href: str


@dataclass(frozen=True)
class CreateCoiView:
    mode: str
    search_query: str
    selected_policy_id: int | None
    selected_holder_name: str
    selected_holder_summary: str
    selected_holder_names: tuple[str, ...]
    selected_holder_count: int
    max_bulk_holders: int
    holder_search_query: str
    holder_match_count: int
    holder_has_more: bool
    holder_result_limit: int
    holder_search_action: str
    policy: CoiPolicyContextView | None
    holders: tuple[CoiHolderView, ...]
    search_results: tuple[CoiSearchResultView, ...]
    search_total: int
    compose: CoiComposeView | None
    customer_choices: tuple[tuple[int, str], ...]
    missing_policy: bool
    notice: str
    page_note: str
    search_action: str
    select_policy_action: str
    select_holder_action: str
    generate_action: str
    can_generate: bool
    generate_label: str
    generate_idempotency_key: str
    validation_errors: tuple[str, ...]
    validation_warnings: tuple[str, ...]
    mode_single_href: str
    mode_bulk_href: str
    clear_policy_href: str
    clear_holders_href: str
    add_holder_action: str
    compose_reactive_action: str
    coi_type: str
    generated_job_uuid: str = ""
    generation_success: str = ""
    generation_error: str = ""
    download_href: str = ""
    download_label: str = ""
    auto_download_href: str = ""
    can_draft_email: bool = False
    draft_email_action: str = ""
    draft_email_label: str = "Gmail Draft"
    draft_email_disabled_reason: str = ""
    draft_recipient: str = ""
    draft_status_message: str = ""
    draft_provider_url: str = ""
    holder_edit: CoiHolderEditView | None = None
    # "insured" when the holder is the named insured itself (own-name certificate).
    holder_source: str = ""
    # Link that makes the insured the holder; empty when not offered (no policy, bulk).
    own_name_href: str = ""

    @property
    def own_name(self) -> bool:
        return is_own_name(self.holder_source)


@dataclass(frozen=True)
class CreateCoiGenerationResultView:
    """Post-generate download/draft affordances for the Create COI page."""

    generated_job_uuid: str = ""
    generation_success: str = ""
    generation_error: str = ""
    download_href: str = ""
    download_label: str = ""
    auto_download_href: str = ""
    can_draft_email: bool = False
    draft_email_action: str = ""
    draft_email_label: str = "Gmail Draft"
    draft_email_disabled_reason: str = "Generate a certificate first, then draft an email."
    draft_recipient: str = ""
    draft_status_message: str = ""
    draft_provider_url: str = ""


@dataclass(frozen=True)
class CoiPreviewPanelView:
    """Draft/live preview panel state; either a rendered preview or an error banner."""

    ok: bool
    preview_href: str = ""
    download_href: str = ""
    filename: str = ""
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    has_last_good: bool = False


@dataclass(frozen=True)
class CreateCoiJobView:
    job_uuid: str
    status: str
    policy_id: int | None
    policy_number: str
    insured_name: str
    holder_name: str
    holder_names: tuple[str, ...]
    coi_type: str
    filename: str
    warnings: tuple[str, ...]
    byte_count: str
    expires_at: str
    artifact_ready: bool
    previewable: bool
    is_bulk: bool
    generated_count: str
    failed_count: str
    download_label: str
    download_href: str
    preview_href: str
    back_href: str
    page_note: str
    heading: str


@dataclass(frozen=True)
class CoiGmailDraftRowView:
    operation_uuid: str
    holder_name: str
    recipient_display: str
    cc_display: str
    status: str
    status_label: str
    error_message: str
    provider_url: str
    can_retry: bool
    can_reconcile: bool


_GMAIL_STATUS_LABELS = {
    "prepared": "Prepared",
    "queued": "Queued",
    "processing": "Creating draft…",
    "succeeded": "Draft created",
    "failed": "Failed",
    "ambiguous": "Needs review",
}


def _present_gmail_row(result) -> CoiGmailDraftRowView:
    return CoiGmailDraftRowView(
        operation_uuid=result.operation_uuid,
        holder_name=result.holder_name,
        recipient_display=result.recipient_display,
        cc_display=result.cc_display,
        status=result.status,
        status_label=_GMAIL_STATUS_LABELS.get(result.status, result.status),
        error_message=result.error_message,
        provider_url=result.provider_url,
        can_retry=result.status == "failed",
        can_reconcile=result.status == "ambiguous",
    )


@dataclass(frozen=True)
class CoiSingleGmailPanelView:
    job_uuid: str
    holder_name: str
    default_recipient: str
    default_cc: str
    default_subject: str
    default_body: str
    current: CoiGmailDraftRowView | None
    show_create_form: bool
    show_recipient_field: bool
    create_button_label: str
    show_reconcile_form: bool
    show_create_another_form: bool


@dataclass(frozen=True)
class CoiBulkGmailPanelView:
    job_uuid: str
    holder_names: tuple[str, ...]
    batch_uuid: str
    prepared: bool
    rows: tuple[CoiGmailDraftRowView, ...]
    skipped_holders: tuple[str, ...]
    succeeded_count: int
    failed_count: int
    ambiguous_count: int
    outstanding_count: int
    all_done: bool


@dataclass(frozen=True)
class CoiJobGmailView:
    job_uuid: str
    is_bulk: bool
    connected: bool
    status_label: str
    error: str
    single: CoiSingleGmailPanelView | None
    bulk: CoiBulkGmailPanelView | None
    show_panel: bool


def present_coi_job_gmail(
    *,
    job_uuid: str,
    gmail_status: GmailStatusView,
    is_bulk: bool,
    single: CoiSingleDraftState | None,
    bulk: CoiBulkDraftState | None,
    error: str = "",
) -> CoiJobGmailView:
    single_view = None
    if single is not None:
        current_status = single.current.status if single.current else None
        single_view = CoiSingleGmailPanelView(
            job_uuid=single.job_uuid,
            holder_name=single.holder_name,
            default_recipient=single.default_recipient,
            default_cc=single.default_cc,
            default_subject=single.default_subject,
            default_body=single.default_body,
            current=_present_gmail_row(single.current) if single.current else None,
            show_create_form=current_status in {None, "failed", "queued", "processing"},
            show_recipient_field=current_status is None,
            create_button_label={
                "failed": "Retry Gmail draft",
                "queued": "Resume draft creation",
                "processing": "Resume draft creation",
            }.get(current_status, "Create Gmail draft"),
            show_reconcile_form=current_status == "ambiguous",
            show_create_another_form=current_status == "succeeded",
        )
    bulk_view = None
    if bulk is not None:
        rows = tuple(_present_gmail_row(item) for item in bulk.rows)
        succeeded_count = sum(row.status == "succeeded" for row in rows)
        failed_count = sum(row.status == "failed" for row in rows)
        ambiguous_count = sum(row.status == "ambiguous" for row in rows)
        outstanding_count = len(rows) - succeeded_count - failed_count - ambiguous_count
        bulk_view = CoiBulkGmailPanelView(
            job_uuid=bulk.job_uuid,
            holder_names=bulk.holder_names,
            batch_uuid=bulk.batch_uuid,
            prepared=bulk.prepared,
            rows=rows,
            skipped_holders=bulk.skipped_holders,
            succeeded_count=succeeded_count,
            failed_count=failed_count,
            ambiguous_count=ambiguous_count,
            outstanding_count=max(0, outstanding_count),
            all_done=bool(rows) and outstanding_count <= 0,
        )
    return CoiJobGmailView(
        job_uuid=job_uuid,
        is_bulk=is_bulk,
        connected=gmail_status.state == "connected",
        status_label=gmail_status.label,
        error=error,
        single=single_view,
        bulk=bulk_view,
        show_panel=single is not None or bulk is not None,
    )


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
    holders: tuple[str, ...] | list[str] | None,
    mode: str,
    query: str = "",
    job_uuid: str = "",
    download: bool = False,
    holder_source: str = "",
) -> str:
    params: list[tuple[str, str]] = []
    if policy_id is not None:
        params.append(("policy_id", str(int(policy_id))))
    own_name = is_own_name(holder_source) and (not mode or mode == "single")
    for name in () if own_name else (holders or ()):
        cleaned = str(name or "").strip()
        if cleaned:
            params.append(("holder", cleaned))
    if own_name:
        params.append(("holder_source", COI_HOLDER_SOURCE_INSURED))
    if mode and mode != "single":
        params.append(("mode", mode))
    if query:
        params.append(("query", query))
    if job_uuid:
        params.append(("job", str(job_uuid).strip()))
    if download:
        params.append(("download", "1"))
    return urlencode(params)


def _normalize_coi_type(raw: str | None) -> str:
    cleaned = (raw or DEFAULT_WEB_COI_TYPE).strip()
    return cleaned if cleaned in COI_TYPES else DEFAULT_WEB_COI_TYPE


def _holder_address_summary(compose: CoiComposeView | None) -> str:
    if compose is None:
        return ""
    return build_full_address(
        compose.holder_address,
        compose.holder_city,
        compose.holder_state,
        compose.holder_zip,
    ).replace("\n", ", ")


def _present_holder_views(options, *, mode: str) -> tuple[CoiHolderView, ...]:
    return tuple(
        CoiHolderView(
            name=holder.name,
            address_summary=holder.address_summary,
            email=holder.email,
            selected=holder.selected,
            select_action="/coi/create/select-holder",
            select_label=(
                ("Remove" if holder.selected else "Add")
                if mode == "bulk"
                else ("Selected" if holder.selected else "Select")
            ),
        )
        for holder in options
    )


def present_coi_holder_search(
    search: CoiHolderSearchRead,
    *,
    mode: str,
    policy_id: int | None,
) -> CoiHolderSearchView:
    cleaned_mode = mode if mode in {"single", "bulk"} else "single"
    return CoiHolderSearchView(
        mode=cleaned_mode,
        selected_policy_id=policy_id,
        selected_holder_names=search.selected_names,
        selected_holder_count=len(search.selected_names),
        max_bulk_holders=MAX_BULK_HOLDERS,
        holder_search_query=search.query,
        holder_match_count=search.match_count,
        holder_has_more=search.has_more,
        holder_result_limit=search.result_limit,
        holder_search_action="/coi/create/holder-search",
        holders=_present_holder_views(search.options, mode=cleaned_mode),
        select_holder_action="/coi/create/select-holder",
    )


def present_create_coi(
    page: CoiPageRead,
    *,
    notice: str = "",
    coi_type: str | None = None,
    generated_job_uuid: str = "",
    generation_success: str = "",
    generation_error: str = "",
    download_href: str = "",
    download_label: str = "",
    auto_download_href: str = "",
    can_draft_email: bool = False,
    draft_email_action: str = "",
    draft_email_label: str = "Gmail Draft",
    draft_email_disabled_reason: str = "",
    draft_recipient: str = "",
    draft_status_message: str = "",
    draft_provider_url: str = "",
    holder_edit_values: CoiHolderRecord | None = None,
    holder_edit_errors: tuple[str, ...] = (),
) -> CreateCoiView:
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
            policy_type=format_policy_type_label(policy.policy_type)
            if str(policy.policy_type or "").strip()
            else "—",
            status=_fmt_optional(policy.status),
            effective_date=_fmt_date(policy.effective_date),
            expiration_date=_fmt_date(policy.expiration_date),
            insured_address_line=_address_line(policy),
            vehicle_count=str(policy.vehicle_count),
            driver_count=str(policy.driver_count),
            drivers=tuple(
                CoiDriverView(
                    full_name=driver.full_name,
                    status_label=("Excluded driver" if driver.is_excluded else "Listed driver"),
                    license_label=(
                        f"License {driver.license_number}" if driver.license_number else ""
                    ),
                )
                for driver in policy.drivers
            ),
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

    mode = page.mode or "single"
    own_name = is_own_name(page.holder_source)
    selected_names = tuple(page.selected_holder_names or ())
    if not selected_names and page.selected_holder_name and not own_name:
        selected_names = (page.selected_holder_name,)
    holder_source = COI_HOLDER_SOURCE_INSURED if own_name else ""

    holders = _present_holder_views(page.holders, mode=mode)

    base_policy_id = page.selected_policy_id
    selected_coi_type = OWN_NAME_COI_TYPE if own_name else _normalize_coi_type(coi_type)
    can_generate = bool(
        policy_view is not None
        and policy_view.eligible
        and (selected_names or own_name)
        and mode in {"single", "bulk"}
    )
    generate_label = "Generate ZIP" if mode == "bulk" else "Generate PDF"
    compose_view = None
    if page.compose is not None and policy_view is not None and policy_view.eligible:
        compose_view = _present_compose(page.compose, coi_type=selected_coi_type)

    return CreateCoiView(
        mode=mode,
        search_query=page.search_query or "",
        selected_policy_id=base_policy_id,
        selected_holder_name=(
            (page.selected_holder_name or "the named insured")
            if own_name
            else (selected_names[0] if selected_names else "")
        ),
        selected_holder_summary=_holder_address_summary(compose_view),
        selected_holder_names=selected_names,
        selected_holder_count=len(selected_names),
        max_bulk_holders=MAX_BULK_HOLDERS,
        holder_search_query=page.holder_search_query,
        holder_match_count=page.holder_match_count,
        holder_has_more=page.holder_has_more,
        holder_result_limit=page.holder_result_limit,
        holder_search_action="/coi/create/holder-search",
        policy=policy_view,
        holders=holders,
        search_results=tuple(search_results),
        search_total=(
            max(page.search_results.total_items, len(search_results))
            if page.search_results is not None
            else len(search_results)
        ),
        compose=compose_view,
        customer_choices=page.customer_choices,
        missing_policy=page.missing_policy,
        notice=notice or page.notice or "",
        page_note=("Generate a Certificate of Insurance using data from an existing policy."),
        search_action="/coi/create",
        select_policy_action="/coi/create/select-policy",
        select_holder_action="/coi/create/select-holder",
        generate_action="/coi/create/generate",
        can_generate=can_generate,
        generate_label=generate_label,
        generate_idempotency_key=str(uuid4()),
        validation_errors=page.validation_errors,
        validation_warnings=page.validation_warnings,
        mode_single_href="/coi/create?"
        + _page_query(
            policy_id=base_policy_id,
            holders=selected_names[:1],
            mode="single",
            query=page.search_query,
        ),
        mode_bulk_href="/coi/create?"
        + _page_query(
            policy_id=base_policy_id,
            holders=selected_names,
            mode="bulk",
            query=page.search_query,
        ),
        clear_policy_href="/coi/create?"
        + _page_query(
            policy_id=None,
            holders=selected_names,
            mode=mode,
            query="",
        ),
        clear_holders_href=create_coi_redirect_url(
            policy_id=base_policy_id,
            holders=(),
            mode=mode,
        ),
        add_holder_action="/coi/create/holders",
        compose_reactive_action="/coi/create/compose-defaults",
        coi_type=selected_coi_type,
        generated_job_uuid=generated_job_uuid,
        generation_success=generation_success,
        generation_error=generation_error,
        download_href=download_href,
        download_label=download_label,
        auto_download_href=auto_download_href,
        can_draft_email=can_draft_email,
        draft_email_action=draft_email_action,
        draft_email_label=draft_email_label,
        draft_email_disabled_reason=draft_email_disabled_reason,
        draft_recipient=draft_recipient,
        draft_status_message=draft_status_message,
        draft_provider_url=draft_provider_url,
        holder_source=holder_source,
        own_name_href=(
            create_coi_redirect_url(
                policy_id=base_policy_id,
                mode="single",
                holder_source=COI_HOLDER_SOURCE_INSURED,
            )
            if policy_view is not None and policy_view.eligible and mode == "single"
            else ""
        ),
        holder_edit=_present_holder_edit(
            page.selected_holder_record,
            policy_id=base_policy_id,
            values=holder_edit_values,
            errors=holder_edit_errors,
        ),
    )


def _present_holder_edit(
    record: CoiHolderRecord | None,
    *,
    policy_id: int | None,
    values: CoiHolderRecord | None,
    errors: tuple[str, ...],
) -> CoiHolderEditView | None:
    if record is None:
        return None
    return CoiHolderEditView(
        action="/coi/create/holders/edit",
        values=values or record,
        expected=record,
        cancel_href=create_coi_redirect_url(policy_id=policy_id, holders=(record.name,)),
        errors=errors,
    )


def present_create_coi_generation_result(
    detail: CoiCompositionJobRead | None,
    gmail_view: CoiJobGmailView | None,
    *,
    auto_download: bool = False,
) -> CreateCoiGenerationResultView:
    """Format download/draft notices for a succeeded Create COI job on the create page."""
    empty = CreateCoiGenerationResultView()
    if detail is None or detail.status != "succeeded" or not detail.artifact_ready:
        return empty

    is_bulk = detail.job_type == COI_GENERATE_BULK_ZIP_JOB_TYPE

    download_href = f"/coi/create/jobs/{detail.job_uuid}/artifact"
    download_label = "Download ZIP" if is_bulk else "Download PDF"
    success = "Certificate package generated." if is_bulk else "Certificate generated."

    can_draft = bool(
        not is_bulk
        and gmail_view is not None
        and gmail_view.connected
        and gmail_view.single
        and gmail_view.single.show_create_form
    )
    disabled_reason = ""
    if is_bulk:
        disabled_reason = "Bulk Gmail drafts are not available from this page yet."
    elif gmail_view is None or not gmail_view.connected:
        disabled_reason = "Connect Gmail above to draft an email."
    elif not (gmail_view.single and gmail_view.single.show_create_form):
        disabled_reason = "Generate a certificate first, then draft an email."

    draft_status = ""
    draft_url = ""
    if gmail_view and gmail_view.single and gmail_view.single.current:
        draft_status = gmail_view.single.current.status_label
        draft_url = gmail_view.single.current.provider_url

    return CreateCoiGenerationResultView(
        generated_job_uuid=detail.job_uuid,
        generation_success=success,
        download_href=download_href,
        download_label=download_label,
        auto_download_href=download_href if auto_download else "",
        can_draft_email=can_draft,
        draft_email_action=f"/coi/create/jobs/{detail.job_uuid}/gmail-draft",
        draft_email_label="Gmail Draft",
        draft_email_disabled_reason=disabled_reason,
        draft_recipient=(
            gmail_view.single.default_recipient if gmail_view and gmail_view.single else ""
        )
        or "",
        draft_status_message=draft_status,
        draft_provider_url=draft_url,
    )


def _present_vehicle_option(option: CoiVehicleOption) -> CoiVehicleOptionView:
    return CoiVehicleOptionView(
        id=int(option.id),
        label=option.label or f"Vehicle {option.id}",
        selected=bool(option.selected),
    )


def _present_compose(
    defaults: CoiComposeDefaults, *, coi_type: str = DEFAULT_WEB_COI_TYPE
) -> CoiComposeView:
    vehicles = tuple(_present_vehicle_option(item) for item in defaults.vehicles)
    gl_custom_fields = tuple(
        CoiGlCustomFieldView(name=item.name, label=item.label, value=item.value)
        for item in defaults.gl_custom_fields
    )
    font_size = defaults.desc_font_size if defaults.desc_font_size in COI_DESC_FONT_SIZES else 8
    cleaned_type = _normalize_coi_type(coi_type)
    return CoiComposeView(
        has_general_liability=defaults.has_general_liability,
        gl_limits_preset=defaults.gl_limits_preset,
        gl_preset_options=WEB_GL_LIMITS_OPTIONS,
        has_auto_liability=defaults.has_auto_liability,
        liability_limit=defaults.liability_limit,
        has_cargo=defaults.has_cargo,
        cargo_limit=defaults.cargo_limit,
        cargo_deductible=defaults.cargo_deductible,
        has_reefer=defaults.has_reefer,
        reefer_limit=defaults.reefer_limit,
        reefer_deductible=defaults.reefer_deductible,
        slots=defaults.slots,
        exclusions=defaults.exclusions,
        simple_auto=defaults.simple_auto,
        own_damage=defaults.own_damage,
        recorded_gl=defaults.recorded_gl,
        ntl_options=defaults.ntl_options,
        gl_options=defaults.gl_options,
        ntl_source=defaults.ntl_source,
        gl_source=defaults.gl_source,
        include_physical_damage=defaults.include_physical_damage,
        damage_issue=defaults.damage_issue,
        damage_scheduled=defaults.damage_scheduled,
        comp_deductible=defaults.comp_deductible,
        coll_deductible=defaults.coll_deductible,
        description=defaults.description,
        description_dirty=defaults.description_dirty,
        desc_font_size=font_size,
        desc_font_size_options=COI_DESC_FONT_SIZES,
        cargo_disabled=defaults.cargo_disabled,
        vehicles=vehicles,
        show_vehicles=cleaned_type == "Lienholder" or defaults.include_physical_damage,
        gl_custom_fields=gl_custom_fields,
        show_editor=True,
        warn_gl=defaults.has_general_liability and not defaults.extracted_has_general_liability,
        warn_auto=defaults.has_auto_liability and not defaults.extracted_has_auto_liability,
        warn_cargo=defaults.has_cargo and not defaults.extracted_has_cargo,
        warn_reefer=defaults.has_reefer and not defaults.extracted_has_reefer,
        hint_gl=not defaults.extracted_has_general_liability,
        hint_auto=not defaults.extracted_has_auto_liability,
        hint_cargo=not defaults.extracted_has_cargo and not defaults.cargo_disabled,
        hint_reefer=not defaults.extracted_has_reefer and not defaults.cargo_disabled,
        insured_name=defaults.insured_name,
        insured_address=defaults.insured_address,
        insured_city=defaults.insured_city,
        insured_state_code=defaults.insured_state_code,
        insured_zip=defaults.insured_zip,
        carrier_name=defaults.carrier_name,
        naic_number=defaults.naic_number,
        holder_name=defaults.holder_name,
        holder_address=defaults.holder_address,
        holder_city=defaults.holder_city,
        holder_state=defaults.holder_state,
        holder_zip=defaults.holder_zip,
        holder_email=defaults.holder_email,
    )


def present_create_coi_job(detail: CoiCompositionJobRead) -> CreateCoiJobView:
    is_bulk = detail.job_type == "coi.generate_bulk_zip" or (detail.content_type or "").startswith(
        "application/zip"
    )
    back_holders = detail.holder_names or (
        (detail.holder_name,) if detail.holder_name and " holders" not in detail.holder_name else ()
    )
    back_params = _page_query(
        policy_id=detail.policy_id,
        holders=back_holders,
        mode="bulk" if is_bulk else "single",
    )
    return CreateCoiJobView(
        job_uuid=detail.job_uuid,
        status=detail.status,
        policy_id=detail.policy_id,
        policy_number=_fmt_optional(detail.policy_number),
        insured_name=_fmt_optional(detail.insured_name),
        holder_name=_fmt_optional(detail.holder_name),
        holder_names=detail.holder_names,
        coi_type=_fmt_optional(detail.coi_type),
        filename=_fmt_optional(detail.filename),
        warnings=detail.warnings,
        byte_count=str(detail.byte_count) if detail.byte_count is not None else "—",
        expires_at=_fmt_date(business_time.eastern_date(detail.expires_at))
        if detail.expires_at
        else "—",
        artifact_ready=detail.artifact_ready,
        previewable=bool(detail.previewable),
        is_bulk=is_bulk,
        generated_count=(
            str(detail.generated_count) if detail.generated_count is not None else "—"
        ),
        failed_count=str(detail.failed_count) if detail.failed_count is not None else "—",
        download_label="Download ZIP" if is_bulk else "Download PDF",
        download_href=f"/coi/create/jobs/{detail.job_uuid}/artifact",
        preview_href=f"/coi/create/jobs/{detail.job_uuid}/preview",
        back_href=f"/coi/create?{back_params}" if back_params else "/coi/create",
        page_note=(
            "This certificate package is a short-lived private artifact."
            if is_bulk
            else "This certificate PDF is a short-lived private artifact."
        ),
        heading="Generated certificate package" if is_bulk else "Certificate PDF",
    )


def present_coi_preview(
    preview: CoiPreviewRead | None,
    *,
    errors: tuple[str, ...] = (),
    warnings: tuple[str, ...] = (),
) -> CoiPreviewPanelView:
    if preview is None:
        return CoiPreviewPanelView(
            ok=not errors,
            errors=errors,
            warnings=warnings,
            has_last_good=False,
        )
    return CoiPreviewPanelView(
        ok=not errors,
        preview_href=f"/coi/create/preview/{preview.job_uuid}/artifact?v={preview.artifact_uuid}",
        download_href=f"/coi/create/preview/{preview.job_uuid}/artifact/download",
        filename=preview.filename,
        errors=errors,
        warnings=warnings,
        has_last_good=True,
    )


def create_coi_redirect_url(
    *,
    policy_id: int | None = None,
    holder: str | None = None,
    holders: tuple[str, ...] | list[str] | None = None,
    mode: str = "single",
    job_uuid: str = "",
    download: bool = False,
    holder_source: str = "",
) -> str:
    names = list(holders or ())
    if holder:
        names.append(holder)
    query = _page_query(
        policy_id=policy_id,
        holders=names,
        mode=mode,
        job_uuid=job_uuid,
        download=download,
        holder_source=holder_source,
    )
    return f"/coi/create?{query}" if query else "/coi/create"
