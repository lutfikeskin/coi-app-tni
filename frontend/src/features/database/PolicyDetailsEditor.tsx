import { useMutation } from "@tanstack/react-query";
import { FormEvent, useMemo, useRef, useState } from "react";

import { updateDatabasePolicy } from "../../api/client";
import type { PolicyDetailData, PolicyScalarMutationRequest } from "../../api/schema.generated";
import { MutationFeedback } from "./MutationFeedback";
import { isConflict } from "./mutationErrors";

const fields = [
  ["insured_name", "Insured name"], ["business_name", "Business name"],
  ["carrier_name", "Carrier"], ["underwriter_name", "Underwriter"],
  ["naic_number", "NAIC"], ["effective_date", "Effective date"],
  ["expiration_date", "Expiration date"], ["premium", "Premium"],
  ["financial_responsibility_name", "Financial responsibility"],
  ["insured_address", "Address"], ["insured_city", "City"],
  ["insured_state_code", "State"], ["insured_zip", "ZIP"],
] as const;

type FieldName = typeof fields[number][0];
type Draft = Record<FieldName, string>;

function initialDraft(policy: PolicyDetailData): Draft {
  return Object.fromEntries(fields.map(([name]) => [name, String(policy[name] ?? "")])) as Draft;
}

export function PolicyDetailsEditor({ policy, onDirty, onSaved, reloadVersion }: {
  policy: PolicyDetailData;
  onDirty: (dirty: boolean) => void;
  onSaved: (policy: PolicyDetailData, message: string) => void;
  reloadVersion: () => Promise<number>;
}) {
  const baseline = useMemo(() => initialDraft(policy), [policy]);
  const [draft, setDraft] = useState<Draft>(baseline);
  const [expectedVersion, setExpectedVersion] = useState(policy.version);
  const [reviewing, setReviewing] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const key = useRef(crypto.randomUUID());
  const changed = fields.filter(([name]) => draft[name] !== baseline[name]);
  const mutation = useMutation({
    mutationFn: () => updateDatabasePolicy(policy.id, {
      expected_version: expectedVersion,
      ...draft,
    } as PolicyScalarMutationRequest, key.current),
    onSuccess: (response) => {
      setMessage(response.data.message);
      setReviewing(false);
      key.current = crypto.randomUUID();
      onDirty(false);
      onSaved(response.data.policy, response.data.message);
    },
  });

  function change(name: FieldName, value: string) {
    const next = { ...draft, [name]: value };
    setDraft(next);
    setMessage(null);
    onDirty(fields.some(([field]) => next[field] !== baseline[field]));
  }

  function review(event: FormEvent) {
    event.preventDefault();
    mutation.reset();
    setMessage(null);
    setReviewing(true);
  }

  async function adoptCurrentVersion() {
    setExpectedVersion(await reloadVersion());
    key.current = crypto.randomUUID();
    mutation.reset();
  }

  return <form className="policy-editor" onSubmit={review}>
    <MutationFeedback error={mutation.error} message={message} />
    {isConflict(mutation.error) ? <button className="inline-retry" type="button" onClick={() => void adoptCurrentVersion()}>Keep this draft and use the latest version</button> : null}
    {!reviewing ? <>
      <div className="editor-grid">{fields.map(([name, label]) => <label key={name}><span>{label}</span><input name={name} type={name.includes("date") ? "date" : "text"} value={draft[name]} onChange={(event) => change(name, event.target.value)} /></label>)}</div>
      <div className="editor-actions"><button type="submit" disabled={!changed.length}>Review changes</button><button type="button" className="secondary" onClick={() => { setDraft(baseline); onDirty(false); mutation.reset(); }}>Reset</button></div>
    </> : <div className="change-review">
      <h3>Review policy detail changes</h3>
      {changed.length ? <ul>{changed.map(([name, label]) => <li key={name}><strong>{label}</strong><span>{baseline[name] || "Empty"}</span><span aria-hidden="true">→</span><span>{draft[name] || "Empty"}</span></li>)}</ul> : <p>No material changes were detected.</p>}
      <div className="editor-actions"><button type="button" onClick={() => mutation.mutate()} disabled={mutation.isPending || !changed.length}>{mutation.isPending ? "Saving…" : "Confirm and save"}</button><button type="button" className="secondary" onClick={() => setReviewing(false)}>Back to edit</button></div>
    </div>}
  </form>;
}
