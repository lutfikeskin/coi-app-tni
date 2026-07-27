import { ApiError } from "../../api/client";

export function MutationFeedback({ error, message }: { error?: unknown; message?: string | null }) {
  if (message) return <div className="mutation-feedback success" role="status">{message}</div>;
  if (!error) return null;
  const apiError = error instanceof ApiError ? error : null;
  return <div className="mutation-feedback is-error" role="alert">
    <strong>{apiError?.status === 409 ? "The record changed before this save completed." : apiError?.message ?? "The change could not be saved."}</strong>
    {apiError?.fieldErrors?.length ? <ul>{apiError.fieldErrors.map((item) => <li key={`${item.field}-${item.code}`}><strong>{item.field.replaceAll("_", " ")}</strong>: {item.message}</li>)}</ul> : null}
    {apiError?.correlationId ? <small>Reference: {apiError.correlationId}</small> : null}
  </div>;
}
