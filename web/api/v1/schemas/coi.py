"""Typed Create COI compose and delivery contracts for React clients."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class CoiOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str
    label: str


class CoiPolicySearchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    policy_number: str
    insured_name: str
    carrier_name: str | None = None
    status: str
    expiration_date: date | None = None


class CoiDriverItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str
    is_excluded: bool = False
    license_number: str | None = None


class CoiPolicyContextData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: int
    policy_number: str
    insured_name: str
    business_name: str | None = None
    carrier_name: str | None = None
    underwriter_name: str | None = None
    naic_number: str | None = None
    policy_type: str | None = None
    status: str
    effective_date: date | None = None
    expiration_date: date | None = None
    insured_address: str | None = None
    insured_city: str | None = None
    insured_state_code: str | None = None
    insured_zip: str | None = None
    vehicle_count: int
    driver_count: int
    eligible: bool
    drivers: list[CoiDriverItem] = Field(default_factory=list)
    ineligible_reason: str | None = None


class CoiHolderOptionData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    address_summary: str
    email: str = ""
    selected: bool = False


class CoiVehicleOptionData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    label: str
    selected: bool = False


class CoiGlCustomFieldData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    value: str


class CoiComposeData(BaseModel):
    model_config = ConfigDict(extra="forbid")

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
    comp_deductible: str = ""
    coll_deductible: str = ""
    description: str = ""
    description_dirty: bool = False
    desc_font_size: int = 8
    cargo_disabled: bool = False
    vehicles: list[CoiVehicleOptionData] = Field(default_factory=list)
    gl_custom_fields: list[CoiGlCustomFieldData] = Field(default_factory=list)
    extracted_has_general_liability: bool = False
    extracted_has_auto_liability: bool = False
    extracted_has_cargo: bool = False
    extracted_has_reefer: bool = False
    insured_name: str = ""
    insured_address: str = ""
    insured_city: str = ""
    insured_state_code: str = ""
    insured_zip: str = ""
    carrier_name: str = ""
    naic_number: str = ""
    holder_name: str = ""
    holder_address: str = ""
    holder_city: str = ""
    holder_state: str = ""
    holder_zip: str = ""
    holder_email: str = ""


class CoiWorkspaceData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str
    search_query: str
    selected_policy_id: int | None
    selected_holder_name: str | None
    selected_holder_names: list[str] = Field(default_factory=list)
    policy: CoiPolicyContextData | None = None
    holders: list[CoiHolderOptionData] = Field(default_factory=list)
    holder_search_query: str = ""
    holder_match_count: int = 0
    holder_has_more: bool = False
    holder_result_limit: int = 10
    search_results: list[CoiPolicySearchItem] = Field(default_factory=list)
    compose: CoiComposeData | None = None
    missing_policy: bool = False
    notice: str = ""
    coi_type: str = "Additional Insured"
    mode_options: list[CoiOption] = Field(default_factory=list)
    coi_type_options: list[CoiOption] = Field(default_factory=list)
    gl_limits_options: list[str] = Field(default_factory=list)
    desc_font_sizes: list[int] = Field(default_factory=list)
    max_bulk_holders: int = 25


class CoiWorkspaceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiWorkspaceData


class CoiHolderSearchData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    options: list[CoiHolderOptionData]
    selected_names: list[str]
    match_count: int
    has_more: bool
    result_limit: int


class CoiHolderSearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiHolderSearchData


class CoiComposeCoverageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    has_general_liability: bool = False
    gl_limits_preset: str = "$2,000,000"
    gl_occurrence_limit: str = ""
    gl_fire_damage_limit: str = ""
    gl_med_exp_limit: str = ""
    gl_personal_adv_limit: str = ""
    gl_general_aggregate: str = ""
    gl_products_aggregate: str = ""
    has_auto_liability: bool = False
    liability_limit: str = ""
    has_cargo: bool = False
    cargo_limit: str = ""
    cargo_deductible: str = ""
    has_reefer: bool = False
    reefer_limit: str = ""
    reefer_deductible: str = ""
    comp_deductible: str = ""
    coll_deductible: str = ""


class CoiComposeRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: int
    mode: str = "single"
    coi_type: str = "Additional Insured"
    holders: list[str] = Field(default_factory=list)
    vehicle_ids: list[int] = Field(default_factory=list)
    coverage: CoiComposeCoverageInput = Field(default_factory=CoiComposeCoverageInput)
    description: str = ""
    description_dirty: bool = False
    reset_description: bool = False
    desc_font_size: int = 8
    insured_name: str = ""
    insured_address: str = ""
    insured_city: str = ""
    insured_state_code: str = ""
    insured_zip: str = ""
    carrier_name: str = ""
    naic_number: str = ""
    holder_name: str = ""
    holder_address: str = ""
    holder_city: str = ""
    holder_state: str = ""
    holder_zip: str = ""
    holder_email: str = ""


class CoiComposeRefreshData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    compose: CoiComposeData
    coi_type: str


class CoiComposeRefreshResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiComposeRefreshData


class CoiValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: int
    coi_type: str = "Additional Insured"
    holders: list[str] = Field(default_factory=list)
    vehicle_ids: list[int] = Field(default_factory=list)
    coverage: CoiComposeCoverageInput = Field(default_factory=CoiComposeCoverageInput)
    description: str = ""
    insured_name: str = ""
    insured_address: str = ""
    insured_city: str = ""
    insured_state_code: str = ""
    insured_zip: str = ""
    carrier_name: str = ""
    naic_number: str = ""
    holder_name: str = ""
    holder_address: str = ""
    holder_city: str = ""
    holder_state: str = ""
    holder_zip: str = ""
    holder_email: str = ""


class CoiValidationData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CoiValidationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiValidationData


class CoiAddHolderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    email: str = ""


class CoiAddHolderResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiHolderOptionData


class CoiDeliveryRequest(BaseModel):
    """Shared body for preview and generate; mirrors compose validate/refresh fields."""

    model_config = ConfigDict(extra="forbid")

    policy_id: int
    mode: str = "single"
    coi_type: str = "Additional Insured"
    holders: list[str] = Field(default_factory=list)
    vehicle_ids: list[int] = Field(default_factory=list)
    coverage: CoiComposeCoverageInput = Field(default_factory=CoiComposeCoverageInput)
    description: str = ""
    desc_font_size: int = 8
    insured_name: str = ""
    insured_address: str = ""
    insured_city: str = ""
    insured_state_code: str = ""
    insured_zip: str = ""
    carrier_name: str = ""
    naic_number: str = ""
    holder_name: str = ""
    holder_address: str = ""
    holder_city: str = ""
    holder_state: str = ""
    holder_zip: str = ""
    holder_email: str = ""


class CoiPreviewArtifactData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    artifact_uuid: str
    filename: str
    byte_count: int
    content_type: str = "application/pdf"
    expires_at: datetime | None = None
    artifact_href: str


class CoiPreviewData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    validation: CoiValidationData
    preview: CoiPreviewArtifactData | None = None


class CoiPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiPreviewData


class CoiGmailDraftRowData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_uuid: str
    holder_name: str
    recipient_display: str
    status: str
    status_label: str
    error_message: str = ""
    provider_url: str = ""
    can_retry: bool = False
    can_reconcile: bool = False


class CoiSingleGmailData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    holder_name: str
    default_recipient: str = ""
    default_subject: str = ""
    default_body: str = ""
    current: CoiGmailDraftRowData | None = None
    history: list[CoiGmailDraftRowData] = Field(default_factory=list)
    show_create_form: bool = True
    show_recipient_field: bool = True
    create_button_label: str = "Create Gmail draft"
    show_reconcile_form: bool = False
    show_create_another_form: bool = False


class CoiBulkGmailData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    holder_names: list[str] = Field(default_factory=list)
    batch_uuid: str = ""
    prepared: bool = False
    rows: list[CoiGmailDraftRowData] = Field(default_factory=list)
    skipped_holders: list[str] = Field(default_factory=list)
    succeeded_count: int = 0
    failed_count: int = 0
    ambiguous_count: int = 0
    outstanding_count: int = 0
    all_done: bool = False


class CoiJobGmailData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    is_bulk: bool = False
    connected: bool = False
    status_label: str = ""
    error: str = ""
    single: CoiSingleGmailData | None = None
    bulk: CoiBulkGmailData | None = None
    show_panel: bool = False
    disabled_reason: str = ""


class CoiJobData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    status: str
    policy_id: int | None = None
    policy_number: str = ""
    insured_name: str = ""
    holder_name: str = ""
    holder_names: list[str] = Field(default_factory=list)
    coi_type: str = ""
    filename: str = ""
    warnings: list[str] = Field(default_factory=list)
    byte_count: int | None = None
    expires_at: datetime | None = None
    correlation_id: str | None = None
    artifact_ready: bool = False
    job_type: str = "coi.generate_pdf"
    content_type: str = "application/pdf"
    generated_count: int | None = None
    failed_count: int | None = None
    previewable: bool = False
    created_at: datetime | None = None
    is_bulk: bool = False
    download_href: str | None = None
    preview_href: str | None = None
    gmail: CoiJobGmailData | None = None


class CoiGenerateData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    validation: CoiValidationData
    job: CoiJobData | None = None


class CoiGenerateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiGenerateData


class CoiJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiJobData


class CoiGmailDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recipient: str = ""
    allow_blank_recipient: bool = False
    ignored_uuid: str = ""


class CoiGmailReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_uuid: str


class CoiGmailBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_uuid: str


class CoiGmailPrepareData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_uuid: str
    prepared_count: int
    skipped: list[str] = Field(default_factory=list)
    gmail: CoiJobGmailData


class CoiGmailPrepareResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiGmailPrepareData


class CoiGmailActionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: CoiJobGmailData
