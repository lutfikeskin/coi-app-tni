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
