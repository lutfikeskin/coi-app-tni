// This file is generated from frontend/openapi.json.
// Run `npm run api:generate` from frontend/; do not edit by hand.

export interface AuditEventDetailResponse {
  data: AuditEventItem;
}

export interface AuditEventItem {
  event_uuid: string;
  timestamp: string;
  actor_email: string | null;
  actor_role: string | null;
  action: string;
  category: string;
  outcome: string;
  correlation_id: string | null;
  object_type: string | null;
  object_id: string | null;
  object_url: string | null;
  metadata: string | null;
}

export interface AuditFilterOptionsData {
  actions: Array<string>;
  categories: Array<string>;
  outcomes: Array<string>;
  users: Array<string>;
  object_types: Array<string>;
  retention_days: number;
  can_export: boolean;
}

export interface AuditFilterOptionsResponse {
  data: AuditFilterOptionsData;
}

export interface AuditPageData {
  start_date: string | null;
  end_date: string | null;
  actor_email: string;
  action: string;
  category: string;
  outcome: string;
  object_type: string;
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  has_previous: boolean;
  has_next: boolean;
  items: Array<AuditEventItem>;
}

export interface AuditPageResponse {
  data: AuditPageData;
}

export interface Body_upload_process_policies_documents_api_v1_process_policies_uploads_post {
  file: Array<string>;
  requested_policy_type?: string;
  force_refresh?: string;
}

export interface CoiAddHolderRequest {
  name: string;
  address?: string;
  city?: string;
  state?: string;
  zip?: string;
  email?: string;
}

export interface CoiAddHolderResponse {
  data: CoiHolderOptionData;
}

export interface CoiBulkGmailData {
  job_uuid: string;
  holder_names?: Array<string>;
  batch_uuid?: string;
  prepared?: boolean;
  rows?: Array<CoiGmailDraftRowData>;
  skipped_holders?: Array<string>;
  succeeded_count?: number;
  failed_count?: number;
  ambiguous_count?: number;
  outstanding_count?: number;
  all_done?: boolean;
}

export interface CoiComposeCoverageInput {
  has_general_liability?: boolean;
  gl_limits_preset?: string;
  gl_occurrence_limit?: string;
  gl_fire_damage_limit?: string;
  gl_med_exp_limit?: string;
  gl_personal_adv_limit?: string;
  gl_general_aggregate?: string;
  gl_products_aggregate?: string;
  has_auto_liability?: boolean;
  liability_limit?: string;
  has_cargo?: boolean;
  cargo_limit?: string;
  cargo_deductible?: string;
  has_reefer?: boolean;
  reefer_limit?: string;
  reefer_deductible?: string;
  comp_deductible?: string;
  coll_deductible?: string;
}

export interface CoiComposeData {
  has_general_liability?: boolean;
  gl_limits_preset?: string;
  has_auto_liability?: boolean;
  liability_limit?: string;
  has_cargo?: boolean;
  cargo_limit?: string;
  cargo_deductible?: string;
  has_reefer?: boolean;
  reefer_limit?: string;
  reefer_deductible?: string;
  comp_deductible?: string;
  coll_deductible?: string;
  description?: string;
  description_dirty?: boolean;
  desc_font_size?: number;
  cargo_disabled?: boolean;
  vehicles?: Array<CoiVehicleOptionData>;
  gl_custom_fields?: Array<CoiGlCustomFieldData>;
  extracted_has_general_liability?: boolean;
  extracted_has_auto_liability?: boolean;
  extracted_has_cargo?: boolean;
  extracted_has_reefer?: boolean;
  insured_name?: string;
  insured_address?: string;
  insured_city?: string;
  insured_state_code?: string;
  insured_zip?: string;
  carrier_name?: string;
  naic_number?: string;
  holder_name?: string;
  holder_address?: string;
  holder_city?: string;
  holder_state?: string;
  holder_zip?: string;
  holder_email?: string;
}

export interface CoiComposeRefreshData {
  compose: CoiComposeData;
  coi_type: string;
}

export interface CoiComposeRefreshRequest {
  policy_id: number;
  mode?: string;
  coi_type?: string;
  holders?: Array<string>;
  vehicle_ids?: Array<number>;
  coverage?: CoiComposeCoverageInput;
  description?: string;
  description_dirty?: boolean;
  reset_description?: boolean;
  desc_font_size?: number;
  insured_name?: string;
  insured_address?: string;
  insured_city?: string;
  insured_state_code?: string;
  insured_zip?: string;
  carrier_name?: string;
  naic_number?: string;
  holder_name?: string;
  holder_address?: string;
  holder_city?: string;
  holder_state?: string;
  holder_zip?: string;
  holder_email?: string;
}

export interface CoiComposeRefreshResponse {
  data: CoiComposeRefreshData;
}

export interface CoiDeliveryRequest {
  policy_id: number;
  mode?: string;
  coi_type?: string;
  holders?: Array<string>;
  vehicle_ids?: Array<number>;
  coverage?: CoiComposeCoverageInput;
  description?: string;
  desc_font_size?: number;
  insured_name?: string;
  insured_address?: string;
  insured_city?: string;
  insured_state_code?: string;
  insured_zip?: string;
  carrier_name?: string;
  naic_number?: string;
  holder_name?: string;
  holder_address?: string;
  holder_city?: string;
  holder_state?: string;
  holder_zip?: string;
  holder_email?: string;
}

export interface CoiDriverItem {
  full_name: string;
  is_excluded?: boolean;
  license_number?: string | null;
}

export interface CoiGenerateData {
  validation: CoiValidationData;
  job?: CoiJobData | null;
}

export interface CoiGenerateResponse {
  data: CoiGenerateData;
}

export interface CoiGlCustomFieldData {
  name: string;
  label: string;
  value: string;
}

export interface CoiGmailActionResponse {
  data: CoiJobGmailData;
}

export interface CoiGmailBatchRequest {
  batch_uuid: string;
}

export interface CoiGmailDraftRequest {
  recipient?: string;
  allow_blank_recipient?: boolean;
  ignored_uuid?: string;
}

export interface CoiGmailDraftRowData {
  operation_uuid: string;
  holder_name: string;
  recipient_display: string;
  status: string;
  status_label: string;
  error_message?: string;
  provider_url?: string;
  can_retry?: boolean;
  can_reconcile?: boolean;
}

export interface CoiGmailPrepareData {
  batch_uuid: string;
  prepared_count: number;
  skipped?: Array<string>;
  gmail: CoiJobGmailData;
}

export interface CoiGmailPrepareResponse {
  data: CoiGmailPrepareData;
}

export interface CoiGmailReconcileRequest {
  operation_uuid: string;
}

export interface CoiHolderOptionData {
  name: string;
  address_summary: string;
  email?: string;
  selected?: boolean;
}

export interface CoiHolderSearchData {
  query: string;
  options: Array<CoiHolderOptionData>;
  selected_names: Array<string>;
  match_count: number;
  has_more: boolean;
  result_limit: number;
}

export interface CoiHolderSearchResponse {
  data: CoiHolderSearchData;
}

export interface CoiJobData {
  job_uuid: string;
  status: string;
  policy_id?: number | null;
  policy_number?: string;
  insured_name?: string;
  holder_name?: string;
  holder_names?: Array<string>;
  coi_type?: string;
  filename?: string;
  warnings?: Array<string>;
  byte_count?: number | null;
  expires_at?: string | null;
  correlation_id?: string | null;
  artifact_ready?: boolean;
  job_type?: string;
  content_type?: string;
  generated_count?: number | null;
  failed_count?: number | null;
  previewable?: boolean;
  created_at?: string | null;
  is_bulk?: boolean;
  download_href?: string | null;
  preview_href?: string | null;
  gmail?: CoiJobGmailData | null;
}

export interface CoiJobGmailData {
  job_uuid: string;
  is_bulk?: boolean;
  connected?: boolean;
  status_label?: string;
  error?: string;
  single?: CoiSingleGmailData | null;
  bulk?: CoiBulkGmailData | null;
  show_panel?: boolean;
  disabled_reason?: string;
}

export interface CoiJobResponse {
  data: CoiJobData;
}

export interface CoiOption {
  value: string;
  label: string;
}

export interface CoiPolicyContextData {
  policy_id: number;
  policy_number: string;
  insured_name: string;
  business_name?: string | null;
  carrier_name?: string | null;
  underwriter_name?: string | null;
  naic_number?: string | null;
  policy_type?: string | null;
  status: string;
  effective_date?: string | null;
  expiration_date?: string | null;
  insured_address?: string | null;
  insured_city?: string | null;
  insured_state_code?: string | null;
  insured_zip?: string | null;
  vehicle_count: number;
  driver_count: number;
  eligible: boolean;
  drivers?: Array<CoiDriverItem>;
  ineligible_reason?: string | null;
}

export interface CoiPolicySearchItem {
  id: number;
  policy_number: string;
  insured_name: string;
  carrier_name?: string | null;
  status: string;
  expiration_date?: string | null;
}

export interface CoiPreviewArtifactData {
  job_uuid: string;
  artifact_uuid: string;
  filename: string;
  byte_count: number;
  content_type?: string;
  expires_at?: string | null;
  artifact_href: string;
}

export interface CoiPreviewData {
  validation: CoiValidationData;
  preview?: CoiPreviewArtifactData | null;
}

export interface CoiPreviewResponse {
  data: CoiPreviewData;
}

export interface CoiSingleGmailData {
  job_uuid: string;
  holder_name: string;
  default_recipient?: string;
  default_subject?: string;
  default_body?: string;
  current?: CoiGmailDraftRowData | null;
  history?: Array<CoiGmailDraftRowData>;
  show_create_form?: boolean;
  show_recipient_field?: boolean;
  create_button_label?: string;
  show_reconcile_form?: boolean;
  show_create_another_form?: boolean;
}

export interface CoiValidateRequest {
  policy_id: number;
  coi_type?: string;
  holders?: Array<string>;
  vehicle_ids?: Array<number>;
  coverage?: CoiComposeCoverageInput;
  description?: string;
  insured_name?: string;
  insured_address?: string;
  insured_city?: string;
  insured_state_code?: string;
  insured_zip?: string;
  carrier_name?: string;
  naic_number?: string;
  holder_name?: string;
  holder_address?: string;
  holder_city?: string;
  holder_state?: string;
  holder_zip?: string;
  holder_email?: string;
}

export interface CoiValidationData {
  ok: boolean;
  errors?: Array<string>;
  warnings?: Array<string>;
}

export interface CoiValidationResponse {
  data: CoiValidationData;
}

export interface CoiVehicleOptionData {
  id: number;
  label: string;
  selected?: boolean;
}

export interface CoiWorkspaceData {
  mode: string;
  search_query: string;
  selected_policy_id: number | null;
  selected_holder_name: string | null;
  selected_holder_names?: Array<string>;
  policy?: CoiPolicyContextData | null;
  holders?: Array<CoiHolderOptionData>;
  holder_search_query?: string;
  holder_match_count?: number;
  holder_has_more?: boolean;
  holder_result_limit?: number;
  search_results?: Array<CoiPolicySearchItem>;
  compose?: CoiComposeData | null;
  missing_policy?: boolean;
  notice?: string;
  coi_type?: string;
  mode_options?: Array<CoiOption>;
  coi_type_options?: Array<CoiOption>;
  gl_limits_options?: Array<string>;
  desc_font_sizes?: Array<number>;
  max_bulk_holders?: number;
}

export interface CoiWorkspaceResponse {
  data: CoiWorkspaceData;
}

export interface CoverageCollectionMutationRequest {
  expected_version: number;
  items: Array<CoverageMutationItem>;
}

export interface CoverageItem {
  name: string;
  code: string | null;
  per_person: number | null;
  per_accident: number | null;
  per_occurrence: number | null;
  combined_single_limit: number | null;
  aggregate: number | null;
  deductible: number | null;
  descriptor: string | null;
  family: string | null;
  vehicle_vin: string | null;
}

export interface CoverageMutationItem {
  coverage_code?: string | null;
  vehicle_vin?: string | null;
  per_person?: string | null;
  per_accident?: string | null;
  per_occurrence?: string | null;
  combined_single_limit?: string | null;
  aggregate?: string | null;
  deductible?: string | null;
  limit_descriptor?: string | null;
}

export interface CustomerAliasItem {
  id: number;
  text: string;
  alias_type: string;
  is_primary: boolean;
}

export interface CustomerDetailData {
  id: number;
  version: number;
  full_name: string;
  primary_email: string | null;
  primary_phone: string | null;
  needs_real_name_entry: boolean;
  created_at: string | null;
  account_name: string | null;
  account_type: string | null;
  account_status: string | null;
  party_name: string | null;
  party_type: string | null;
  party_status: string | null;
  entities: Array<CustomerEntityItem>;
  aliases: Array<CustomerAliasItem>;
  policies: Array<CustomerPolicyItem>;
  is_orphan: boolean;
}

export interface CustomerDetailResponse {
  data: CustomerDetailData;
}

export interface CustomerEntityItem {
  id: number;
  name: string;
  entity_type: string | null;
  is_primary: boolean;
  source: string | null;
}

export interface CustomerEntityMutationRequest {
  expected_version: number;
  entity_name: string;
  entity_type?: string;
}

export interface CustomerListData {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  has_previous: boolean;
  has_next: boolean;
  query: string;
  filter: string;
  items: Array<CustomerListItem>;
}

export interface CustomerListItem {
  id: number;
  full_name: string;
  primary_email: string | null;
  primary_phone: string | null;
  needs_real_name_entry: boolean;
  account_name: string | null;
  party_name: string | null;
  policy_count: number;
  active_policy_count: number;
  is_orphan: boolean;
  alternate_names: Array<string>;
}

export interface CustomerListResponse {
  data: CustomerListData;
}

export interface CustomerMutationData {
  customer: CustomerDetailData;
  message: string;
  replayed: boolean;
}

export interface CustomerMutationResponse {
  data: CustomerMutationData;
}

export interface CustomerNameMutationRequest {
  expected_version: number;
  full_name: string;
}

export interface CustomerPolicyItem {
  id: number;
  policy_number: string;
  policy_type: string | null;
  carrier_name: string | null;
  effective_date: string | null;
  expiration_date: string | null;
  status: string;
}

export interface DashboardActivityData {
  items: Array<DashboardPolicyItem>;
}

export interface DashboardActivityResponse {
  data: DashboardActivityData;
}

export interface DashboardAnalyticsData {
  carrier_distribution: Array<DashboardBreakdownItem>;
  expiration_timeline: Array<DashboardBreakdownItem>;
}

export interface DashboardAnalyticsResponse {
  data: DashboardAnalyticsData;
}

export interface DashboardBreakdownItem {
  label: string;
  count: number;
}

export interface DashboardExpirationGroup {
  total_items: number;
  items: Array<DashboardPolicyItem>;
}

export interface DashboardExpirationsData {
  within_30_days: DashboardExpirationGroup;
  days_31_to_60: DashboardExpirationGroup;
}

export interface DashboardExpirationsResponse {
  data: DashboardExpirationsData;
}

export interface DashboardMetricsData {
  total_policies: number;
  active_policies: number;
  total_vehicles: number;
  total_premium: number;
  expiring_soon_count: number;
  refreshed_at: string;
}

export interface DashboardMetricsResponse {
  data: DashboardMetricsData;
}

export interface DashboardPolicyItem {
  id: number;
  policy_number: string;
  insured_name: string;
  carrier_name: string | null;
  expiration_date: string | null;
  status: string;
  updated_at: string;
  days_until_expiration: number | null;
}

export interface DashboardPolicyLookupData {
  query: string;
  total_items: number;
  items: Array<DashboardPolicyItem>;
}

export interface DashboardPolicyLookupResponse {
  data: DashboardPolicyLookupData;
}

export interface DatabaseEditorOptionsData {
  coverage_codes: Array<EditorOptionItem>;
  interest_types: Array<string>;
}

export interface DatabaseEditorOptionsResponse {
  data: DatabaseEditorOptionsData;
}

export interface DatabaseReportsData {
  days: number;
  query: string;
  jobs_enabled: boolean;
  can_export: boolean;
  reports: Array<ReportEstimateItem>;
}

export interface DatabaseReportsResponse {
  data: DatabaseReportsData;
}

export interface DriverCollectionMutationRequest {
  expected_version: number;
  items: Array<DriverMutationItem>;
}

export interface DriverItem {
  full_name: string;
  is_excluded: boolean;
  license_number: string | null;
}

export interface DriverMutationItem {
  full_name?: string | null;
  license_number?: string | null;
  is_excluded?: boolean;
}

export interface EditorOptionItem {
  value: string;
  label: string;
}

export interface ErrorResponse {
  message: string;
  error_code: string;
  correlation_id: string;
  field_errors?: Array<FieldErrorResponse>;
}

export interface FieldErrorResponse {
  field: string;
  message: string;
  code: string;
}

export interface HistoryChangeItem {
  field: string;
  old_value: unknown;
  new_value: unknown;
}

export interface HistoryEntryItem {
  id: number;
  timestamp: string;
  source: string | null;
  event_type: string;
  policy_version: number;
  display_kind: string;
  changes: Array<HistoryChangeItem>;
}

export interface InterestCollectionMutationRequest {
  expected_version: number;
  items: Array<InterestMutationItem>;
}

export interface InterestItem {
  name: string;
  address: string | null;
  interest_type: string | null;
}

export interface InterestMutationItem {
  name?: string | null;
  address?: string | null;
  interest_type?: string | null;
}

export interface PolicyDeleteData {
  policy_id: number;
  customer_cleanup: string;
  replayed: boolean;
}

export interface PolicyDeleteRequest {
  expected_version: number;
  confirmation: string;
}

export interface PolicyDeleteResponse {
  data: PolicyDeleteData;
}

export interface PolicyDeletionImpactData {
  policy_id: number;
  version: number;
  policy_number: string;
  vehicles: number;
  drivers: number;
  coverages: number;
  additional_interests: number;
  history_entries: number;
  endorsements: number;
  relationships: number;
  premium_snapshots: number;
  documents: number;
  extraction_runs: number;
  coi_email_operations: number;
  inbound_replacements: number;
  customer_cleanup_reason: string;
}

export interface PolicyDeletionImpactResponse {
  data: PolicyDeletionImpactData;
}

export interface PolicyDetailData {
  id: number;
  version: number;
  policy_number: string;
  insured_name: string;
  business_name: string | null;
  carrier_name: string | null;
  underwriter_name: string | null;
  naic_number: string | null;
  policy_type: string | null;
  status: string;
  effective_date: string | null;
  expiration_date: string | null;
  premium: string | null;
  address: string;
  financial_responsibility_name: string | null;
  insured_address: string | null;
  insured_city: string | null;
  insured_state_code: string | null;
  insured_zip: string | null;
  coverages: Array<CoverageItem>;
  vehicles: Array<VehicleItem>;
  drivers: Array<DriverItem>;
  additional_interests: Array<InterestItem>;
}

export interface PolicyDetailResponse {
  data: PolicyDetailData;
}

export interface PolicyHistoryData {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  has_previous: boolean;
  has_next: boolean;
  policy_id: number;
  items: Array<HistoryEntryItem>;
}

export interface PolicyHistoryResponse {
  data: PolicyHistoryData;
}

export interface PolicyListData {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  has_previous: boolean;
  has_next: boolean;
  query: string;
  status: string;
  sort: string;
  items: Array<PolicyListItem>;
}

export interface PolicyListItem {
  id: number;
  policy_number: string;
  insured_name: string;
  carrier_name: string | null;
  underwriter_name: string | null;
  policy_type: string | null;
  effective_date: string | null;
  expiration_date: string | null;
  status: string;
  updated_at: string;
  matched_interest_names: string;
  matched_interest_types: string;
}

export interface PolicyListResponse {
  data: PolicyListData;
}

export interface PolicyMutationData {
  policy: PolicyDetailData;
  message: string;
  replayed: boolean;
}

export interface PolicyMutationResponse {
  data: PolicyMutationData;
}

export interface PolicyScalarMutationRequest {
  expected_version: number;
  insured_name?: string | null;
  business_name?: string | null;
  carrier_name?: string | null;
  underwriter_name?: string | null;
  naic_number?: string | null;
  effective_date?: string | null;
  expiration_date?: string | null;
  premium?: string | null;
  financial_responsibility_name?: string | null;
  insured_address?: string | null;
  insured_city?: string | null;
  insured_state_code?: string | null;
  insured_zip?: string | null;
}

export interface ProcessPoliciesDecisionSummary {
  decision_available?: boolean;
  can_save_extracted?: boolean;
  save_idempotency_key?: string;
  has_existing_policy?: boolean;
  requires_update_confirmation?: boolean;
  is_noop_match?: boolean;
  completion_message?: string;
  completion_warning?: string;
  unavailable_reason?: string;
  review_href?: string | null;
  diff_rows?: Array<ProcessPoliciesDiffRow>;
}

export interface ProcessPoliciesDiffRow {
  field: string;
  label: string;
  database_value: string;
  extracted_value: string;
  change_kind: string;
}

export interface ProcessPoliciesJobData {
  job_uuid: string;
  status: string;
  status_label: string;
  attempt_count: number;
  finished_at: string;
  filename: string;
  error_message: string;
  error_code?: string | null;
  action_error?: string;
  run_href: string | null;
  review_href: string | null;
  back_href?: string;
  poll: boolean;
  note: string;
  can_retry: boolean;
  retry_unavailable_reason?: string;
  decision?: ProcessPoliciesDecisionSummary | null;
}

export interface ProcessPoliciesJobResponse {
  data: ProcessPoliciesJobData;
}

export interface ProcessPoliciesManualField {
  name: string;
  label: string;
  input_type: string;
  value?: string;
  error?: string;
}

export interface ProcessPoliciesManualOptionsData {
  fields: Array<ProcessPoliciesManualField>;
  policy_type: string;
  policy_type_options: Array<string>;
  classification_confidence: string;
  confidence_options: Array<string>;
  error?: string;
  back_href?: string;
}

export interface ProcessPoliciesManualOptionsResponse {
  data: ProcessPoliciesManualOptionsData;
}

export interface ProcessPoliciesManualSubmitData {
  saved: boolean;
  message?: string;
  form?: ProcessPoliciesManualOptionsData | null;
}

export interface ProcessPoliciesManualSubmitRequest {
  values: Record<string, string>;
}

export interface ProcessPoliciesManualSubmitResponse {
  data: ProcessPoliciesManualSubmitData;
}

export interface ProcessPoliciesOptionsData {
  extraction_enabled: boolean;
  max_files: number;
  max_bytes: number;
  max_bytes_label: string;
  note: string;
  policy_type_options: Array<ProcessPoliciesPolicyTypeOption>;
  gemini_state: string;
  gemini_label: string;
  manual_entry_href?: string;
}

export interface ProcessPoliciesOptionsResponse {
  data: ProcessPoliciesOptionsData;
}

export interface ProcessPoliciesPolicyTypeOption {
  value: string;
  label: string;
  selected?: boolean;
}

export interface ProcessPoliciesQueueData {
  empty: boolean;
  poll: boolean;
  inflight: Array<ProcessPoliciesQueueRow>;
  decisions: Array<ProcessPoliciesQueueRow>;
  recent: Array<ProcessPoliciesQueueRow>;
}

export interface ProcessPoliciesQueueResponse {
  data: ProcessPoliciesQueueData;
}

export interface ProcessPoliciesQueueRow {
  job_uuid: string;
  filename: string;
  status: string;
  status_label: string;
  attempt_count: number;
  created_at: string;
  error_message: string;
  error_code?: string | null;
  review_href: string | null;
  job_href: string;
  can_cancel: boolean;
  can_retry: boolean;
  retry_unavailable_reason?: string;
  decision?: ProcessPoliciesDecisionSummary | null;
}

export interface ProcessPoliciesRetryData {
  job_uuid: string;
  created: boolean;
}

export interface ProcessPoliciesRetryResponse {
  data: ProcessPoliciesRetryData;
}

export interface ProcessPoliciesReviewCollectionEditor {
  kind: string;
  rows?: Array<ProcessPoliciesReviewEditableRow>;
  collection_error?: string;
  blocked_reason?: string;
  enabled?: boolean;
}

export interface ProcessPoliciesReviewCollectionsRequest {
  vehicles?: Array<Record<string, string>> | null;
  drivers?: Array<Record<string, string>> | null;
  coverages?: Array<Record<string, string>> | null;
  interests?: Array<Record<string, string>> | null;
}

export interface ProcessPoliciesReviewCustomerMatch {
  confidence: string;
  customer_id: number | null;
  customer_name: string;
  reason: string;
  needs_confirm?: boolean;
  confirmed_customer_id?: number | null;
  denied?: boolean;
  commercial_owner_name?: string;
}

export interface ProcessPoliciesReviewData {
  job_uuid: string;
  available: boolean;
  unavailable_reason: string | null;
  display_filename: string;
  extraction_run_id: number | null;
  document_type: string;
  policy_type: string;
  extractable: boolean | null;
  classification_summary: string;
  policy_fields?: Array<ProcessPoliciesReviewField>;
  editable_policy_fields?: Array<ProcessPoliciesReviewEditableField>;
  coverages?: Array<ProcessPoliciesReviewTableRow>;
  vehicles?: Array<ProcessPoliciesReviewTableRow>;
  drivers?: Array<ProcessPoliciesReviewTableRow>;
  interests?: Array<ProcessPoliciesReviewTableRow>;
  evidence_fields?: Array<ProcessPoliciesReviewField>;
  repair_notes?: Array<string>;
  duplicate?: ProcessPoliciesReviewDuplicate | null;
  coverage_truncated?: boolean;
  vehicle_truncated?: boolean;
  driver_truncated?: boolean;
  interest_truncated?: boolean;
  review_disposition?: string | null;
  review_policy_id?: number | null;
  can_save?: boolean;
  can_skip?: boolean;
  save_idempotency_key?: string;
  skip_idempotency_key?: string;
  vehicle_editor?: ProcessPoliciesReviewCollectionEditor | null;
  driver_editor?: ProcessPoliciesReviewCollectionEditor | null;
  coverage_editor?: ProcessPoliciesReviewCollectionEditor | null;
  interest_editor?: ProcessPoliciesReviewCollectionEditor | null;
  draft_version?: number;
  has_draft?: boolean;
  has_source_document?: boolean;
  document_href?: string | null;
  is_endorsement?: boolean;
  endorsement_fields?: Array<ProcessPoliciesReviewField>;
  unknown_fields?: Array<ProcessPoliciesReviewField>;
  low_confidence_count?: number;
  medium_confidence_count?: number;
  confidence_filter?: string;
  customer_match?: ProcessPoliciesReviewCustomerMatch | null;
  diff_rows?: Array<ProcessPoliciesReviewDiffRow>;
  related_policies?: Array<ProcessPoliciesReviewRelatedPolicy>;
  selected_duplicate_action?: string;
  queue_href?: string;
  job_href?: string;
  draft_notice?: string;
  draft_notice_tone?: string;
}

export interface ProcessPoliciesReviewDiffRow {
  field: string;
  label: string;
  database_value: string;
  extracted_value: string;
  edited_value: string;
  change_kind: string;
}

export interface ProcessPoliciesReviewDispositionData {
  disposition: string;
  job_uuid: string;
  next_job_uuid?: string | null;
  policy_id?: number | null;
  message?: string;
}

export interface ProcessPoliciesReviewDispositionResponse {
  data: ProcessPoliciesReviewDispositionData;
}

export interface ProcessPoliciesReviewDraftRequest {
  expected_draft_version?: number;
  policy_overrides?: Record<string, string>;
  collections?: ProcessPoliciesReviewCollectionsRequest | null;
  duplicate_action?: string | null;
  confirm_customer_id?: number | null;
  customer_match_action?: string | null;
  deny_customer_match?: boolean;
  commercial_owner_name?: string;
}

export interface ProcessPoliciesReviewDuplicate {
  status: string;
  action: string;
  existing_policy_id: number | null;
  message: string;
  change_count?: number | null;
  has_existing_policy?: boolean;
  outcome_label?: string;
  create_new_allowed?: boolean;
  is_noop?: boolean;
  existing_policy_number?: string;
}

export interface ProcessPoliciesReviewEditableField {
  name: string;
  label: string;
  input_type: string;
  value: string;
  error?: string;
  confidence?: string | null;
  evidence_page?: number | null;
  evidence_snippet?: string;
  edited?: boolean;
  extracted_value?: string;
}

export interface ProcessPoliciesReviewEditableRow {
  index: number;
  values?: Record<string, string>;
  errors?: Record<string, string>;
}

export interface ProcessPoliciesReviewField {
  label: string;
  value: string;
  confidence?: string | null;
}

export interface ProcessPoliciesReviewRelatedPolicy {
  policy_id: number;
  policy_number: string;
  insured_name: string;
  carrier_name: string;
  relationship_type: string;
  relationship_label: string;
  score_percent: string;
}

export interface ProcessPoliciesReviewResponse {
  data: ProcessPoliciesReviewData;
}

export interface ProcessPoliciesReviewSaveRequest {
  policy_overrides?: Record<string, string>;
  collections?: ProcessPoliciesReviewCollectionsRequest | null;
  duplicate_action?: string | null;
  confirm_existing_update?: boolean;
  confirm_customer_id?: number | null;
  customer_match_action?: string | null;
  deny_customer_match?: boolean;
  commercial_owner_name?: string;
  related_policy_id?: number | null;
  relationship_type?: string | null;
}

export interface ProcessPoliciesReviewTableRow {
  cells?: Record<string, string>;
}

export interface ProcessPoliciesRunDetailData {
  id: number;
  status: string;
  correlation_id: string;
  document_sha256: string;
  document_sha256_short: string;
  started_at: string;
  completed_at: string;
  duration_label: string;
  requested_policy_type: string;
  resolved_policy_type: string;
  document_type: string;
  extraction_goal: string;
  routing_source: string;
  source: string;
  contract_version: string;
  routing_model: string;
  extraction_model: string;
  config_fingerprint: string;
  input_tokens: string;
  cached_input_tokens: string;
  output_tokens: string;
  total_tokens: string;
  cost_label: string;
  retry_count: string;
  error_class: string;
  policy_id_label: string;
  document_id_label: string;
  step_count: string;
  quality_flag_count: string;
  back_href: string;
  policy_href: string | null;
}

export interface ProcessPoliciesRunDetailResponse {
  data: ProcessPoliciesRunDetailData;
}

export interface ProcessPoliciesRunRow {
  id: number;
  status: string;
  correlation_id: string;
  document_sha256_short: string;
  started_at: string;
  completed_at: string;
  duration_label: string;
  document_type: string;
  policy_type: string;
  model: string;
  policy_id_label: string;
  detail_href: string;
}

export interface ProcessPoliciesRunsData {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  has_previous: boolean;
  has_next: boolean;
  empty: boolean;
  items: Array<ProcessPoliciesRunRow>;
  migration_note: string;
}

export interface ProcessPoliciesRunsResponse {
  data: ProcessPoliciesRunsData;
}

export interface ProcessPoliciesSaveExtractedData {
  disposition: string;
  job_uuid: string;
  next_job_uuid?: string | null;
  policy_id?: number | null;
}

export interface ProcessPoliciesSaveExtractedRequest {
  duplicate_action?: string | null;
  confirm_existing_update?: boolean;
}

export interface ProcessPoliciesSaveExtractedResponse {
  data: ProcessPoliciesSaveExtractedData;
}

export interface ProcessPoliciesUploadData {
  job_uuids: Array<string>;
  errors: Array<ProcessPoliciesUploadError>;
  uploaded_count: number;
  error_count: number;
}

export interface ProcessPoliciesUploadError {
  filename: string;
  message: string;
}

export interface ProcessPoliciesUploadResponse {
  data: ProcessPoliciesUploadData;
}

export interface ReportEstimateItem {
  key: string;
  label: string;
  row_count: number;
  row_limit: number;
  within_limit: boolean;
  synchronous_downloads: Record<string, string>;
  job_creation_href?: string | null;
}

export interface SessionData {
  user_id: number;
  email: string;
  display_name?: string | null;
  role: string;
  capabilities: Array<string>;
  csrf_token: string;
  enabled_workflows: Array<string>;
}

export interface SessionResponse {
  data: SessionData;
}

export interface ShellData {
  navigation: Array<ShellNavigationItem>;
  settings_href: string | null;
  gmail: ShellGmailStatus;
  gemini: ShellServiceStatus;
  usage: ShellUsageStatus;
}

export interface ShellGmailStatus {
  configured: boolean;
  state: string;
  label: string;
  authorized_email: string | null;
  connect_allowed: boolean;
  disconnect_allowed: boolean;
}

export interface ShellNavigationItem {
  key: string;
  label: string;
  href: string;
  group: "primary" | "admin";
}

export interface ShellResponse {
  data: ShellData;
}

export interface ShellServiceStatus {
  state: string;
  label: string;
}

export interface ShellUsageStatus {
  state: string;
  label: string;
  daily_cost: number | null;
  daily_calls: number | null;
}

export interface TelemetryBreakdownItem {
  label: string;
  status: string;
  count: number;
  cost: number;
  avg_latency_ms: number;
  aggregate_value: number;
}

export interface TelemetryCoiMetrics {
  single: number;
  bulk: number;
  failures: number;
  total: number;
}

export interface TelemetryEventItem {
  timestamp: string;
  event: string;
  category: string | null;
  status: string | null;
  correlation_id: string | null;
  count: number | null;
  duration_ms: number | null;
}

export interface TelemetryEventsData {
  range_label: string;
  refreshed_at: string;
  summary: Array<TelemetryBreakdownItem>;
  rows: Array<TelemetryEventItem>;
  page: TelemetryPageMeta;
}

export interface TelemetryEventsResponse {
  data: TelemetryEventsData;
}

export interface TelemetryExtractionMetrics {
  started: number;
  completed_success: number;
  completed_cache: number;
  completed_non_extractable: number;
  completed_total: number;
  failed: number;
  total: number;
  failure_rate: number;
  cache_hits: number;
  avg_duration_ms: number;
}

export interface TelemetryHealth {
  label: string;
  tone: string;
  note: string;
}

export interface TelemetryIncidentItem {
  timestamp: string;
  source: string;
  event: string;
  status: string;
  detail: string;
  correlation_id: string | null;
}

export interface TelemetryIncidentsData {
  range_label: string;
  refreshed_at: string;
  items: Array<TelemetryIncidentItem>;
}

export interface TelemetryIncidentsResponse {
  data: TelemetryIncidentsData;
}

export interface TelemetryOverviewData {
  range_label: string;
  range_options: Array<string>;
  retention_days: number;
  refreshed_at: string;
  health: TelemetryHealth;
  usage: TelemetryUsageAggregate;
  previous_usage: TelemetryUsageAggregate;
  extraction: TelemetryExtractionMetrics;
  previous_extraction: TelemetryExtractionMetrics;
  coi: TelemetryCoiMetrics;
  previous_coi: TelemetryCoiMetrics;
  retries: number;
  previous_retries: number;
}

export interface TelemetryOverviewResponse {
  data: TelemetryOverviewData;
}

export interface TelemetryPageMeta {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  has_previous: boolean;
  has_next: boolean;
}

export interface TelemetryUsageAggregate {
  calls: number;
  success: number;
  issues: number;
  spend: number;
  input_tokens: number;
  output_tokens: number;
  avg_latency_ms: number;
}

export interface TelemetryUsageData {
  range_label: string;
  refreshed_at: string;
  aggregate: TelemetryUsageAggregate;
  breakdown: Array<TelemetryBreakdownItem>;
  rows: Array<TelemetryUsageItem>;
  page: TelemetryPageMeta;
}

export interface TelemetryUsageItem {
  timestamp: string;
  model: string;
  request_type: string;
  status: string;
  input_tokens: number;
  output_tokens: number;
  cost: number;
  latency_ms: number;
  correlation_id: string | null;
}

export interface TelemetryUsageResponse {
  data: TelemetryUsageData;
}

export interface VehicleCollectionMutationRequest {
  expected_version: number;
  items: Array<VehicleMutationItem>;
}

export interface VehicleItem {
  year: number | null;
  make: string | null;
  model: string | null;
  vin: string | null;
  vehicle_type: string | null;
  gvw: number | null;
  chassis: string | null;
  body: string | null;
}

export interface VehicleMutationItem {
  year?: string | null;
  make?: string | null;
  model?: string | null;
  vin?: string | null;
  gvw?: string | null;
  type?: string | null;
  chassis?: string | null;
  body?: string | null;
}
