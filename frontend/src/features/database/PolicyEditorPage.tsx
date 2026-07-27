import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ApiError, getDatabaseEditorOptions, getDatabasePolicy } from "../../api/client";
import { DatabaseError, DatabaseSkeleton, Status } from "./DatabaseState";
import { PolicyCollectionEditor } from "./PolicyCollectionEditor";
import { PolicyDangerZone } from "./PolicyDangerZone";
import { PolicyDetailsEditor } from "./PolicyDetailsEditor";
import { PolicyHistory } from "./PolicyHistory";
import { MutationFeedback } from "./MutationFeedback";

const sections = ["details", "coverages", "vehicles", "drivers", "interests", "history", "delete"] as const;
type Section = typeof sections[number];

export function PolicyEditorPage({ canDelete }: { canDelete: boolean }) {
  const { policyId = "" } = useParams();
  const id = Number(policyId);
  const client = useQueryClient();
  const [search, setSearch] = useSearchParams();
  const requested = search.get("section");
  const section: Section = sections.includes(requested as Section) && (requested !== "delete" || canDelete) ? requested as Section : "details";
  const [dirty, setDirty] = useState(false);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const policyResult = useQuery({ queryKey: ["database", "policy", id], queryFn: ({ signal }) => getDatabasePolicy(id, signal), enabled: Number.isInteger(id) && id > 0 });
  const optionsResult = useQuery({ queryKey: ["database", "editor-options"], queryFn: ({ signal }) => getDatabaseEditorOptions(signal), enabled: Number.isInteger(id) && id > 0 });

  useEffect(() => {
    function guard(event: BeforeUnloadEvent) { if (dirty) event.preventDefault(); }
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [dirty]);

  if (!Number.isInteger(id) || id < 1) return <div className="database-error" role="alert"><strong>The policy link is invalid.</strong><Link to="/database/policies">Return to policies</Link></div>;
  if (policyResult.isPending || optionsResult.isPending) return <DatabaseSkeleton rows={9} />;
  if (policyResult.error instanceof ApiError && policyResult.error.status === 404) return <div className="database-empty"><strong>This policy no longer exists.</strong><Link to="/database/policies">Return to policies</Link></div>;
  if (policyResult.isError || !policyResult.data) return <DatabaseError error={policyResult.error} retry={() => void policyResult.refetch()} />;
  if (optionsResult.isError || !optionsResult.data) return <DatabaseError error={optionsResult.error} retry={() => void optionsResult.refetch()} />;
  const policy = policyResult.data.data;
  function move(next: Section) {
    if (dirty && !window.confirm("Discard the unsaved changes in this section?")) return;
    setDirty(false);
    setSuccessMessage(null);
    setSearch(next === "details" ? {} : { section: next });
  }
  async function saved(updated: typeof policy, message: string) {
    setSuccessMessage(message);
    client.setQueryData(["database", "policy", id], { data: updated });
    await Promise.all([
      client.invalidateQueries({ queryKey: ["database", "policies"] }),
      client.invalidateQueries({ queryKey: ["database", "policy", id, "history"] }),
      client.invalidateQueries({ queryKey: ["dashboard"] }),
    ]);
  }
  function dirtyChange(next: boolean) { setDirty(next); if (next) setSuccessMessage(null); }
  async function reloadVersion() { const response = await policyResult.refetch(); return response.data?.data.version ?? policy.version; }
  return <article className="database-detail policy-editor-page" onClickCapture={(event) => {
    if (!dirty || !(event.target instanceof Element) || !event.target.closest("a")) return;
    if (!window.confirm("Discard the unsaved changes in this section?")) event.preventDefault();
  }}>
    <header className="database-detail-header"><div><Link to={`/database/policies/${policy.id}`}>← Back to policy</Link><h2>Edit {policy.policy_number || "policy"}</h2><p>{policy.insured_name}</p></div><Status value={policy.status} /></header>
    <nav className="editor-tabs" aria-label="Policy editor sections">{sections.filter((item) => item !== "delete" || canDelete).map((item) => <button type="button" key={item} className={section === item ? "active" : ""} aria-current={section === item ? "page" : undefined} onClick={() => move(item)}>{item === "interests" ? "Additional interests" : item}</button>)}</nav>
    {successMessage ? <div className="editor-save-status"><MutationFeedback message={successMessage} /></div> : null}
    <div className="editor-section" key={`${section}-${policy.version}`}>
      {section === "details" ? <PolicyDetailsEditor policy={policy} onDirty={dirtyChange} onSaved={(updated, message) => void saved(updated, message)} reloadVersion={reloadVersion} /> : null}
      {section === "history" ? <PolicyHistory policyId={policy.id} /> : null}
      {section === "delete" && canDelete ? <PolicyDangerZone policyId={policy.id} /> : null}
      {(["coverages", "vehicles", "drivers", "interests"] as Section[]).includes(section) ? <PolicyCollectionEditor kind={section as "coverages" | "vehicles" | "drivers" | "interests"} policy={policy} options={optionsResult.data.data} onDirty={dirtyChange} onSaved={(updated, message) => void saved(updated, message)} reloadVersion={reloadVersion} /> : null}
    </div>
  </article>;
}
