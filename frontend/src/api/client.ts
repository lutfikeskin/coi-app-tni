import type {
  DashboardActivityResponse,
  DashboardAnalyticsResponse,
  DashboardExpirationsResponse,
  DashboardMetricsResponse,
  DashboardPolicyLookupResponse,
  ErrorResponse,
  SessionResponse,
  ShellResponse,
} from "./schema.generated";

export type {
  DashboardActivityResponse,
  DashboardAnalyticsResponse,
  DashboardExpirationsResponse,
  DashboardMetricsResponse,
  DashboardPolicyLookupResponse,
  SessionResponse,
  ShellResponse,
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
