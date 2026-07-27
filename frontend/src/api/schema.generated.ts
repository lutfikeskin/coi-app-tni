// This file is generated from frontend/openapi.json.
// Run `npm run api:generate` from frontend/; do not edit by hand.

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
