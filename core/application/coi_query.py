"""Read helpers for the Create COI web shell (policy context + holder library)."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.application.audit_telemetry_support import record_audit
from core.application.coi_coverage_overrides import (
    GL_LIMITS_DEFAULT,
    WEB_GL_LIMITS_OPTIONS,
    CoiCoverageFormInput,
    coverage_include_default,
    default_gl_custom_values,
    default_gl_limits_choice,
    has_meaningful_limit,
)
from core.application.coi_own_name import (
    COI_HOLDER_SOURCE_INSURED,
    OWN_NAME_COI_TYPE,
    insured_holder_record,
    is_own_name,
)
from core.application.coi_physical_damage import selected_physical_damage
from core.application.coi_sources import source_options
from core.application.coi_workflow import COIWorkflowService
from core.application.dto.coi import (
    COI_DESC_FONT_DEFAULT,
    COI_DESC_FONT_SIZES,
    COI_MODES,
    COI_TYPES,
    CoiComposeDefaults,
    CoiGlCustomField,
    CoiHolderOption,
    CoiHolderRecord,
    CoiHolderSearchRead,
    CoiPageRead,
    CoiPolicyContext,
    CoiVehicleOption,
)
from core.application.dto.policies import DriverSummary, PolicySearchQuery
from core.application.errors import ApplicationValidationError, ConflictError, FieldError
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.database import CoiHolder
from modules.coi.constants import GL_CUSTOM_FIELD_SPECS, REEFER_DED_DEFAULT, REEFER_LIMIT_DEFAULT
from modules.coi.holders import (
    DEFAULT_HOLDERS_PATH,
    build_full_address,
    holder_file_name_keys,
    load_coi_holders,
)
from policyextract._util.naic import resolve_naic_number
from policyextract.ontology.display import format_limit_for_pdf
from utils.vehicle_utils import get_vehicle_model_for_display

DEFAULT_COI_TYPE = "Additional Insured"
_HOLDER_ADDRESS_FIELDS = ("address", "city", "state", "zip")
_HOLDER_EDIT_FIELDS = ("name", *_HOLDER_ADDRESS_FIELDS, "email")
_PUNCTUATION = re.compile(r"[^\w\s]")
# Company-form words that do not tell two holders apart.
_COMPANY_FORMS = frozenset(
    {
        "co",
        "company",
        "corp",
        "corporation",
        "inc",
        "incorporated",
        "limited",
        "llc",
        "llp",
        "lp",
        "ltd",
        "pc",
        "pllc",
        "the",
    }
)


def holder_search_words(value: str | None) -> list[str]:
    """Lower-case words with punctuation removed: "H&H Express, Inc." -> hh, express, inc."""

    return _PUNCTUATION.sub("", (value or "").casefold()).split()


def holder_core_name(name: str | None) -> str:
    """A holder name without punctuation or company-form words."""

    words = holder_search_words(name)
    return " ".join([word for word in words if word not in _COMPANY_FORMS] or words)


def holder_names_similar(first: str | None, second: str | None) -> bool:
    """True when two names may be the same company (same core, or one inside the other)."""

    a, b = holder_core_name(first), holder_core_name(second)
    if not a or not b:
        return False
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    small, large = sorted((set(a.split()), set(b.split())), key=len)
    return small <= large


def normalize_holder_names(*raw_names: str | None) -> tuple[str, ...]:
    """Deduplicate holder names case-insensitively while preserving first-seen casing."""

    seen: set[str] = set()
    ordered: list[str] = []
    for raw in raw_names:
        name = (raw or "").strip()
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(name)
    return tuple(ordered)


def format_coi_vehicle_option_label(vehicle) -> str:
    """Lienholder multiselect label: 'Year Make Model - VIN'."""
    model = get_vehicle_model_for_display(vehicle)
    parts = [
        str(getattr(vehicle, "year", "") or "").strip(),
        str(getattr(vehicle, "make", "") or "").strip(),
        str(model or "").strip(),
    ]
    head = " ".join(p for p in parts if p) or "Vehicle"
    vin = str(getattr(vehicle, "vin", None) or "").strip() or "no VIN"
    return f"{head} - {vin}"


def list_coi_vehicle_options(
    policy,
    *,
    selected_ids: tuple[int, ...] | list[int] | None = None,
) -> tuple[CoiVehicleOption, ...]:
    selected = {int(v) for v in (selected_ids or ()) if v is not None}
    options: list[CoiVehicleOption] = []
    for vehicle in getattr(policy, "vehicles", None) or []:
        vehicle_id = getattr(vehicle, "id", None)
        if vehicle_id is None:
            continue
        vid = int(vehicle_id)
        options.append(
            CoiVehicleOption(
                id=vid,
                label=format_coi_vehicle_option_label(vehicle),
                selected=vid in selected,
            )
        )
    return tuple(options)


def _resolve_selected_vehicle_objs(policy, selected_ids) -> list:
    if not selected_ids:
        return []
    by_id = {
        int(v.id): v
        for v in (getattr(policy, "vehicles", None) or [])
        if getattr(v, "id", None) is not None
    }
    resolved: list = []
    for raw_id in selected_ids:
        vehicle = by_id.get(int(raw_id))
        if vehicle is not None:
            resolved.append(vehicle)
    return resolved


def _liability_defaults(policy, payload, *, scheduled: bool) -> tuple[bool, bool]:
    # Legacy policy flags default to true even on physical-damage-only policies.
    # When a schedule is present, require evidence for each liability line.
    if scheduled:
        return (
            bool(payload.get("has_general_liability") and payload.get("gl_occurrence_limit")),
            bool(payload.get("has_auto_liability") and payload.get("liability_limit")),
        )
    gl = coverage_include_default(
        getattr(policy, "has_general_liability", None), payload.get("general_liability_limit")
    )
    auto = coverage_include_default(
        getattr(policy, "has_auto_liability", None), payload.get("liability_limit")
    )
    if payload.get("has_non_trucking_liability") and not payload.get("has_auto_liability"):
        auto = False
    return gl, auto


def _money_display(value, default: str = "") -> str:
    formatted = format_limit_for_pdf(value) if value not in (None, "") else ""
    text = str(formatted or "").strip()
    return text if text else default


class CoiQueryService:
    """Build detached Create COI page reads; no PDF or Gmail side effects."""

    def __init__(
        self,
        session: Session,
        *,
        actor: AuditActor | None = None,
        holders_path: str | Path | None = None,
        tenant_id: int = 1,
    ) -> None:
        self.session = session
        self.actor = actor
        self.tenant_id = tenant_id
        self.portfolio = PortfolioService(session, actor=actor)
        self.holders_path = Path(holders_path) if holders_path is not None else DEFAULT_HOLDERS_PATH

    def build_page(
        self,
        *,
        policy_id: int | None = None,
        holder_name: str | None = None,
        holder_names: tuple[str, ...] | list[str] | None = None,
        mode: str = "single",
        search_query: str = "",
        search_page_size: int = 10,
        holder_query: str = "",
        holder_result_limit: int = 10,
        coi_type: str = DEFAULT_COI_TYPE,
        auto_select_recent: bool = True,
        holder_source: str = "",
    ) -> CoiPageRead:
        """``holder_source="insured"`` (single mode) makes the selected policy's named
        insured the certificate holder in place of a library holder."""

        cleaned_mode = (mode or "single").strip().lower()
        if cleaned_mode not in COI_MODES:
            cleaned_mode = "single"
        query = (search_query or "").strip()
        cleaned_type = (coi_type or DEFAULT_COI_TYPE).strip() or DEFAULT_COI_TYPE
        if cleaned_type not in COI_TYPES:
            cleaned_type = DEFAULT_COI_TYPE
        own_name_requested = cleaned_mode == "single" and is_own_name(holder_source)
        if own_name_requested:
            cleaned_type = OWN_NAME_COI_TYPE

        requested = list(holder_names or ())
        if holder_name:
            requested.append(holder_name)
        selected_names = normalize_holder_names(*requested)
        if cleaned_mode == "single":
            selected_names = selected_names[:1]
        cleaned_holder_query = (holder_query or "").strip()
        result_limit = max(1, min(int(holder_result_limit or 10), 25))

        resolved_policy_id = policy_id
        # Always populate results so the searchable dropdown can show recent
        # policies before the operator types anything.
        search_results = self.portfolio.list_policy_summaries(
            PolicySearchQuery(query=query, sort="relevance", page=1, page_size=search_page_size)
        )

        if auto_select_recent and resolved_policy_id is None and not query:
            recent = self.portfolio.search_policies(None, limit=1)
            if recent:
                resolved_policy_id = int(recent[0].id)

        policy_ctx = None
        missing_policy = False
        policy_orm = None
        if resolved_policy_id is not None:
            policy_orm = self.portfolio.get_policy_by_id(int(resolved_policy_id))
            if policy_orm is None:
                missing_policy = True
            else:
                policy_ctx = self._policy_context_from_orm(policy_orm)

        own_name = own_name_requested and policy_orm is not None
        if own_name:
            selected_names = ()
        companies = self._load_companies(policy_id=resolved_policy_id if policy_orm else None)
        resolved_names = self._resolve_holder_names(selected_names, companies)
        holder_search = self.search_holders(
            query=cleaned_holder_query,
            selected_names=resolved_names,
            limit=result_limit,
            companies=companies,
        )
        holders = holder_search.options
        resolved_names = holder_search.selected_names
        selected_holder = resolved_names[0] if resolved_names else None
        holder_record = (
            self._holder_record(selected_holder, companies=companies) if selected_holder else None
        )
        selected_holder_record = None
        if cleaned_mode == "single" and holder_record is not None:
            selected_holder_record = CoiHolderRecord(
                name=str(holder_record.get("name") or selected_holder or ""),
                **{
                    field: str(holder_record.get(field) or "")
                    for field in (*_HOLDER_ADDRESS_FIELDS, "email")
                },
            )

        if own_name:
            holder_record = insured_holder_record(policy_orm)
            selected_holder = holder_record["name"] or None

        compose = None
        if policy_orm is not None and policy_ctx is not None:
            compose = self.compose_defaults(
                policy_orm,
                coi_type=cleaned_type,
                holder_name=selected_holder or "",
                holder_record=holder_record,
            )

        return CoiPageRead(
            mode=cleaned_mode,
            search_query=query,
            selected_policy_id=policy_ctx.policy_id if policy_ctx is not None else None,
            selected_holder_name=selected_holder,
            selected_holder_names=resolved_names,
            policy=policy_ctx,
            holders=holders,
            holder_search_query=holder_search.query,
            holder_match_count=holder_search.match_count,
            holder_has_more=holder_search.has_more,
            holder_result_limit=holder_search.result_limit,
            search_results=search_results,
            compose=compose,
            missing_policy=missing_policy,
            selected_holder_record=selected_holder_record,
            holder_source=COI_HOLDER_SOURCE_INSURED if own_name else "",
        )

    def default_coverage_input(
        self,
        policy,
        *,
        coi_type: str = DEFAULT_COI_TYPE,
        selected_vehicle_ids: tuple[int, ...] | list[int] | None = None,
    ) -> CoiCoverageFormInput:
        """The coverage choices Create COI starts with, as generation input.

        Callers that generate without the form (the assistant) use this so
        their certificates carry the same policy-derived coverages.
        """

        defaults = self.compose_defaults(
            policy, coi_type=coi_type, selected_vehicle_ids=selected_vehicle_ids
        )
        return CoiCoverageFormInput(
            has_general_liability=defaults.has_general_liability,
            gl_limits_preset=defaults.gl_limits_preset,
            gl_custom_values={field.name: field.value for field in defaults.gl_custom_fields},
            has_auto_liability=defaults.has_auto_liability,
            liability_limit=defaults.liability_limit,
            has_cargo=defaults.has_cargo,
            cargo_limit=defaults.cargo_limit,
            cargo_deductible=defaults.cargo_deductible,
            has_reefer=defaults.has_reefer,
            reefer_limit=defaults.reefer_limit,
            reefer_deductible=defaults.reefer_deductible,
            comp_deductible=defaults.comp_deductible,
            coll_deductible=defaults.coll_deductible,
        )

    def compose_defaults(
        self,
        policy,
        *,
        coi_type: str = DEFAULT_COI_TYPE,
        holder_name: str = "",
        holder_record: dict | None = None,
        selected_vehicle_ids: tuple[int, ...] | list[int] | None = None,
    ) -> CoiComposeDefaults:
        workflow = COIWorkflowService(session=self.session, actor=self.actor)
        payload = workflow.build_generation_payload(policy)
        cleaned_type = (coi_type or DEFAULT_COI_TYPE).strip() or DEFAULT_COI_TYPE
        if cleaned_type not in COI_TYPES:
            cleaned_type = DEFAULT_COI_TYPE
        cargo_disabled = cleaned_type == "Lienholder"
        vehicles = list_coi_vehicle_options(policy, selected_ids=selected_vehicle_ids)
        selected_objs = _resolve_selected_vehicle_objs(policy, selected_vehicle_ids)
        damage = selected_physical_damage(policy, selected_objs)
        options = source_options(self.portfolio, policy)
        has_gl, has_auto = _liability_defaults(policy, payload, scheduled=damage.scheduled)
        extracted_has_cargo = has_meaningful_limit(payload.get("cargo_limit"))
        has_cargo = extracted_has_cargo and not cargo_disabled
        extracted_has_reefer = bool(
            payload.get("has_reefer") or has_meaningful_limit(payload.get("reefer_limit"))
        )
        has_reefer = extracted_has_reefer and has_cargo
        gl_preset = default_gl_limits_choice(policy)
        if gl_preset not in WEB_GL_LIMITS_OPTIONS:
            gl_preset = GL_LIMITS_DEFAULT
        custom_defaults = default_gl_custom_values(payload)
        gl_custom_fields = tuple(
            CoiGlCustomField(
                name=payload_key,
                label=label,
                value=custom_defaults.get(payload_key, fallback),
            )
            for _key, payload_key, label, fallback in GL_CUSTOM_FIELD_SPECS
        )
        description = ""
        if holder_name:
            description = workflow.default_description(
                policy,
                cleaned_type,
                selected_objs,
                holder_name,
            )
        cargo_ded = _money_display(payload.get("cargo_deductible"), default="1000")
        reefer_limit = (
            _money_display(payload.get("reefer_limit"))
            if has_meaningful_limit(payload.get("reefer_limit"))
            else REEFER_LIMIT_DEFAULT
        )
        reefer_ded = (
            _money_display(payload.get("reefer_deductible"), default="2500")
            if has_meaningful_limit(payload.get("reefer_deductible"))
            else REEFER_DED_DEFAULT
        )
        comp_ded = damage.comp if cargo_disabled else ""
        coll_ded = damage.coll if cargo_disabled else ""
        naic_number = (
            resolve_naic_number(
                explicit_naic=getattr(policy, "naic_number", None),
                carrier_name=getattr(policy, "carrier_name", None),
                underwriter_name=getattr(policy, "underwriter_name", None),
            )
            or ""
        )
        holder_record = holder_record or {}
        return CoiComposeDefaults(
            has_general_liability=has_gl,
            gl_limits_preset=gl_preset,
            has_auto_liability=has_auto,
            liability_limit=str(payload.get("liability_limit") or ""),
            has_cargo=has_cargo,
            cargo_limit=_money_display(payload.get("cargo_limit")),
            cargo_deductible=cargo_ded,
            has_reefer=has_reefer,
            reefer_limit=reefer_limit,
            reefer_deductible=reefer_ded,
            ntl_options=options.get("ntl", ()),
            gl_options=options.get("gl", ()),
            damage_issue=damage.issue if cargo_disabled else "",
            damage_scheduled=damage.scheduled,
            comp_deductible=comp_ded,
            coll_deductible=coll_ded,
            description=description,
            description_dirty=False,
            desc_font_size=COI_DESC_FONT_DEFAULT,
            cargo_disabled=cargo_disabled,
            vehicles=vehicles,
            gl_custom_fields=gl_custom_fields,
            extracted_has_general_liability=has_gl,
            extracted_has_auto_liability=has_auto,
            extracted_has_cargo=extracted_has_cargo,
            extracted_has_reefer=extracted_has_reefer,
            insured_name=str(payload.get("insured_name") or ""),
            insured_address=str(payload.get("insured_address") or ""),
            insured_city=str(payload.get("insured_city") or ""),
            insured_state_code=str(payload.get("insured_state_code") or ""),
            insured_zip=str(payload.get("insured_zip") or ""),
            carrier_name=str(payload.get("carrier_name") or ""),
            naic_number=naic_number,
            holder_name=str(holder_record.get("name") or holder_name or ""),
            holder_address=str(holder_record.get("address") or ""),
            holder_city=str(holder_record.get("city") or ""),
            holder_state=str(holder_record.get("state") or ""),
            holder_zip=str(holder_record.get("zip") or ""),
            holder_email=str(holder_record.get("email") or ""),
        )

    def build_reactive_compose(
        self,
        policy,
        *,
        coi_type: str,
        holder_name: str,
        selected_vehicle_ids: tuple[int, ...] | list[int] | None,
        coverage: CoiCoverageFormInput,
        description: str,
        description_dirty: bool,
        desc_font_size: int = COI_DESC_FONT_DEFAULT,
        reset_description: bool = False,
    ) -> CoiComposeDefaults:
        """Recompute the coverage/description panel in response to a coi_type or
        coverage-toggle change, preserving whatever the operator already typed."""

        workflow = COIWorkflowService(session=self.session, actor=self.actor)
        payload = workflow.build_generation_payload(policy)
        cleaned_type = (coi_type or DEFAULT_COI_TYPE).strip() or DEFAULT_COI_TYPE
        if cleaned_type not in COI_TYPES:
            cleaned_type = DEFAULT_COI_TYPE
        cargo_disabled = cleaned_type == "Lienholder"
        vehicles = list_coi_vehicle_options(policy, selected_ids=selected_vehicle_ids)
        selected_objs = _resolve_selected_vehicle_objs(policy, selected_vehicle_ids)
        damage = selected_physical_damage(policy, selected_objs)
        options = source_options(self.portfolio, policy)

        include_damage = cleaned_type != "Lienholder" and coverage.include_physical_damage
        cargo_disabled = cargo_disabled or include_damage
        cargo_enabled = bool(coverage.has_cargo) and not cargo_disabled
        reefer_enabled = bool(coverage.has_reefer) and cargo_enabled

        extracted_has_gl, extracted_has_auto = _liability_defaults(
            policy, payload, scheduled=damage.scheduled
        )
        extracted_has_cargo = has_meaningful_limit(payload.get("cargo_limit"))
        extracted_has_reefer = bool(
            payload.get("has_reefer") or has_meaningful_limit(payload.get("reefer_limit"))
        )

        custom_values = coverage.gl_custom_values or {}
        gl_custom_fields = tuple(
            CoiGlCustomField(
                name=payload_key,
                label=label,
                value=custom_values.get(payload_key) or fallback,
            )
            for _key, payload_key, label, fallback in GL_CUSTOM_FIELD_SPECS
        )

        font_size = (
            desc_font_size if desc_font_size in COI_DESC_FONT_SIZES else COI_DESC_FONT_DEFAULT
        )
        typed = (coverage.comp_deductible, coverage.coll_deductible)
        if reset_description or not description_dirty:
            desc = (
                workflow.default_description(
                    policy, cleaned_type, selected_objs, holder_name, typed
                )
                if holder_name
                else ""
            )
            dirty_out = False
        else:
            desc = description
            if holder_name and (cargo_disabled or coverage.ntl_source):
                desc = workflow.refresh_vehicle_description(
                    desc, policy, cleaned_type, selected_objs, holder_name, typed
                )
            dirty_out = True

        return CoiComposeDefaults(
            ntl_source=coverage.ntl_source,
            gl_source=coverage.gl_source,
            include_physical_damage=include_damage,
            has_general_liability=bool(coverage.has_general_liability),
            gl_limits_preset=(coverage.gl_limits_preset or GL_LIMITS_DEFAULT),
            has_auto_liability=bool(coverage.has_auto_liability),
            liability_limit=coverage.liability_limit,
            has_cargo=cargo_enabled,
            cargo_limit=coverage.cargo_limit,
            cargo_deductible=coverage.cargo_deductible,
            has_reefer=reefer_enabled,
            reefer_limit=coverage.reefer_limit,
            reefer_deductible=coverage.reefer_deductible,
            ntl_options=options.get("ntl", ()),
            gl_options=options.get("gl", ()),
            damage_issue=damage.issue if cargo_disabled else "",
            damage_scheduled=damage.scheduled,
            comp_deductible=damage.comp
            if damage and damage.scheduled
            else coverage.comp_deductible,
            coll_deductible=damage.coll
            if damage and damage.scheduled
            else coverage.coll_deductible,
            description=desc,
            description_dirty=dirty_out,
            desc_font_size=font_size,
            cargo_disabled=cargo_disabled,
            vehicles=vehicles,
            gl_custom_fields=gl_custom_fields,
            extracted_has_general_liability=extracted_has_gl,
            extracted_has_auto_liability=extracted_has_auto,
            extracted_has_cargo=extracted_has_cargo,
            extracted_has_reefer=extracted_has_reefer,
        )

    def policy_context(self, policy_id: int) -> CoiPolicyContext | None:
        policy = self.portfolio.get_policy_by_id(int(policy_id))
        if policy is None:
            return None
        return self._policy_context_from_orm(policy)

    def _policy_context_from_orm(self, policy) -> CoiPolicyContext:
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
            drivers=tuple(
                DriverSummary(
                    full_name=str(driver.full_name or "Unnamed driver"),
                    is_excluded=bool(driver.is_excluded),
                    license_number=(str(driver.license_number) if driver.license_number else None),
                )
                for driver in (getattr(policy, "drivers", None) or [])
            ),
            ineligible_reason=ineligible_reason,
        )

    def search_holders(
        self,
        *,
        query: str = "",
        selected_names: tuple[str, ...] | list[str] | None = None,
        limit: int = 10,
        companies: dict[str, dict[str, str]] | None = None,
        policy_id: int | None = None,
        match_email: bool = True,
    ) -> CoiHolderSearchRead:
        records = companies if companies is not None else self._load_companies(policy_id=policy_id)
        selected = self._resolve_holder_names(
            normalize_holder_names(*(selected_names or ())),
            records,
        )
        cleaned_query = (query or "").strip()
        result_limit = max(1, min(int(limit or 10), 25))
        options, match_count = self.list_holders(
            query=cleaned_query,
            selected_names=selected,
            limit=result_limit,
            companies=records,
            match_email=match_email,
        )
        return CoiHolderSearchRead(
            query=cleaned_query,
            options=options,
            selected_names=selected,
            match_count=match_count,
            has_more=match_count > len(options),
            result_limit=result_limit,
        )

    def list_holders(
        self,
        *,
        query: str = "",
        selected_name: str | None = None,
        selected_names: tuple[str, ...] | list[str] | None = None,
        limit: int = 10,
        companies: dict[str, dict[str, str]] | None = None,
        match_email: bool = True,
    ) -> tuple[tuple[CoiHolderOption, ...], int]:
        """Holders where every query word appears in the name, street, city, state or
        ZIP (and email unless ``match_email`` is off), ignoring case and punctuation."""

        selected = normalize_holder_names(
            *(selected_names or ()),
            selected_name,
        )
        selected_keys = {name.casefold() for name in selected}
        records = companies if companies is not None else self._load_companies()
        words = holder_search_words(query)
        matches: list[tuple[str, dict[str, str]]] = []
        for name in sorted(records.keys(), key=lambda value: value.casefold()):
            record = records[name]
            fields = [name, *(record.get(field) for field in _HOLDER_ADDRESS_FIELDS)]
            if match_email:
                fields.append(record.get("email"))
            searchable = " ".join(holder_search_words(" ".join(str(v or "") for v in fields)))
            if words and not all(word in searchable for word in words):
                continue
            matches.append((name, record))

        options: list[CoiHolderOption] = []
        for name, record in matches[: max(1, int(limit or 10))]:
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
                    selected=name.casefold() in selected_keys,
                )
            )
        return tuple(options), len(matches)

    @staticmethod
    def _resolve_holder_names(
        selected_names: tuple[str, ...],
        companies: dict[str, dict[str, str]],
    ) -> tuple[str, ...]:
        canonical = {name.casefold(): name for name in companies}
        return tuple(
            canonical[name.casefold()] for name in selected_names if name.casefold() in canonical
        )

    def _load_companies(self, *, policy_id: int | None = None) -> dict[str, dict[str, str]]:
        tenant_id = (
            self.tenant_id
            if policy_id is None
            else self.portfolio.query.get_policy_tenant_id(policy_id)
        )
        return load_coi_holders(self.holders_path, session=self.session, tenant_id=tenant_id)

    def _holder_record(
        self,
        name: str | None,
        *,
        companies: dict[str, dict[str, str]] | None = None,
    ) -> dict | None:
        if not name:
            return None
        needle = name.casefold()
        records = companies if companies is not None else self._load_companies()
        for key, record in records.items():
            if key.casefold() == needle:
                return record
        return None

    def add_holder(
        self,
        *,
        name: str,
        address: str = "",
        city: str = "",
        state: str = "",
        zip_code: str = "",
        email: str = "",
        policy_id: int | None = None,
    ) -> CoiHolderOption:
        name = (name or "").strip()
        tenant_id = (
            self.tenant_id
            if policy_id is None
            else self.portfolio.query.get_policy_tenant_id(policy_id)
        )
        companies = load_coi_holders(self.holders_path, session=self.session, tenant_id=tenant_id)
        if not name or self._holder_record(name, companies=companies) is not None:
            raise ApplicationValidationError(
                "Holder name is required."
                if not name
                else "A holder with this name already exists.",
                field_errors=(FieldError("name", "Enter a unique holder name."),),
            )
        saved = {
            "name": name,
            "address": address.strip(),
            "city": city.strip(),
            "state": state.strip(),
            "zip": zip_code.strip(),
            "email": email.strip(),
        }
        try:
            with self.session.begin_nested():
                self.session.add(CoiHolder(tenant_id=tenant_id, name_key=name.casefold(), **saved))
                self.session.flush()
        except IntegrityError as exc:
            raise ApplicationValidationError(
                "A holder with this name already exists.",
                field_errors=(FieldError("name", "Enter a unique holder name."),),
            ) from exc
        record_audit(
            self.session,
            "coi.holder_added",
            category="coi",
            outcome="success",
            actor=self.actor,
            object_type="holder",
            object_id=saved["name"],
        )
        summary = build_full_address(
            saved.get("address", ""),
            saved.get("city", ""),
            saved.get("state", ""),
            saved.get("zip", ""),
        ).replace("\n", ", ")
        return CoiHolderOption(
            name=saved["name"],
            address_summary=summary or "No address on file",
            email=str(saved.get("email") or "").strip(),
            selected=True,
        )

    def update_holder(
        self,
        *,
        name: str,
        address: str,
        city: str,
        state: str,
        zip_code: str,
        expected: dict[str, str] | None = None,
        policy_id: int | None = None,
    ) -> CoiHolderOption:
        """Replace a library holder's street, city, state and ZIP; name and email stay.

        ``expected`` is the address the change was prepared against; a holder
        changed since is refused. A holder that exists only in the holders
        file gets a database row, which takes precedence over the file.
        """

        tenant_id = self._holder_tenant_id(policy_id)
        current, canonical = self._require_library_holder(name, tenant_id=tenant_id)
        self._refuse_changed_holder(current, expected, _HOLDER_ADDRESS_FIELDS)
        return self._save_holder(
            tenant_id=tenant_id,
            canonical=canonical,
            current=current,
            updated={
                "address": address.strip(),
                "city": city.strip(),
                "state": state.strip(),
                "zip": zip_code.strip(),
            },
        )

    def edit_holder(
        self,
        *,
        original_name: str,
        name: str,
        address: str,
        city: str,
        state: str,
        zip_code: str,
        email: str,
        expected: dict[str, str] | None = None,
        policy_id: int | None = None,
    ) -> CoiHolderOption:
        """Replace a library holder's name, street, city, state, ZIP and email.

        ``expected`` holds the values the edit form showed; a holder changed
        since is refused. A holder seeded from the legacy holders file can
        change its address and email but not its name: the file entry would
        come back under the old name beside the renamed one.

        Issued certificates keep their own snapshot of the holder (job request
        and document issuance rows), so an edit changes only future certificates.
        """

        tenant_id = self._holder_tenant_id(policy_id)
        current, canonical = self._require_library_holder(
            original_name, tenant_id=tenant_id, expected=expected
        )
        self._refuse_changed_holder(current, expected, _HOLDER_EDIT_FIELDS)
        new_name = (name or "").strip()
        if not new_name:
            raise ApplicationValidationError(
                "Holder name is required.",
                field_errors=(FieldError("name", "Enter the holder name."),),
            )
        if new_name.casefold() != canonical.casefold():
            companies = load_coi_holders(
                self.holders_path, session=self.session, tenant_id=tenant_id
            )
            if self._holder_record(new_name, companies=companies) is not None:
                raise ApplicationValidationError(
                    "A holder with this name already exists.",
                    field_errors=(FieldError("name", "Enter a unique holder name."),),
                )
            if canonical.casefold() in holder_file_name_keys(
                self.holders_path, tenant_id=tenant_id
            ):
                raise ApplicationValidationError(
                    "This holder comes from the holders file and cannot be renamed here. "
                    "You can still change its address and email, or add the new name as "
                    "a new holder.",
                    field_errors=(FieldError("name", "Keep the current name."),),
                )
        return self._save_holder(
            tenant_id=tenant_id,
            canonical=canonical,
            current=current,
            updated={
                "name": new_name,
                "address": address.strip(),
                "city": city.strip(),
                "state": state.strip(),
                "zip": zip_code.strip(),
                "email": email.strip(),
            },
        )

    def _holder_tenant_id(self, policy_id: int | None) -> int:
        if policy_id is None:
            return self.tenant_id
        return self.portfolio.query.get_policy_tenant_id(policy_id)

    def _require_library_holder(
        self,
        name: str,
        *,
        tenant_id: int,
        expected: dict[str, str] | None = None,
    ) -> tuple[dict, str]:
        companies = load_coi_holders(self.holders_path, session=self.session, tenant_id=tenant_id)
        current = self._holder_record(name, companies=companies)
        if current is None and expected is not None:
            # The form showed this holder, so it was renamed or removed since.
            raise ConflictError(
                "The holder was renamed or removed after this was prepared.",
                error_code="coi.holder_changed",
            )
        if current is None:
            raise ApplicationValidationError(
                "That holder is not in the library.",
                field_errors=(FieldError("name", "Choose a holder from the library."),),
            )
        return current, str(current.get("name") or name).strip()

    @staticmethod
    def _refuse_changed_holder(
        current: dict,
        expected: dict[str, str] | None,
        fields: tuple[str, ...],
    ) -> None:
        if expected is not None and any(
            str(current.get(field) or "") != str(expected.get(field) or "") for field in fields
        ):
            raise ConflictError(
                "The holder changed after this was prepared. Prepare it again.",
                error_code="coi.holder_changed",
            )

    def _save_holder(
        self,
        *,
        tenant_id: int,
        canonical: str,
        current: dict,
        updated: dict[str, str],
    ) -> CoiHolderOption:
        """Write ``updated`` onto the holder's database row and audit the changed fields.

        A holder that exists only in the holders file gets a row, which takes
        precedence over the file. An edit that changes nothing writes nothing.
        """

        changed = sorted(
            field for field, value in updated.items() if str(current.get(field) or "") != value
        )
        saved = {field: str(current.get(field) or "") for field in _HOLDER_EDIT_FIELDS}
        saved["name"] = canonical
        saved.update(updated)
        if changed:
            try:
                with self.session.begin_nested():
                    # Another editor may have committed since the form check.
                    # Refresh under a row lock before replacing the full record.
                    row = (
                        self.session.query(CoiHolder)
                        .filter_by(tenant_id=tenant_id, name_key=canonical.casefold())
                        .populate_existing()
                        .with_for_update()
                        .one_or_none()
                    )
                    if row is None:
                        # Only a file seed may create a row. Never resurrect a
                        # database holder that was just renamed or deleted.
                        seeds = load_coi_holders(self.holders_path, tenant_id=tenant_id)
                        latest = self._holder_record(canonical, companies=seeds)
                        if latest is None:
                            raise ConflictError(
                                "The holder was renamed or removed after this was prepared.",
                                error_code="coi.holder_changed",
                            )
                        row = CoiHolder(tenant_id=tenant_id)
                        self.session.add(row)
                    else:
                        latest = {
                            field: getattr(row, field).strip() for field in _HOLDER_EDIT_FIELDS
                        }
                    self._refuse_changed_holder(latest, current, _HOLDER_EDIT_FIELDS)
                    for field in _HOLDER_EDIT_FIELDS:
                        setattr(row, field, saved[field])
                    row.name_key = saved["name"].casefold()
                    self.session.flush()
            except IntegrityError as exc:
                raise ApplicationValidationError(
                    "A holder with this name already exists.",
                    field_errors=(FieldError("name", "Enter a unique holder name."),),
                ) from exc
            record_audit(
                self.session,
                "coi.holder_updated",
                category="coi",
                outcome="success",
                actor=self.actor,
                object_type="holder",
                object_id=saved["name"],
                metadata={"changed_fields": changed},
                commit=False,
            )
        summary = build_full_address(
            saved["address"], saved["city"], saved["state"], saved["zip"]
        ).replace("\n", ", ")
        return CoiHolderOption(
            name=saved["name"],
            address_summary=summary or "No address on file",
            email=saved["email"].strip(),
            selected=True,
        )
