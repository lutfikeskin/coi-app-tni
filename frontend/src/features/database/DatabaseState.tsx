import { ApiError } from "../../api/client";

export function DatabaseSkeleton({ rows = 6 }: { rows?: number }) {
  return <div className="database-skeleton" aria-busy="true" aria-label="Loading records">
    {Array.from({ length: rows }, (_, index) => <span key={index} />)}
  </div>;
}

export function DatabaseError({ error, retry }: { error: unknown; retry: () => void }) {
  return <div className="database-error" role="alert">
    <strong>The records could not be loaded.</strong>
    <p>Try again without losing your current filters.</p>
    {error instanceof ApiError ? <small>Reference: {error.correlationId}</small> : null}
    <button type="button" onClick={retry}>Try again</button>
  </div>;
}

export function Status({ value }: { value: string }) {
  return <span className={`database-status status-${value.replaceAll("_", "-")}`}>{value.replaceAll("_", " ")}</span>;
}
