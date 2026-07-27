import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { getDatabasePolicyHistory } from "../../api/client";
import { DatabaseError, DatabaseSkeleton } from "./DatabaseState";

function value(value: unknown) {
  if (value === null || value === undefined || value === "") return "Empty";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function label(value: string) {
  return value.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function PolicyHistory({ policyId }: { policyId: number }) {
  const [page, setPage] = useState(1);
  const result = useQuery({ queryKey: ["database", "policy", policyId, "history", page], queryFn: ({ signal }) => getDatabasePolicyHistory(policyId, page, signal) });
  if (result.isPending) return <DatabaseSkeleton rows={5} />;
  if (result.isError || !result.data) return <DatabaseError error={result.error} retry={() => void result.refetch()} />;
  const history = result.data.data;
  if (!history.items.length) return <div className="database-empty"><strong>No policy history recorded.</strong><p>Saved changes will appear here with their source and version.</p></div>;
  return <div className="history-panel"><ol className="history-list">{history.items.map((entry) => <li key={entry.id}><div><strong>{label(entry.display_kind)}</strong><time dateTime={entry.timestamp}>{new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(entry.timestamp))}</time></div><p>Version {entry.policy_version}{entry.source ? ` · ${label(entry.source)}` : ""}</p>{entry.changes.length ? <ul>{entry.changes.map((change, index) => <li key={`${entry.id}-${change.field}-${index}`}><strong>{label(change.field)}</strong><span>{value(change.old_value)} → {value(change.new_value)}</span></li>)}</ul> : <small>No field-level change details were recorded.</small>}</li>)}</ol><nav className="history-pagination" aria-label="Policy history pages"><button type="button" disabled={!history.has_previous} onClick={() => setPage((current) => current - 1)}>Previous</button><span>Page {history.page} of {history.total_pages}</span><button type="button" disabled={!history.has_next} onClick={() => setPage((current) => current + 1)}>Next</button></nav></div>;
}
