// This file is generated from frontend/openapi.json.
// Run `npm run api:generate` from frontend/; do not edit by hand.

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
