import type {
  AuditEventDetailResponse,
  AuditFilterOptionsResponse,
  AuditPageResponse,
  CoiAddHolderResponse,
  CoiComposeRefreshRequest,
  CoiComposeRefreshResponse,
  CoiDeliveryRequest,
  CoiGenerateResponse,
  CoiGmailActionResponse,
  CoiGmailBatchRequest,
  CoiGmailDraftRequest,
  CoiGmailPrepareResponse,
  CoiGmailReconcileRequest,
  CoiHolderSearchResponse,
  CoiJobResponse,
  CoiPreviewResponse,
  CoiValidateRequest,
  CoiValidationResponse,
  CoiWorkspaceResponse,
  DashboardActivityResponse,
  DashboardAnalyticsResponse,
  DashboardExpirationsResponse,
  DashboardMetricsResponse,
  DashboardPolicyLookupResponse,
  CustomerDetailResponse,
  CustomerEntityMutationRequest,
  CustomerListResponse,
  CustomerMutationResponse,
  CustomerNameMutationRequest,
  CoverageCollectionMutationRequest,
  DatabaseReportsResponse,
  DatabaseEditorOptionsResponse,
  ErrorResponse,
  DriverCollectionMutationRequest,
  InterestCollectionMutationRequest,
  ProcessPoliciesJobResponse,
  ProcessPoliciesManualOptionsData,
  ProcessPoliciesManualOptionsResponse,
  ProcessPoliciesManualSubmitRequest,
  ProcessPoliciesManualSubmitResponse,
  ProcessPoliciesOptionsResponse,
  ProcessPoliciesQueueResponse,
  ProcessPoliciesQueueRow,
  ProcessPoliciesRetryResponse,
  ProcessPoliciesReviewDispositionResponse,
  ProcessPoliciesReviewDraftRequest,
  ProcessPoliciesReviewResponse,
  ProcessPoliciesReviewSaveRequest,
  ProcessPoliciesReviewData,
  ProcessPoliciesReviewCollectionEditor,
  ProcessPoliciesRunDetailResponse,
  ProcessPoliciesRunsResponse,
  ProcessPoliciesSaveExtractedRequest,
  ProcessPoliciesSaveExtractedResponse,
  ProcessPoliciesUploadResponse,
  SessionResponse,
  ShellResponse,
  TelemetryEventsResponse,
  TelemetryIncidentsResponse,
  TelemetryOverviewResponse,
  TelemetryUsageResponse,
  PolicyDetailResponse,
  PolicyDeleteRequest,
  PolicyDeleteResponse,
  PolicyDeletionImpactResponse,
  PolicyHistoryResponse,
  PolicyListResponse,
  PolicyMutationResponse,
  PolicyScalarMutationRequest,
  VehicleCollectionMutationRequest,
} from "./schema.generated";

export type {
  AuditEventDetailResponse,
  AuditFilterOptionsResponse,
  AuditPageResponse,
  CoiAddHolderResponse,
  CoiComposeRefreshRequest,
  CoiComposeRefreshResponse,
  CoiDeliveryRequest,
  CoiGenerateResponse,
  CoiGmailActionResponse,
  CoiGmailBatchRequest,
  CoiGmailDraftRequest,
  CoiGmailPrepareResponse,
  CoiGmailReconcileRequest,
  CoiHolderSearchResponse,
  CoiJobResponse,
  CoiPreviewResponse,
  CoiValidateRequest,
  CoiValidationResponse,
  CoiWorkspaceResponse,
  DashboardActivityResponse,
  DashboardAnalyticsResponse,
  DashboardExpirationsResponse,
  DashboardMetricsResponse,
  DashboardPolicyLookupResponse,
  CustomerDetailResponse,
  CustomerEntityMutationRequest,
  CustomerListResponse,
  CustomerMutationResponse,
  CustomerNameMutationRequest,
  CoverageCollectionMutationRequest,
  DatabaseReportsResponse,
  DatabaseEditorOptionsResponse,
  DriverCollectionMutationRequest,
  InterestCollectionMutationRequest,
  ProcessPoliciesJobResponse,
  ProcessPoliciesManualOptionsData,
  ProcessPoliciesManualOptionsResponse,
  ProcessPoliciesManualSubmitRequest,
  ProcessPoliciesManualSubmitResponse,
  ProcessPoliciesOptionsResponse,
  ProcessPoliciesQueueResponse,
  ProcessPoliciesQueueRow,
  ProcessPoliciesRetryResponse,
  ProcessPoliciesReviewDispositionResponse,
  ProcessPoliciesReviewDraftRequest,
  ProcessPoliciesReviewResponse,
  ProcessPoliciesReviewSaveRequest,
  ProcessPoliciesReviewData,
  ProcessPoliciesReviewCollectionEditor,
  ProcessPoliciesRunDetailResponse,
  ProcessPoliciesRunsResponse,
  ProcessPoliciesSaveExtractedRequest,
  ProcessPoliciesSaveExtractedResponse,
  ProcessPoliciesUploadResponse,
  PolicyDeleteRequest,
  PolicyDeleteResponse,
  PolicyDeletionImpactResponse,
  PolicyDetailResponse,
  PolicyHistoryResponse,
  PolicyListResponse,
  PolicyMutationResponse,
  PolicyScalarMutationRequest,
  SessionResponse,
  ShellResponse,
  TelemetryEventsResponse,
  TelemetryIncidentsResponse,
  TelemetryOverviewResponse,
  TelemetryUsageResponse,
  VehicleCollectionMutationRequest,
};

type ApiRequestInit = RequestInit & {
  correlationId?: string;
  idempotencyKey?: string;
};

let sessionCsrfToken: string | null = null;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly correlationId: string;
  readonly fieldErrors: ErrorResponse["field_errors"];

  constructor(status: number, payload: ErrorResponse) {
    super(payload.message);
    this.name = "ApiError";
    this.status = status;
    this.code = payload.error_code;
    this.correlationId = payload.correlation_id;
    this.fieldErrors = payload.field_errors;
  }
}

export type AuditListParameters = {
  startDate?: string;
  endDate?: string;
  actorEmail?: string;
  action?: string;
  category?: string;
  outcome?: string;
  objectType?: string;
  page?: number;
};

function auditQuery(parameters: AuditListParameters): string {
  const query = new URLSearchParams();
  if (parameters.startDate) query.set("start_date", parameters.startDate);
  if (parameters.endDate) query.set("end_date", parameters.endDate);
  if (parameters.actorEmail) query.set("actor_email", parameters.actorEmail);
  if (parameters.action) query.set("action", parameters.action);
  if (parameters.category) query.set("category", parameters.category);
  if (parameters.outcome) query.set("outcome", parameters.outcome);
  if (parameters.objectType) query.set("object_type", parameters.objectType);
  if (parameters.page && parameters.page !== 1) query.set("page", String(parameters.page));
  return query.toString();
}

export function getAuditOptions(signal?: AbortSignal): Promise<AuditFilterOptionsResponse> {
  return apiRequest("/api/v1/audit/options", { signal });
}

export function getAuditEvents(
  parameters: AuditListParameters,
  signal?: AbortSignal,
): Promise<AuditPageResponse> {
  return apiRequest(`/api/v1/audit/events?${auditQuery(parameters)}`, { signal });
}

export function getAuditEvent(eventUuid: string, signal?: AbortSignal): Promise<AuditEventDetailResponse> {
  return apiRequest(`/api/v1/audit/events/${encodeURIComponent(eventUuid)}`, { signal });
}

export function auditExportUrl(parameters: AuditListParameters): string {
  return `/api/v1/audit/export?${auditQuery(parameters)}`;
}

export async function apiRequest<T>(
  path: string,
  init: ApiRequestInit = {},
): Promise<T> {
  const { correlationId, idempotencyKey, ...requestInit } = init;
  const headers = new Headers(requestInit.headers);
  headers.set("Accept", "application/json");
  headers.set("X-Correlation-ID", correlationId ?? crypto.randomUUID());
  if (idempotencyKey) {
    headers.set("Idempotency-Key", idempotencyKey);
  }
  if (typeof requestInit.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const method = (requestInit.method ?? "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && sessionCsrfToken) {
    headers.set("X-CSRF-Token", sessionCsrfToken);
  }
  const response = await fetch(path, {
    ...requestInit,
    credentials: "same-origin",
    headers,
  });

  if (!response.ok) {
    const payload = (await response.json()) as ErrorResponse;
    if (response.status === 401) {
      sessionCsrfToken = null;
    }
    throw new ApiError(response.status, payload);
  }
  return (await response.json()) as T;
}

export async function getSession(signal?: AbortSignal): Promise<SessionResponse> {
  const response = await apiRequest<SessionResponse>("/api/v1/session", { signal });
  sessionCsrfToken = response.data.csrf_token;
  return response;
}

export function getShell(signal?: AbortSignal): Promise<ShellResponse> {
  return apiRequest<ShellResponse>("/api/v1/shell", { signal });
}

export function getCoiWorkspace(
  params: {
    policyId?: number | null;
    mode?: string;
    query?: string;
    holderQuery?: string;
    coiType?: string;
    holders?: string[];
  } = {},
  signal?: AbortSignal,
): Promise<CoiWorkspaceResponse> {
  const search = new URLSearchParams();
  if (params.policyId != null) search.set("policy_id", String(params.policyId));
  if (params.mode) search.set("mode", params.mode);
  if (params.query) search.set("query", params.query);
  if (params.holderQuery) search.set("holder_query", params.holderQuery);
  if (params.coiType) search.set("coi_type", params.coiType);
  for (const holder of params.holders ?? []) search.append("holder", holder);
  const suffix = search.toString() ? `?${search.toString()}` : "";
  return apiRequest<CoiWorkspaceResponse>(`/api/v1/coi/workspace${suffix}`, { signal });
}

export function searchCoiHolders(
  params: { query?: string; selectedHolders?: string[] } = {},
  signal?: AbortSignal,
): Promise<CoiHolderSearchResponse> {
  const search = new URLSearchParams();
  if (params.query) search.set("query", params.query);
  for (const holder of params.selectedHolders ?? []) search.append("selected_holder", holder);
  const suffix = search.toString() ? `?${search.toString()}` : "";
  return apiRequest<CoiHolderSearchResponse>(`/api/v1/coi/holders/search${suffix}`, { signal });
}

export function refreshCoiCompose(
  payload: CoiComposeRefreshRequest,
): Promise<CoiComposeRefreshResponse> {
  return apiRequest("/api/v1/coi/compose/refresh", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function validateCoiCompose(payload: CoiValidateRequest): Promise<CoiValidationResponse> {
  return apiRequest("/api/v1/coi/validate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function addCoiHolder(payload: {
  name: string;
  address?: string;
  city?: string;
  state?: string;
  zip?: string;
  email?: string;
}): Promise<CoiAddHolderResponse> {
  return apiRequest("/api/v1/coi/holders", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function previewCoiCertificate(
  payload: CoiDeliveryRequest,
  idempotencyKey: string,
): Promise<CoiPreviewResponse> {
  return apiRequest("/api/v1/coi/preview", {
    method: "POST",
    body: JSON.stringify(payload),
    idempotencyKey,
  });
}

export function generateCoiCertificate(
  payload: CoiDeliveryRequest,
  idempotencyKey: string,
): Promise<CoiGenerateResponse> {
  return apiRequest("/api/v1/coi/generate", {
    method: "POST",
    body: JSON.stringify(payload),
    idempotencyKey,
  });
}

export function getCoiJob(
  jobUuid: string,
  params: { batchUuid?: string } = {},
  signal?: AbortSignal,
): Promise<CoiJobResponse> {
  const search = new URLSearchParams();
  if (params.batchUuid) search.set("batch_uuid", params.batchUuid);
  const suffix = search.toString() ? `?${search.toString()}` : "";
  return apiRequest(`/api/v1/coi/jobs/${encodeURIComponent(jobUuid)}${suffix}`, { signal });
}

export function createCoiGmailDraft(
  jobUuid: string,
  payload: CoiGmailDraftRequest,
): Promise<CoiGmailActionResponse> {
  return apiRequest(`/api/v1/coi/jobs/${encodeURIComponent(jobUuid)}/gmail-draft`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function reconcileCoiGmailDraft(
  jobUuid: string,
  payload: CoiGmailReconcileRequest,
): Promise<CoiGmailActionResponse> {
  return apiRequest(`/api/v1/coi/jobs/${encodeURIComponent(jobUuid)}/gmail-draft/reconcile`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function prepareCoiGmailDrafts(jobUuid: string): Promise<CoiGmailPrepareResponse> {
  return apiRequest(`/api/v1/coi/jobs/${encodeURIComponent(jobUuid)}/gmail-drafts/prepare`, {
    method: "POST",
  });
}

export function confirmCoiGmailDrafts(
  jobUuid: string,
  payload: CoiGmailBatchRequest,
): Promise<CoiGmailActionResponse> {
  return apiRequest(`/api/v1/coi/jobs/${encodeURIComponent(jobUuid)}/gmail-drafts/confirm`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function discardCoiGmailDrafts(
  jobUuid: string,
  payload: CoiGmailBatchRequest,
): Promise<CoiGmailActionResponse> {
  return apiRequest(`/api/v1/coi/jobs/${encodeURIComponent(jobUuid)}/gmail-drafts/discard`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

function telemetryQuery(range: string, page?: number): string {
  const parameters = new URLSearchParams({ range });
  if (page && page !== 1) parameters.set("page", String(page));
  return parameters.toString();
}

export function getTelemetryOverview(
  range: string,
  signal?: AbortSignal,
): Promise<TelemetryOverviewResponse> {
  return apiRequest(`/api/v1/telemetry/overview?${telemetryQuery(range)}`, { signal });
}

export function getTelemetryUsage(
  range: string,
  page: number,
  signal?: AbortSignal,
): Promise<TelemetryUsageResponse> {
  return apiRequest(`/api/v1/telemetry/usage?${telemetryQuery(range, page)}`, { signal });
}

export function getTelemetryIncidents(
  range: string,
  signal?: AbortSignal,
): Promise<TelemetryIncidentsResponse> {
  return apiRequest(`/api/v1/telemetry/incidents?${telemetryQuery(range)}`, { signal });
}

export function getTelemetryEvents(
  range: string,
  page: number,
  signal?: AbortSignal,
): Promise<TelemetryEventsResponse> {
  return apiRequest(`/api/v1/telemetry/events?${telemetryQuery(range, page)}`, { signal });
}

export function getDashboardMetrics(signal?: AbortSignal): Promise<DashboardMetricsResponse> {
  return apiRequest<DashboardMetricsResponse>("/api/v1/dashboard/metrics", { signal });
}

export function getDashboardExpirations(
  signal?: AbortSignal,
): Promise<DashboardExpirationsResponse> {
  return apiRequest<DashboardExpirationsResponse>("/api/v1/dashboard/expirations", { signal });
}

export function getDashboardAnalytics(
  signal?: AbortSignal,
): Promise<DashboardAnalyticsResponse> {
  return apiRequest<DashboardAnalyticsResponse>("/api/v1/dashboard/analytics", { signal });
}

export function getDashboardActivity(signal?: AbortSignal): Promise<DashboardActivityResponse> {
  return apiRequest<DashboardActivityResponse>("/api/v1/dashboard/activity", { signal });
}

export function getDashboardPolicyLookup(
  query: string,
  signal?: AbortSignal,
): Promise<DashboardPolicyLookupResponse> {
  const parameters = new URLSearchParams({ query });
  return apiRequest<DashboardPolicyLookupResponse>(
    `/api/v1/dashboard/policy-lookup?${parameters.toString()}`,
    { signal },
  );
}

export type PolicyListParameters = {
  query?: string;
  status?: string;
  sort?: string;
  page?: number;
  pageSize?: number;
};

export function getDatabasePolicies(
  parameters: PolicyListParameters,
  signal?: AbortSignal,
): Promise<PolicyListResponse> {
  const query = new URLSearchParams();
  if (parameters.query) query.set("query", parameters.query);
  if (parameters.status) query.set("status", parameters.status);
  if (parameters.sort) query.set("sort", parameters.sort);
  if (parameters.page && parameters.page !== 1) query.set("page", String(parameters.page));
  if (parameters.pageSize) query.set("page_size", String(parameters.pageSize));
  return apiRequest<PolicyListResponse>(`/api/v1/database/policies?${query.toString()}`, { signal });
}

export function getDatabasePolicy(id: number, signal?: AbortSignal): Promise<PolicyDetailResponse> {
  return apiRequest<PolicyDetailResponse>(`/api/v1/database/policies/${id}`, { signal });
}

export type CustomerListParameters = {
  query?: string;
  filter?: string;
  page?: number;
  pageSize?: number;
};

export function getDatabaseCustomers(
  parameters: CustomerListParameters,
  signal?: AbortSignal,
): Promise<CustomerListResponse> {
  const query = new URLSearchParams();
  if (parameters.query) query.set("query", parameters.query);
  if (parameters.filter && parameters.filter !== "active") query.set("filter", parameters.filter);
  if (parameters.page && parameters.page !== 1) query.set("page", String(parameters.page));
  if (parameters.pageSize) query.set("page_size", String(parameters.pageSize));
  return apiRequest<CustomerListResponse>(`/api/v1/database/customers?${query.toString()}`, { signal });
}

export function getDatabaseCustomer(id: number, signal?: AbortSignal): Promise<CustomerDetailResponse> {
  return apiRequest<CustomerDetailResponse>(`/api/v1/database/customers/${id}`, { signal });
}

export function getDatabaseReports(
  days: number,
  queryValue: string,
  signal?: AbortSignal,
): Promise<DatabaseReportsResponse> {
  const query = new URLSearchParams({ days: String(days) });
  if (queryValue) query.set("query", queryValue);
  return apiRequest<DatabaseReportsResponse>(`/api/v1/database/reports?${query.toString()}`, { signal });
}

export function getDatabaseEditorOptions(signal?: AbortSignal): Promise<DatabaseEditorOptionsResponse> {
  return apiRequest("/api/v1/database/editor-options", { signal });
}

function mutationInit(method: string, payload: unknown, idempotencyKey: string): ApiRequestInit {
  return { method, body: JSON.stringify(payload), idempotencyKey };
}

export function updateDatabasePolicy(
  id: number,
  payload: PolicyScalarMutationRequest,
  idempotencyKey: string,
): Promise<PolicyMutationResponse> {
  return apiRequest(`/api/v1/database/policies/${id}`, mutationInit("PUT", payload, idempotencyKey));
}

export function updateDatabasePolicyVehicles(
  id: number,
  payload: VehicleCollectionMutationRequest,
  idempotencyKey: string,
): Promise<PolicyMutationResponse> {
  return apiRequest(`/api/v1/database/policies/${id}/vehicles`, mutationInit("PUT", payload, idempotencyKey));
}

export function updateDatabasePolicyDrivers(
  id: number,
  payload: DriverCollectionMutationRequest,
  idempotencyKey: string,
): Promise<PolicyMutationResponse> {
  return apiRequest(`/api/v1/database/policies/${id}/drivers`, mutationInit("PUT", payload, idempotencyKey));
}

export function updateDatabasePolicyCoverages(
  id: number,
  payload: CoverageCollectionMutationRequest,
  idempotencyKey: string,
): Promise<PolicyMutationResponse> {
  return apiRequest(`/api/v1/database/policies/${id}/coverages`, mutationInit("PUT", payload, idempotencyKey));
}

export function updateDatabasePolicyInterests(
  id: number,
  payload: InterestCollectionMutationRequest,
  idempotencyKey: string,
): Promise<PolicyMutationResponse> {
  return apiRequest(`/api/v1/database/policies/${id}/interests`, mutationInit("PUT", payload, idempotencyKey));
}

export function getDatabasePolicyHistory(
  id: number,
  page: number,
  signal?: AbortSignal,
): Promise<PolicyHistoryResponse> {
  return apiRequest(`/api/v1/database/policies/${id}/history?page=${page}`, { signal });
}

export function getDatabasePolicyDeletionImpact(
  id: number,
  signal?: AbortSignal,
): Promise<PolicyDeletionImpactResponse> {
  return apiRequest(`/api/v1/database/policies/${id}/deletion-impact`, { signal });
}

export function deleteDatabasePolicy(
  id: number,
  payload: PolicyDeleteRequest,
  idempotencyKey: string,
): Promise<PolicyDeleteResponse> {
  return apiRequest(`/api/v1/database/policies/${id}`, mutationInit("DELETE", payload, idempotencyKey));
}

export function updateDatabaseCustomerName(
  id: number,
  payload: CustomerNameMutationRequest,
  idempotencyKey: string,
): Promise<CustomerMutationResponse> {
  return apiRequest(`/api/v1/database/customers/${id}/personal-name`, mutationInit("POST", payload, idempotencyKey));
}

export function addDatabaseCustomerEntity(
  id: number,
  payload: CustomerEntityMutationRequest,
  idempotencyKey: string,
): Promise<CustomerMutationResponse> {
  return apiRequest(`/api/v1/database/customers/${id}/entities`, mutationInit("POST", payload, idempotencyKey));
}

export function getProcessPoliciesOptions(
  signal?: AbortSignal,
): Promise<ProcessPoliciesOptionsResponse> {
  return apiRequest("/api/v1/process-policies/options", { signal });
}

export function getProcessPoliciesQueue(
  signal?: AbortSignal,
): Promise<ProcessPoliciesQueueResponse> {
  return apiRequest("/api/v1/process-policies/queue", { signal });
}

export function getProcessPoliciesJob(
  jobUuid: string,
  signal?: AbortSignal,
): Promise<ProcessPoliciesJobResponse> {
  return apiRequest(`/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}`, { signal });
}

export function uploadProcessPoliciesDocuments(
  files: File[],
  options: {
    requestedPolicyType?: string;
    forceRefresh?: boolean;
    idempotencyKey: string;
  },
): Promise<ProcessPoliciesUploadResponse> {
  const body = new FormData();
  for (const file of files) {
    body.append("file", file);
  }
  if (options.requestedPolicyType) {
    body.append("requested_policy_type", options.requestedPolicyType);
  }
  if (options.forceRefresh) {
    body.append("force_refresh", "1");
  }
  return apiRequest("/api/v1/process-policies/uploads", {
    method: "POST",
    body,
    idempotencyKey: options.idempotencyKey,
  });
}

export function cancelProcessPoliciesJob(
  jobUuid: string,
): Promise<ProcessPoliciesQueueResponse> {
  return apiRequest(`/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/cancel`, {
    method: "POST",
  });
}

export function retryProcessPoliciesJob(
  jobUuid: string,
  idempotencyKey: string,
): Promise<ProcessPoliciesRetryResponse> {
  return apiRequest(`/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/retry`, {
    method: "POST",
    idempotencyKey,
  });
}

export function saveExtractedProcessPoliciesJob(
  jobUuid: string,
  payload: ProcessPoliciesSaveExtractedRequest,
  idempotencyKey: string,
): Promise<ProcessPoliciesSaveExtractedResponse> {
  return apiRequest(
    `/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/save-extracted`,
    mutationInit("POST", payload, idempotencyKey),
  );
}

export function getProcessPoliciesManual(
  signal?: AbortSignal,
): Promise<ProcessPoliciesManualOptionsResponse> {
  return apiRequest("/api/v1/process-policies/manual", { signal });
}

export function submitProcessPoliciesManual(
  payload: ProcessPoliciesManualSubmitRequest,
): Promise<ProcessPoliciesManualSubmitResponse> {
  return apiRequest("/api/v1/process-policies/manual", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getProcessPoliciesRuns(
  page = 1,
  signal?: AbortSignal,
): Promise<ProcessPoliciesRunsResponse> {
  const query = new URLSearchParams();
  if (page !== 1) query.set("page", String(page));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest(`/api/v1/process-policies/runs${suffix}`, { signal });
}

export function getProcessPoliciesRun(
  runId: number,
  page = 1,
  signal?: AbortSignal,
): Promise<ProcessPoliciesRunDetailResponse> {
  const query = new URLSearchParams();
  if (page !== 1) query.set("page", String(page));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest(`/api/v1/process-policies/runs/${runId}${suffix}`, { signal });
}

export function getProcessPoliciesReview(
  jobUuid: string,
  confidence = "",
  signal?: AbortSignal,
): Promise<ProcessPoliciesReviewResponse> {
  const query = new URLSearchParams();
  if (confidence) query.set("confidence", confidence);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest(
    `/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/review${suffix}`,
    { signal },
  );
}

export function upsertProcessPoliciesReviewDraft(
  jobUuid: string,
  payload: ProcessPoliciesReviewDraftRequest,
): Promise<ProcessPoliciesReviewResponse> {
  return apiRequest(
    `/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/review/draft`,
    { method: "POST", body: JSON.stringify(payload) },
  );
}

export function discardProcessPoliciesReviewDraft(
  jobUuid: string,
): Promise<ProcessPoliciesReviewResponse> {
  return apiRequest(
    `/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/review/draft/discard`,
    { method: "POST" },
  );
}

export function saveProcessPoliciesReview(
  jobUuid: string,
  payload: ProcessPoliciesReviewSaveRequest,
  idempotencyKey: string,
): Promise<ProcessPoliciesReviewDispositionResponse> {
  return apiRequest(
    `/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/save`,
    mutationInit("POST", payload, idempotencyKey),
  );
}

export function skipProcessPoliciesReview(
  jobUuid: string,
  idempotencyKey: string,
): Promise<ProcessPoliciesReviewDispositionResponse> {
  return apiRequest(
    `/api/v1/process-policies/jobs/${encodeURIComponent(jobUuid)}/skip`,
    { method: "POST", idempotencyKey },
  );
}
