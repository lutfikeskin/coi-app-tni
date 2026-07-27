import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useParams } from "react-router";

import { ApiError, getDatabaseCustomer } from "../../api/client";
import { DatabaseError, DatabaseSkeleton, Status } from "./DatabaseState";
import { formatDate } from "./formatting";
import { CustomerIdentityEditor } from "./CustomerIdentityEditor";

export function CustomerDetailPage({ canWrite = false }: { canWrite?: boolean }) {
  const { customerId = "" } = useParams();
  const id = Number(customerId);
  const location = useLocation();
  const client = useQueryClient();
  const back = typeof location.state === "object" && location.state && "back" in location.state ? String(location.state.back) : "/database/customers";
  const result = useQuery({ queryKey: ["database", "customer", id], queryFn: ({ signal }) => getDatabaseCustomer(id, signal), enabled: Number.isInteger(id) && id > 0 });
  if (!Number.isInteger(id) || id < 1) return <div className="database-error" role="alert"><strong>The customer link is invalid.</strong><Link to="/database/customers">Return to customers</Link></div>;
  if (result.isPending) return <DatabaseSkeleton rows={8} />;
  if (result.error instanceof ApiError && result.error.status === 404) return <div className="database-empty"><strong>This customer no longer exists.</strong><Link to="/database/customers">Return to customers</Link></div>;
  if (result.isError || !result.data) return <DatabaseError error={result.error} retry={() => void result.refetch()} />;
  const customer = result.data.data;
  return <article className="database-detail">
    <header className="database-detail-header"><div><Link to={back}>← Back to customers</Link><h2>{customer.full_name || "Name required"}</h2><p>{customer.primary_email ?? customer.primary_phone ?? "No contact details recorded"}</p></div><div className="database-actions">{customer.is_orphan ? <span className="database-status status-orphan">Orphan</span> : null}<a href={`/database/customers/${customer.id}`}>Manage identity in classic view</a></div></header>
    <dl className="detail-summary"><div><dt>Account</dt><dd>{customer.account_name ?? "—"}</dd></div><div><dt>Account type</dt><dd>{customer.account_type ?? "—"}</dd></div><div><dt>Party</dt><dd>{customer.party_name ?? "—"}</dd></div><div><dt>Party type</dt><dd>{customer.party_type ?? "—"}</dd></div><div><dt>Created</dt><dd>{customer.created_at ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(customer.created_at)) : "—"}</dd></div><div><dt>Version</dt><dd>{customer.version}</dd></div></dl>
    {canWrite ? <CustomerIdentityEditor key={customer.version} customer={customer} onSaved={(updated) => { client.setQueryData(["database", "customer", id], { data: updated }); void client.invalidateQueries({ queryKey: ["database", "customers"] }); }} reloadVersion={async () => (await result.refetch()).data?.data.version ?? customer.version} /> : null}
    <div className="detail-columns"><section className="detail-section"><h3>Entities <span>{customer.entities.length}</span></h3>{customer.entities.length ? <ul className="detail-records">{customer.entities.map((item) => <li key={item.id}><strong>{item.name}</strong><span>{item.entity_type ?? "Entity"}</span><small>{[item.is_primary ? "Primary" : null, item.source].filter(Boolean).join(" · ")}</small></li>)}</ul> : <p className="detail-empty">No business entities recorded.</p>}</section><section className="detail-section"><h3>Aliases <span>{customer.aliases.length}</span></h3>{customer.aliases.length ? <ul className="detail-records">{customer.aliases.map((item) => <li key={item.id}><strong>{item.text}</strong><span>{item.alias_type}</span>{item.is_primary ? <small>Primary</small> : null}</li>)}</ul> : <p className="detail-empty">No alternate names recorded.</p>}</section></div>
    <section className="detail-section"><h3>Policies <span>{customer.policies.length}</span></h3>{customer.policies.length ? <div className="database-table-wrap"><table className="database-table"><thead><tr><th>Policy</th><th>Carrier</th><th>Type</th><th>Effective</th><th>Expiration</th><th>Status</th></tr></thead><tbody>{customer.policies.map((item) => <tr key={item.id}><td data-label="Policy"><Link to={`/database/policies/${item.id}`}>{item.policy_number}</Link></td><td data-label="Carrier">{item.carrier_name ?? "—"}</td><td data-label="Type">{item.policy_type ?? "—"}</td><td data-label="Effective">{formatDate(item.effective_date)}</td><td data-label="Expiration">{formatDate(item.expiration_date)}</td><td data-label="Status"><Status value={item.status} /></td></tr>)}</tbody></table></div> : <p className="detail-empty">No policies are linked to this customer.</p>}</section>
  </article>;
}
