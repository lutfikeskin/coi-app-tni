import { useState, type FormEvent, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";

import { getDashboardPolicyLookup } from "../../api/client";
import { DashboardSection, SectionSkeleton } from "./DashboardSection";

export function PolicyLookup({
  databaseBase = "/database/policies",
  createCoiBase = "/coi/create",
}: {
  databaseBase?: string;
  createCoiBase?: string;
}) {
  const [parameters, setParameters] = useSearchParams();
  const query = parameters.get("query")?.trim() ?? "";
  const [selection, setSelection] = useState<{ id: number | null; query: string }>({ id: null, query: "" });
  const [navigation, setNavigation] = useState<{ index: number; query: string }>({ index: -1, query: "" });
  const lookup = useQuery({
    queryKey: ["dashboard", "policy-lookup", query],
    queryFn: ({ signal }) => getDashboardPolicyLookup(query, signal),
    enabled: query.length > 0,
  });
  const items = lookup.data?.data.items ?? [];
  const selectedId = selection.query === query ? selection.id : null;
  const activeIndex = navigation.query === query ? navigation.index : -1;
  const selected = items.find((item) => item.id === selectedId) ?? null;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = String(new FormData(event.currentTarget).get("query") ?? "").trim();
    setParameters(next ? { query: next } : {});
  }

  function handleLookupKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (items.length === 0) {
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      const start = activeIndex < 0 ? (direction > 0 ? -1 : 0) : activeIndex;
      setNavigation({ index: (start + direction + items.length) % items.length, query });
    } else if (event.key === "Enter" && activeIndex >= 0) {
      event.preventDefault();
      setSelection({ id: items[activeIndex].id, query });
    }
  }

  return (
    <DashboardSection title="Quick policy lookup" error={lookup.error} onRetry={() => void lookup.refetch()}>
      <form className="dashboard-lookup-form" role="search" onSubmit={submit}>
        <label htmlFor="dashboard-policy-lookup">Search policy number, insured, VIN, or additional interest</label>
        <div><input key={query} id="dashboard-policy-lookup" name="query" type="search" defaultValue={query} autoComplete="off" role="combobox" aria-autocomplete="list" aria-controls="dashboard-lookup-options" aria-activedescendant={activeIndex >= 0 ? `dashboard-lookup-option-${items[activeIndex].id}` : undefined} aria-expanded={items.length > 0} onKeyDown={handleLookupKeyDown} /><button type="submit">Search</button></div>
      </form>
      <div id="dashboard-lookup-results" className="lookup-results" aria-live="polite">
        {lookup.isPending && query ? <SectionSkeleton rows={3} /> : null}
        {!query ? <p className="dashboard-empty">Search to open policy details or start a COI.</p> : null}
        {query && lookup.isSuccess && items.length === 0 ? <p className="dashboard-empty">No policies match “{query}”.</p> : null}
        {items.length ? <><p className="lookup-count">Showing {items.length} of {lookup.data?.data.total_items ?? items.length} matches</p><ul id="dashboard-lookup-options" role="listbox" aria-label="Policy matches">{items.map((item, index) => <li key={item.id}>
          <button id={`dashboard-lookup-option-${item.id}`} type="button" role="option" aria-selected={selectedId === item.id} className={selectedId === item.id || activeIndex === index ? "is-selected" : ""} onMouseEnter={() => setNavigation({ index, query })} onClick={() => setSelection({ id: item.id, query })}>
            <strong>{item.policy_number || "No policy number"}</strong><span>{item.insured_name} · {item.carrier_name ?? "Carrier not recorded"}</span>
          </button>
        </li>)}</ul></> : null}
      </div>
      <div className="lookup-actions">
        <a className={selected ? "secondary-action" : "secondary-action is-disabled"} aria-disabled={!selected} href={selected ? `${databaseBase}/${selected.id}${databaseBase.startsWith("/app/") ? "" : "?back=/app/dashboard"}` : undefined}>Edit policy</a>
        <a className={selected ? "primary-action" : "primary-action is-disabled"} aria-disabled={!selected} href={selected ? `${createCoiBase}?policy_id=${selected.id}` : undefined}>Open Create COI</a>
      </div>
    </DashboardSection>
  );
}
