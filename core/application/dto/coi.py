"""Detached read models for the Create COI web shell (Wave 4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from core.application.dto.common import PageResult
from core.application.dto.policies import DriverSummary, PolicySummary

COI_MODES = frozenset({"single", "bulk"})
COI_TYPES = frozenset({"Certificate Holder", "Additional Insured", "Lienholder"})
COI_DESC_FONT_SIZES = (6, 7, 8, 9, 10)
COI_DESC_FONT_DEFAULT = 8
# Holder source for a certificate issued in the named insured's own name.
COI_HOLDER_SOURCE_INSURED = "insured"
OWN_NAME_COI_TYPE = "Certificate Holder"


@dataclass(frozen=True)
class CoiHolderOption:
    name: str
    address_summary: str
    email: str = ""
    selected: bool = False


@dataclass(frozen=True)
class CoiHolderRecord:
    """A holder library entry as stored: the values the edit form starts from."""

    name: str
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    email: str = ""


@dataclass(frozen=True)
class CoiHolderSearchRead:
    query: str
    options: tuple[CoiHolderOption, ...]
    selected_names: tuple[str, ...]
    match_count: int
    has_more: bool
    result_limit: int


@dataclass(frozen=True)
class CoiPolicyContext:
    policy_id: int
    policy_number: str
    insured_name: str
    business_name: str | None
    carrier_name: str | None
    underwriter_name: str | None
    naic_number: str | None
    policy_type: str | None
    status: str
    effective_date: date | None
    expiration_date: date | None
    insured_address: str | None
    insured_city: str | None
    insured_state_code: str | None
    insured_zip: str | None
    vehicle_count: int
    driver_count: int
    eligible: bool
    drivers: tuple[DriverSummary, ...] = ()
    ineligible_reason: str | None = None
    warning: str = ""


@dataclass(frozen=True)
class CoiVehicleOption:
    """Policy-owned vehicle option for Lienholder Loss Payee selection."""

    id: int
    label: str
    selected: bool = False


@dataclass(frozen=True)
class CoiGlCustomField:
    """One Custom GL ACORD limit field for the Create COI editor."""

    name: str
    label: str
    value: str


@dataclass(frozen=True)
class CoiSlot:
    name: str
    label: str
    options: tuple[tuple[str, str], ...]
    source: str
    letter: str
    warning: str
    addl: str
    waiver: str
    addl_override: str
    waiver_override: str


@dataclass(frozen=True)
class CoiComposeDefaults:
    """Server-derived coverage/operations defaults for the Create COI editor."""

    has_general_liability: bool = False
    gl_limits_preset: str = "$2,000,000"
    has_auto_liability: bool = False
    liability_limit: str = ""
    has_cargo: bool = False
    cargo_limit: str = ""
    cargo_deductible: str = ""
    has_reefer: bool = False
    reefer_limit: str = ""
    reefer_deductible: str = ""
    slots: tuple[CoiSlot, ...] = ()
    exclusions: tuple[str, ...] = ()
    simple_auto: bool = False
    own_damage: bool = False
    recorded_gl: bool = False
    ntl_options: tuple[tuple[str, str], ...] = ()
    gl_options: tuple[tuple[str, str], ...] = ()
    ntl_source: str = ""
    gl_source: str = ""
    include_physical_damage: bool = False
    damage_issue: str = ""
    damage_scheduled: bool = False
    comp_deductible: str = ""
    coll_deductible: str = ""
    description: str = ""
    description_dirty: bool = False
    desc_font_size: int = COI_DESC_FONT_DEFAULT
    cargo_disabled: bool = False
    vehicles: tuple[CoiVehicleOption, ...] = ()
    gl_custom_fields: tuple[CoiGlCustomField, ...] = ()
    # Extraction-derived defaults, captured before any operator override, used to
    # render "not extracted for this policy" warnings when a toggle is manually on.
    extracted_has_general_liability: bool = False
    extracted_has_auto_liability: bool = False
    extracted_has_cargo: bool = False
    extracted_has_reefer: bool = False
    # Editable insured overlay (affects the generated PDF only, never the policy record).
    insured_name: str = ""
    insured_address: str = ""
    insured_city: str = ""
    insured_state_code: str = ""
    insured_zip: str = ""
    carrier_name: str = ""
    naic_number: str = ""
    # Editable ad-hoc holder fields (single mode only), prefilled from the selected
    # holder library record but overridable per-certificate without saving to the library.
    holder_name: str = ""
    holder_address: str = ""
    holder_city: str = ""
    holder_state: str = ""
    holder_zip: str = ""
    holder_email: str = ""


@dataclass(frozen=True)
class CoiPageRead:
    """Display-safe Create COI page snapshot; never includes PDF bytes or secrets."""

    mode: str
    search_query: str
    selected_policy_id: int | None
    selected_holder_name: str | None
    policy: CoiPolicyContext | None
    holders: tuple[CoiHolderOption, ...] = ()
    selected_holder_names: tuple[str, ...] = ()
    holder_search_query: str = ""
    holder_match_count: int = 0
    holder_has_more: bool = False
    holder_result_limit: int = 10
    search_results: PageResult[PolicySummary] | None = None
    compose: CoiComposeDefaults | None = None
    customer_choices: tuple[tuple[int, str], ...] = ()
    notice: str = ""
    missing_policy: bool = False
    validation_errors: tuple[str, ...] = ()
    validation_warnings: tuple[str, ...] = ()
    # The selected library holder's stored values (single mode), for the edit form.
    selected_holder_record: CoiHolderRecord | None = None
    # "insured" when the certificate holder is the policy's named insured (own name).
    holder_source: str = ""


@dataclass(frozen=True)
class CoiValidationResult:
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class CoiPreviewRead:
    """Metadata for a replaceable draft preview artifact; content lives behind a stream route."""

    job_uuid: str
    artifact_uuid: str
    filename: str
    byte_count: int
    fingerprint: str = ""
    content_type: str = "application/pdf"
    expires_at: datetime | None = None


@dataclass(frozen=True)
class CoiGmailRecipients:
    """Delivery defaults for a generated COI job: holder To addresses plus customer CC."""

    to_by_holder: dict[str, str]
    cc: str


@dataclass(frozen=True)
class CoiCompositionJobRead:
    """Metadata for a generated COI PDF/ZIP job; never includes bytes or storage keys."""

    job_uuid: str
    status: str
    policy_id: int | None
    policy_number: str
    insured_name: str
    holder_name: str
    coi_type: str
    filename: str
    warnings: tuple[str, ...] = ()
    byte_count: int | None = None
    expires_at: datetime | None = None
    correlation_id: str | None = None
    created: bool = False
    artifact_ready: bool = False
    job_type: str = "coi.generate_pdf"
    content_type: str = "application/pdf"
    holder_names: tuple[str, ...] = ()
    generated_count: int | None = None
    failed_count: int | None = None
    previewable: bool = True
    created_at: datetime | None = None
