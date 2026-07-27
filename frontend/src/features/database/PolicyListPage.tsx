import { useQuery } from "@tanstack/react-query";
import { FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { getDatabasePolicies } from "../../api/client";
import { DatabaseError, DatabaseSkeleton, Status } from "./DatabaseState";
import { formatDate } from "./formatting";
import { Pagination } from "./Pagination";

export function PolicyListPage() {
  const [parameters] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const query = parameters.get("query") ?? "";
  const status = parameters.get("status") ?? "";
  const sort = parameters.get("sort") ?? "updated_desc";
  const page = Math.max(1, Number(parameters.get("page") ?? 1) || 1);
  const result = useQuery({
    queryKey: ["database", "policies", query, status, sort, page],
    queryFn: ({ signal }) => getDatabasePolicies({ query, status, sort, page }, signal),
    placeholderData: (previous) => previous,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const next = new URLSearchParams();
    for (const key of ["query", "status", "sort"]) {
      const value = String(data.get(key) ?? "");
      if (value && !(key === "sort" && value === "updated_desc")) next.set(key, value);
    }
    navigate({ search: next.toString() });
  }

  return <section className="database-workspace" aria-labelledby="policy-results-title">
    <form className="database-filterbar" role="search" onSubmit={submit}>
      <label><span>Search policies</span><input name="query" type="search" defaultValue={query} placeholder="Policy, insured, carrier, VIN, or interest" /></label>
      <label><span>Status</span><select name="status" defaultValue={status}><option value="">All statuses</option><option value="active">Active</option><option value="future">Future</option><option value="expired">Expired</option><option value="canceled">Canceled</option><option value="non_renewed">Non-renewed</option><option value="replaced">Replaced</option></select></label>
      <label><span>Sort</span><select name="sort" defaultValue={sort}><option value="updated_desc">Recently updated</option><option value="policy_number_asc">Policy number</option><option value="insured_name_asc">Insured name</option><option value="expiration_asc">Expiration date</option></select></label>
      <button type="submit">Apply</button>
    </form>
    <header className="database-section-header"><div><h2 id="policy-results-title">Policies</h2><p aria-live="polite">{result.data ? `${result.data.data.total_items} matching records` : "Loading matching records"}</p></div><a href="/database/policies">Open classic view</a></header>
    {result.isPending ? <DatabaseSkeleton /> : null}
    {result.isError && !result.data ? <DatabaseError error={result.error} retry={() => void result.refetch()} /> : null}
    {result.data ? <>
      {result.isFetching ? <p className="database-refreshing" role="status">Updating results…</p> : null}
      {result.data.data.items.length ? <div className="database-table-wrap"><table className="database-table"><caption className="sr-only">Matching policies</caption><thead><tr><th>Policy</th><th>Insured</th><th>Carrier</th><th>Type</th><th>Expiration</th><th>Status</th></tr></thead><tbody>{result.data.data.items.map((item) => <tr key={item.id}><td data-label="Policy"><Link to={`/database/policies/${item.id}`} state={{ back: `${location.pathname}${location.search}` }}>{item.policy_number || "No policy number"}</Link></td><td data-label="Insured">{item.insured_name}</td><td data-label="Carrier">{item.carrier_name ?? "—"}</td><td data-label="Type">{item.policy_type ?? "—"}</td><td data-label="Expiration">{formatDate(item.expiration_date)}</td><td data-label="Status"><Status value={item.status} /></td></tr>)}</tbody></table></div> : <div className="database-empty"><strong>No policies match these filters.</strong><p>Clear the search or choose another status to broaden the result.</p></div>}
      <Pagination page={result.data.data.page} totalPages={result.data.data.total_pages} totalItems={result.data.data.total_items} parameters={parameters} />
    </> : null}
  </section>;
}
