import { useQuery } from "@tanstack/react-query";
import { FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { getDatabaseCustomers } from "../../api/client";
import { DatabaseError, DatabaseSkeleton } from "./DatabaseState";
import { Pagination } from "./Pagination";

export function CustomerListPage() {
  const [parameters] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const query = parameters.get("query") ?? "";
  const filter = parameters.get("filter") ?? "active";
  const page = Math.max(1, Number(parameters.get("page") ?? 1) || 1);
  const result = useQuery({
    queryKey: ["database", "customers", query, filter, page],
    queryFn: ({ signal }) => getDatabaseCustomers({ query, filter, page }, signal),
    placeholderData: (previous) => previous,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const next = new URLSearchParams();
    const nextQuery = String(data.get("query") ?? "");
    const nextFilter = String(data.get("filter") ?? "active");
    if (nextQuery) next.set("query", nextQuery);
    if (nextFilter !== "active") next.set("filter", nextFilter);
    navigate({ search: next.toString() });
  }

  return <section className="database-workspace" aria-labelledby="customer-results-title">
    <form className="database-filterbar customer-filters" role="search" onSubmit={submit}>
      <label><span>Search customers</span><input name="query" type="search" defaultValue={query} placeholder="Name, email, phone, or entity" /></label>
      <label><span>Directory</span><select name="filter" defaultValue={filter}><option value="active">Active customers</option><option value="all">All customers</option><option value="orphans">Orphans only</option></select></label>
      <button type="submit">Apply</button>
    </form>
    <header className="database-section-header"><div><h2 id="customer-results-title">Customers</h2><p aria-live="polite">{result.data ? `${result.data.data.total_items} matching records` : "Loading matching records"}</p></div><a href="/database/customers">Open classic view</a></header>
    {result.isPending ? <DatabaseSkeleton /> : null}
    {result.isError && !result.data ? <DatabaseError error={result.error} retry={() => void result.refetch()} /> : null}
    {result.data ? <>
      {result.isFetching ? <p className="database-refreshing" role="status">Updating results…</p> : null}
      {result.data.data.items.length ? <div className="database-table-wrap"><table className="database-table"><caption className="sr-only">Matching customers</caption><thead><tr><th>Customer</th><th>Contact</th><th>Account</th><th>Policies</th><th>Active</th><th>State</th></tr></thead><tbody>{result.data.data.items.map((item) => <tr key={item.id}><td data-label="Customer"><Link to={`/database/customers/${item.id}`} state={{ back: `${location.pathname}${location.search}` }}>{item.full_name || "Name required"}</Link>{item.alternate_names.length ? <small>{item.alternate_names.join(" · ")}</small> : null}</td><td data-label="Contact">{item.primary_email ?? item.primary_phone ?? "—"}</td><td data-label="Account">{item.account_name ?? item.party_name ?? "—"}</td><td data-label="Policies">{item.policy_count}</td><td data-label="Active">{item.active_policy_count}</td><td data-label="State">{item.is_orphan ? <span className="database-status status-orphan">Orphan</span> : item.needs_real_name_entry ? <span className="database-status status-review">Needs name</span> : <span className="database-status status-active">Linked</span>}</td></tr>)}</tbody></table></div> : <div className="database-empty"><strong>No customers match this directory view.</strong><p>Try another filter or clear the search.</p></div>}
      <Pagination page={result.data.data.page} totalPages={result.data.data.total_pages} totalItems={result.data.data.total_items} parameters={parameters} />
    </> : null}
  </section>;
}
