"""Typed Process Policies contracts for React clients."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ProcessPoliciesPolicyTypeOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str
    label: str
    selected: bool = False


class ProcessPoliciesOptionsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extraction_enabled: bool
    max_files: int
    max_bytes: int
    max_bytes_label: str
    note: str
    policy_type_options: list[ProcessPoliciesPolicyTypeOption]
    gemini_state: str
    gemini_label: str
    manual_entry_href: str = "/app/policies/process/manual"


class ProcessPoliciesOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesOptionsData


class ProcessPoliciesDiffRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    label: str
    database_value: str
    extracted_value: str
    change_kind: str


class ProcessPoliciesDecisionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_available: bool = False
    can_save_extracted: bool = False
    save_idempotency_key: str = ""
    has_existing_policy: bool = False
    requires_update_confirmation: bool = False
    is_noop_match: bool = False
    completion_message: str = ""
    completion_warning: str = ""
    unavailable_reason: str = ""
    review_href: str | None = None
    diff_rows: list[ProcessPoliciesDiffRow] = Field(default_factory=list)


class ProcessPoliciesQueueRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    filename: str
    status: str
    status_label: str
    attempt_count: int
    created_at: str
    error_message: str
    error_code: str | None = None
    review_href: str | None
    job_href: str
    can_cancel: bool
    can_retry: bool
    retry_unavailable_reason: str = ""
    decision: ProcessPoliciesDecisionSummary | None = None


class ProcessPoliciesQueueData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    empty: bool
    poll: bool
    inflight: list[ProcessPoliciesQueueRow]
    decisions: list[ProcessPoliciesQueueRow]
    recent: list[ProcessPoliciesQueueRow]


class ProcessPoliciesQueueResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesQueueData


class ProcessPoliciesUploadError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str
    message: str


class ProcessPoliciesUploadData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuids: list[str]
    errors: list[ProcessPoliciesUploadError]
    uploaded_count: int
    error_count: int


class ProcessPoliciesUploadResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesUploadData


class ProcessPoliciesJobData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    status: str
    status_label: str
    attempt_count: int
    finished_at: str
    filename: str
    error_message: str
    error_code: str | None = None
    action_error: str = ""
    run_href: str | None
    review_href: str | None
    back_href: str = "/app/policies/process"
    poll: bool
    note: str
    can_retry: bool
    retry_unavailable_reason: str = ""
    decision: ProcessPoliciesDecisionSummary | None = None


class ProcessPoliciesJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesJobData


class ProcessPoliciesRetryData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    created: bool


class ProcessPoliciesRetryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesRetryData


class ProcessPoliciesSaveExtractedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duplicate_action: str | None = None
    confirm_existing_update: bool = False


class ProcessPoliciesSaveExtractedData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disposition: str
    job_uuid: str
    next_job_uuid: str | None = None
    policy_id: int | None = None


class ProcessPoliciesSaveExtractedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesSaveExtractedData


class ProcessPoliciesManualField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    input_type: str
    value: str = ""
    error: str = ""


class ProcessPoliciesManualOptionsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[ProcessPoliciesManualField]
    policy_type: str
    policy_type_options: list[str]
    classification_confidence: str
    confidence_options: list[str]
    error: str = ""
    back_href: str = "/app/policies/process"


class ProcessPoliciesManualOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesManualOptionsData


class ProcessPoliciesManualSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, str]


class ProcessPoliciesManualSubmitData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    saved: bool
    message: str = ""
    form: ProcessPoliciesManualOptionsData | None = None


class ProcessPoliciesManualSubmitResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesManualSubmitData


class ProcessPoliciesRunRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    status: str
    correlation_id: str
    document_sha256_short: str
    started_at: str
    completed_at: str
    duration_label: str
    document_type: str
    policy_type: str
    model: str
    policy_id_label: str
    detail_href: str


class ProcessPoliciesRunsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: int
    page_size: int
    total_items: int
    total_pages: int
    has_previous: bool
    has_next: bool
    empty: bool
    items: list[ProcessPoliciesRunRow]
    migration_note: str


class ProcessPoliciesRunsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesRunsData


class ProcessPoliciesRunDetailData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    status: str
    correlation_id: str
    document_sha256: str
    document_sha256_short: str
    started_at: str
    completed_at: str
    duration_label: str
    requested_policy_type: str
    resolved_policy_type: str
    document_type: str
    extraction_goal: str
    routing_source: str
    source: str
    contract_version: str
    routing_model: str
    extraction_model: str
    config_fingerprint: str
    input_tokens: str
    cached_input_tokens: str
    output_tokens: str
    total_tokens: str
    cost_label: str
    retry_count: str
    error_class: str
    policy_id_label: str
    document_id_label: str
    step_count: str
    quality_flag_count: str
    back_href: str
    policy_href: str | None


class ProcessPoliciesRunDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesRunDetailData


class ProcessPoliciesReviewField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    value: str
    confidence: str | None = None


class ProcessPoliciesReviewEditableField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    input_type: str
    value: str
    error: str = ""
    confidence: str | None = None
    evidence_page: int | None = None
    evidence_snippet: str = ""
    edited: bool = False
    extracted_value: str = ""


class ProcessPoliciesReviewTableRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cells: dict[str, str] = Field(default_factory=dict)


class ProcessPoliciesReviewDuplicate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    action: str
    existing_policy_id: int | None
    message: str
    change_count: int | None = None
    has_existing_policy: bool = False
    outcome_label: str = ""
    create_new_allowed: bool = True
    is_noop: bool = False
    existing_policy_number: str = ""


class ProcessPoliciesReviewDiffRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    label: str
    database_value: str
    extracted_value: str
    edited_value: str
    change_kind: str


class ProcessPoliciesReviewCustomerMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidence: str
    customer_id: int | None
    customer_name: str
    reason: str
    needs_confirm: bool = False
    confirmed_customer_id: int | None = None
    denied: bool = False
    commercial_owner_name: str = ""


class ProcessPoliciesReviewRelatedPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_id: int
    policy_number: str
    insured_name: str
    carrier_name: str
    relationship_type: str
    relationship_label: str
    score_percent: str


class ProcessPoliciesReviewEditableRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int
    values: dict[str, str] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)


class ProcessPoliciesReviewCollectionEditor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    rows: list[ProcessPoliciesReviewEditableRow] = Field(default_factory=list)
    collection_error: str = ""
    blocked_reason: str = ""
    enabled: bool = True


class ProcessPoliciesReviewData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_uuid: str
    available: bool
    unavailable_reason: str | None
    display_filename: str
    extraction_run_id: int | None
    document_type: str
    policy_type: str
    extractable: bool | None
    classification_summary: str
    policy_fields: list[ProcessPoliciesReviewField] = Field(default_factory=list)
    editable_policy_fields: list[ProcessPoliciesReviewEditableField] = Field(
        default_factory=list
    )
    coverages: list[ProcessPoliciesReviewTableRow] = Field(default_factory=list)
    vehicles: list[ProcessPoliciesReviewTableRow] = Field(default_factory=list)
    drivers: list[ProcessPoliciesReviewTableRow] = Field(default_factory=list)
    interests: list[ProcessPoliciesReviewTableRow] = Field(default_factory=list)
    evidence_fields: list[ProcessPoliciesReviewField] = Field(default_factory=list)
    repair_notes: list[str] = Field(default_factory=list)
    duplicate: ProcessPoliciesReviewDuplicate | None = None
    coverage_truncated: bool = False
    vehicle_truncated: bool = False
    driver_truncated: bool = False
    interest_truncated: bool = False
    review_disposition: str | None = None
    review_policy_id: int | None = None
    can_save: bool = False
    can_skip: bool = False
    save_idempotency_key: str = ""
    skip_idempotency_key: str = ""
    vehicle_editor: ProcessPoliciesReviewCollectionEditor | None = None
    driver_editor: ProcessPoliciesReviewCollectionEditor | None = None
    coverage_editor: ProcessPoliciesReviewCollectionEditor | None = None
    interest_editor: ProcessPoliciesReviewCollectionEditor | None = None
    draft_version: int = 0
    has_draft: bool = False
    has_source_document: bool = False
    document_href: str | None = None
    is_endorsement: bool = False
    endorsement_fields: list[ProcessPoliciesReviewField] = Field(default_factory=list)
    unknown_fields: list[ProcessPoliciesReviewField] = Field(default_factory=list)
    low_confidence_count: int = 0
    medium_confidence_count: int = 0
    confidence_filter: str = ""
    customer_match: ProcessPoliciesReviewCustomerMatch | None = None
    diff_rows: list[ProcessPoliciesReviewDiffRow] = Field(default_factory=list)
    related_policies: list[ProcessPoliciesReviewRelatedPolicy] = Field(default_factory=list)
    selected_duplicate_action: str = ""
    queue_href: str = "/app/policies/process"
    job_href: str = ""
    draft_notice: str = ""
    draft_notice_tone: str = ""


class ProcessPoliciesReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesReviewData


class ProcessPoliciesReviewCollectionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicles: list[dict[str, str]] | None = None
    drivers: list[dict[str, str]] | None = None
    coverages: list[dict[str, str]] | None = None
    interests: list[dict[str, str]] | None = None


class ProcessPoliciesReviewDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_version: int = 0
    policy_overrides: dict[str, str] = Field(default_factory=dict)
    collections: ProcessPoliciesReviewCollectionsRequest | None = None
    duplicate_action: str | None = None
    confirm_customer_id: int | None = None
    customer_match_action: str | None = None
    deny_customer_match: bool = False
    commercial_owner_name: str = ""


class ProcessPoliciesReviewSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_overrides: dict[str, str] = Field(default_factory=dict)
    collections: ProcessPoliciesReviewCollectionsRequest | None = None
    duplicate_action: str | None = None
    confirm_existing_update: bool = False
    confirm_customer_id: int | None = None
    customer_match_action: str | None = None
    deny_customer_match: bool = False
    commercial_owner_name: str = ""
    related_policy_id: int | None = None
    relationship_type: str | None = None


class ProcessPoliciesReviewDispositionData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disposition: str
    job_uuid: str
    next_job_uuid: str | None = None
    policy_id: int | None = None
    message: str = ""


class ProcessPoliciesReviewDispositionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ProcessPoliciesReviewDispositionData
