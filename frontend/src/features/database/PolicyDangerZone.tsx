import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useNavigate } from "react-router";

import { deleteDatabasePolicy, getDatabasePolicyDeletionImpact } from "../../api/client";
import { DatabaseError, DatabaseSkeleton } from "./DatabaseState";
import { MutationFeedback } from "./MutationFeedback";
import { isConflict } from "./mutationErrors";

export function PolicyDangerZone({ policyId }: { policyId: number }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [confirmation, setConfirmation] = useState("");
  const key = useRef(crypto.randomUUID());
  const result = useQuery({ queryKey: ["database", "policy", policyId, "deletion-impact"], queryFn: ({ signal }) => getDatabasePolicyDeletionImpact(policyId, signal) });
  const mutation = useMutation({
    mutationFn: () => deleteDatabasePolicy(policyId, { expected_version: result.data!.data.version, confirmation }, key.current),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["database", "policies"] }),
        queryClient.invalidateQueries({ queryKey: ["database", "policy", policyId] }),
        queryClient.invalidateQueries({ queryKey: ["dashboard"] }),
      ]);
      void navigate("/database/policies", { replace: true });
    },
  });
  if (result.isPending) return <DatabaseSkeleton rows={4} />;
  if (result.isError || !result.data) return <DatabaseError error={result.error} retry={() => void result.refetch()} />;
  const impact = result.data.data;
  const counts = [
    ["Vehicles", impact.vehicles], ["Drivers", impact.drivers], ["Coverages", impact.coverages],
    ["Additional interests", impact.additional_interests], ["History entries", impact.history_entries],
    ["Endorsements", impact.endorsements], ["Relationships", impact.relationships],
    ["Premium snapshots", impact.premium_snapshots], ["Documents", impact.documents],
    ["Extraction runs", impact.extraction_runs], ["COI email operations", impact.coi_email_operations],
    ["Inbound replacements", impact.inbound_replacements],
  ] as const;
  return <section className="danger-zone"><h3>Delete policy permanently</h3><p>This removes the policy and its related records. This action cannot be undone.</p><dl>{counts.map(([label, count]) => <div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}</dl><p>{impact.customer_cleanup_reason}</p><MutationFeedback error={mutation.error} />{isConflict(mutation.error) ? <button type="button" className="inline-retry" onClick={() => { key.current = crypto.randomUUID(); mutation.reset(); void result.refetch(); }}>Reload deletion impact</button> : null}<label><span>Type <strong>{impact.policy_number}</strong> to confirm</span><input value={confirmation} onChange={(event) => setConfirmation(event.target.value)} autoComplete="off" /></label><button type="button" className="danger-button" disabled={confirmation !== impact.policy_number || mutation.isPending} onClick={() => mutation.mutate()}>{mutation.isPending ? "Deleting…" : "Delete policy"}</button></section>;
}
