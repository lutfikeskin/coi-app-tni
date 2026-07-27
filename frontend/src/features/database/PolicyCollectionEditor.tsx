import { useMutation } from "@tanstack/react-query";
import { FormEvent, useMemo, useRef, useState } from "react";

import {
  updateDatabasePolicyCoverages,
  updateDatabasePolicyDrivers,
  updateDatabasePolicyInterests,
  updateDatabasePolicyVehicles,
} from "../../api/client";
import type { DatabaseEditorOptionsData, PolicyDetailData } from "../../api/schema.generated";
import { ROW_ID_KEY, rowKey, stripRowIds, withRowId, withRowIds } from "../../lib/rowIds";
import { MutationFeedback } from "./MutationFeedback";
import { isConflict } from "./mutationErrors";

type Kind = "coverages" | "vehicles" | "drivers" | "interests";
type Row = Record<string, string | boolean>;

const fieldSets: Record<Kind, Array<{ name: string; label: string; type?: string }>> = {
  vehicles: [
    { name: "year", label: "Year", type: "number" }, { name: "make", label: "Make" },
    { name: "model", label: "Model" }, { name: "vin", label: "VIN" },
    { name: "gvw", label: "GVW", type: "number" }, { name: "type", label: "Vehicle type" },
    { name: "chassis", label: "Chassis" }, { name: "body", label: "Body" },
  ],
  drivers: [
    { name: "full_name", label: "Full name" }, { name: "license_number", label: "License number" },
    { name: "is_excluded", label: "Excluded", type: "checkbox" },
  ],
  coverages: [
    { name: "coverage_code", label: "Coverage" }, { name: "vehicle_vin", label: "Vehicle VIN" },
    { name: "per_person", label: "Per person", type: "number" }, { name: "per_accident", label: "Per accident", type: "number" },
    { name: "per_occurrence", label: "Per occurrence", type: "number" }, { name: "combined_single_limit", label: "Combined single limit", type: "number" },
    { name: "aggregate", label: "Aggregate", type: "number" }, { name: "deductible", label: "Deductible", type: "number" },
    { name: "limit_descriptor", label: "Limit description" },
  ],
  interests: [
    { name: "name", label: "Name" }, { name: "address", label: "Address" },
    { name: "interest_type", label: "Interest type" },
  ],
};

function initialRows(policy: PolicyDetailData, kind: Kind): Row[] {
  if (kind === "vehicles") {
    return withRowIds(policy.vehicles.map((row) => ({
      year: String(row.year ?? ""), gvw: String(row.gvw ?? ""), type: row.vehicle_type ?? "",
      vin: row.vin ?? "", make: row.make ?? "", model: row.model ?? "", chassis: row.chassis ?? "", body: row.body ?? "",
    })));
  }
  if (kind === "drivers") {
    return withRowIds(policy.drivers.map((row) => ({
      full_name: row.full_name, license_number: row.license_number ?? "", is_excluded: row.is_excluded,
    })));
  }
  if (kind === "interests") {
    return withRowIds(policy.additional_interests.map((row) => ({
      name: row.name, address: row.address ?? "", interest_type: row.interest_type ?? "",
    })));
  }
  return withRowIds(policy.coverages.map((row) => ({
    coverage_code: row.code ?? "", vehicle_vin: row.vehicle_vin ?? "",
    per_person: String(row.per_person ?? ""), per_accident: String(row.per_accident ?? ""),
    per_occurrence: String(row.per_occurrence ?? ""), combined_single_limit: String(row.combined_single_limit ?? ""),
    aggregate: String(row.aggregate ?? ""), deductible: String(row.deductible ?? ""),
    limit_descriptor: row.descriptor ?? "",
  })));
}

function emptyRow(kind: Kind): Row {
  return withRowId(Object.fromEntries(fieldSets[kind].map((field) => [field.name, field.type === "checkbox" ? false : ""])));
}

function payloadRows(rows: Row[]): Array<Record<string, string | boolean>> {
  return stripRowIds(rows as Array<Row & { [ROW_ID_KEY]?: string }>);
}

export function PolicyCollectionEditor({ kind, policy, options, onDirty, onSaved, reloadVersion }: {
  kind: Kind;
  policy: PolicyDetailData;
  options: DatabaseEditorOptionsData;
  onDirty: (dirty: boolean) => void;
  onSaved: (policy: PolicyDetailData, message: string) => void;
  reloadVersion: () => Promise<number>;
}) {
  const baseline = useMemo(() => initialRows(policy, kind), [policy, kind]);
  const baselineJson = JSON.stringify(payloadRows(baseline));
  const [rows, setRows] = useState<Row[]>(baseline);
  const [expectedVersion, setExpectedVersion] = useState(policy.version);
  const [reviewing, setReviewing] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const key = useRef(crypto.randomUUID());
  const changed = JSON.stringify(payloadRows(rows)) !== baselineJson;
  const labels: Record<Kind, string> = { coverages: "coverage", vehicles: "vehicle", drivers: "driver", interests: "additional interest" };
  const mutation = useMutation({
    mutationFn: () => {
      const payload = { expected_version: expectedVersion, items: payloadRows(rows) };
      if (kind === "vehicles") return updateDatabasePolicyVehicles(policy.id, payload, key.current);
      if (kind === "drivers") return updateDatabasePolicyDrivers(policy.id, payload, key.current);
      if (kind === "coverages") return updateDatabasePolicyCoverages(policy.id, payload, key.current);
      return updateDatabasePolicyInterests(policy.id, payload, key.current);
    },
    onSuccess: (response) => {
      setReviewing(false);
      setMessage(response.data.message);
      key.current = crypto.randomUUID();
      onDirty(false);
      onSaved(response.data.policy, response.data.message);
    },
  });

  function commit(next: Row[]) { setRows(next); setMessage(null); onDirty(JSON.stringify(payloadRows(next)) !== baselineJson); }
  function update(index: number, name: string, value: string | boolean) { commit(rows.map((row, rowIndex) => rowIndex === index ? { ...row, [name]: value } : row)); }
  async function adoptCurrentVersion() { setExpectedVersion(await reloadVersion()); key.current = crypto.randomUUID(); mutation.reset(); }
  function review(event: FormEvent) { event.preventDefault(); mutation.reset(); setMessage(null); setReviewing(true); }

  return <form className="policy-editor collection-editor" onSubmit={review}>
    <MutationFeedback error={mutation.error} message={message} />
    {isConflict(mutation.error) ? <button className="inline-retry" type="button" onClick={() => void adoptCurrentVersion()}>Keep this draft and use the latest version</button> : null}
    {!reviewing ? <>
      <div className="collection-toolbar"><p>{rows.length} of 50 {labels[kind]} rows</p><button type="button" className="secondary" disabled={rows.length >= 50} onClick={() => commit([...rows, emptyRow(kind)])}>Add {labels[kind]}</button></div>
      {rows.length ? <div className="collection-rows">{rows.map((row, index) => <fieldset key={rowKey(row, String(index))}><legend>{labels[kind]} {index + 1}</legend><div className="editor-grid">{fieldSets[kind].map((field) => <label key={field.name}><span>{field.label}</span>{field.type === "checkbox" ? <input type="checkbox" checked={Boolean(row[field.name])} onChange={(event) => update(index, field.name, event.target.checked)} /> : field.name === "coverage_code" ? <select value={String(row[field.name] ?? "")} onChange={(event) => update(index, field.name, event.target.value)}><option value="">Select coverage</option>{options.coverage_codes.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select> : field.name === "vehicle_vin" ? <select value={String(row[field.name] ?? "")} onChange={(event) => update(index, field.name, event.target.value)}><option value="">All vehicles</option>{policy.vehicles.filter((vehicle) => vehicle.vin).map((vehicle) => <option key={vehicle.vin!} value={vehicle.vin!}>{vehicle.vin}</option>)}</select> : field.name === "interest_type" ? <select value={String(row[field.name] ?? "")} onChange={(event) => update(index, field.name, event.target.value)}><option value="">Select type</option>{options.interest_types.map((option) => <option key={option} value={option}>{option}</option>)}</select> : <input type={field.type ?? "text"} value={String(row[field.name] ?? "")} onChange={(event) => update(index, field.name, event.target.value)} />}</label>)}</div><button type="button" className="remove-row" onClick={() => commit(rows.filter((_, rowIndex) => rowIndex !== index))}>Remove {labels[kind]} {index + 1}</button></fieldset>)}</div> : <div className="database-empty"><strong>No {labels[kind]} rows recorded.</strong><p>Add a row when the source policy contains this information.</p></div>}
      <div className="editor-actions"><button type="submit" disabled={!changed}>Review changes</button><button type="button" className="secondary" onClick={() => commit(baseline)}>Reset</button></div>
    </> : <div className="change-review"><h3>Review {labels[kind]} changes</h3><p>This will replace {baseline.length} existing rows with {rows.length} rows.</p><div className="editor-actions"><button type="button" disabled={mutation.isPending} onClick={() => mutation.mutate()}>{mutation.isPending ? "Saving…" : "Confirm and save"}</button><button type="button" className="secondary" onClick={() => setReviewing(false)}>Back to edit</button></div></div>}
  </form>;
}
