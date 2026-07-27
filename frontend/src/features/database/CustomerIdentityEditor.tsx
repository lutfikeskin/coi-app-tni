import { useMutation } from "@tanstack/react-query";
import { FormEvent, useRef, useState } from "react";

import { addDatabaseCustomerEntity, updateDatabaseCustomerName } from "../../api/client";
import type { CustomerDetailData } from "../../api/schema.generated";
import { MutationFeedback } from "./MutationFeedback";
import { isConflict } from "./mutationErrors";

export function CustomerIdentityEditor({ customer, onSaved, reloadVersion }: {
  customer: CustomerDetailData;
  onSaved: (customer: CustomerDetailData) => void;
  reloadVersion: () => Promise<number>;
}) {
  const [expectedVersion, setExpectedVersion] = useState(customer.version);
  const [fullName, setFullName] = useState(customer.full_name);
  const [entityName, setEntityName] = useState("");
  const [entityType, setEntityType] = useState("business");
  const [message, setMessage] = useState<string | null>(null);
  const nameKey = useRef(crypto.randomUUID());
  const entityKey = useRef(crypto.randomUUID());
  const nameMutation = useMutation({
    mutationFn: () => updateDatabaseCustomerName(customer.id, { expected_version: expectedVersion, full_name: fullName }, nameKey.current),
    onSuccess: (response) => { setExpectedVersion(response.data.customer.version); setFullName(response.data.customer.full_name); setMessage(response.data.message); nameKey.current = crypto.randomUUID(); onSaved(response.data.customer); },
  });
  const entityMutation = useMutation({
    mutationFn: () => addDatabaseCustomerEntity(customer.id, { expected_version: expectedVersion, entity_name: entityName, entity_type: entityType }, entityKey.current),
    onSuccess: (response) => { setExpectedVersion(response.data.customer.version); setEntityName(""); setMessage(response.data.message); entityKey.current = crypto.randomUUID(); onSaved(response.data.customer); },
  });
  const error = nameMutation.error ?? entityMutation.error;
  async function adopt() { setExpectedVersion(await reloadVersion()); nameKey.current = crypto.randomUUID(); entityKey.current = crypto.randomUUID(); nameMutation.reset(); entityMutation.reset(); }
  function saveName(event: FormEvent) { event.preventDefault(); setMessage(null); nameMutation.mutate(); }
  function saveEntity(event: FormEvent) { event.preventDefault(); setMessage(null); entityMutation.mutate(); }
  return <section className="detail-section identity-editor"><h3>Manage customer identity</h3><p>Names and legal entities are versioned separately from policy data.</p><MutationFeedback error={error} message={message} />{isConflict(error) ? <button className="inline-retry" type="button" onClick={() => void adopt()}>Keep these entries and use the latest version</button> : null}<div className="identity-editor-grid"><form onSubmit={saveName}><h4>Personal name</h4><label><span>Full name</span><input value={fullName} onChange={(event) => setFullName(event.target.value)} required /></label><button type="submit" disabled={!fullName.trim() || fullName === customer.full_name || nameMutation.isPending}>{nameMutation.isPending ? "Saving…" : "Save personal name"}</button></form><form onSubmit={saveEntity}><h4>Add alternate entity</h4><label><span>Entity name</span><input value={entityName} onChange={(event) => setEntityName(event.target.value)} required /></label><label><span>Entity type</span><select value={entityType} onChange={(event) => setEntityType(event.target.value)}><option value="business">Business</option><option value="dba">DBA</option><option value="organization">Organization</option></select></label><button type="submit" disabled={!entityName.trim() || entityMutation.isPending}>{entityMutation.isPending ? "Adding…" : "Add entity"}</button></form></div></section>;
}
