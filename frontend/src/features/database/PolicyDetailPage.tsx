import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useParams } from "react-router";

import { ApiError, getDatabasePolicy } from "../../api/client";
import { DatabaseError, DatabaseSkeleton, Status } from "./DatabaseState";
import { formatDate } from "./formatting";

function money(value: number | null) { return value === null ? "—" : new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 0 }).format(value); }

export function PolicyDetailPage({
  canWrite = false,
  createCoiEnabled = false,
}: {
  canWrite?: boolean;
  createCoiEnabled?: boolean;
}) {
  const { policyId = "" } = useParams();
  const id = Number(policyId);
  const location = useLocation();
  const back = typeof location.state === "object" && location.state && "back" in location.state ? String(location.state.back) : "/database/policies";
  const createCoiHref = createCoiEnabled ? `/app/coi/create?policy_id=` : `/coi/create?policy_id=`;
  const result = useQuery({ queryKey: ["database", "policy", id], queryFn: ({ signal }) => getDatabasePolicy(id, signal), enabled: Number.isInteger(id) && id > 0 });
  if (!Number.isInteger(id) || id < 1) return <div className="database-error" role="alert"><strong>The policy link is invalid.</strong><Link to="/database/policies">Return to policies</Link></div>;
  if (result.isPending) return <DatabaseSkeleton rows={9} />;
  if (result.error instanceof ApiError && result.error.status === 404) return <div className="database-empty"><strong>This policy no longer exists.</strong><Link to="/database/policies">Return to policies</Link></div>;
  if (result.isError || !result.data) return <DatabaseError error={result.error} retry={() => void result.refetch()} />;
  const policy = result.data.data;
  return <article className="database-detail">
    <header className="database-detail-header"><div><Link to={back}>← Back to policies</Link><h2>{policy.policy_number || "Policy without a number"}</h2><p>{policy.insured_name}</p></div><div className="database-actions"><Status value={policy.status} /><a href={`${createCoiHref}${policy.id}`}>Create COI</a>{canWrite ? <Link to={`/database/policies/${policy.id}/edit`}>Edit policy</Link> : null}<a href={`/database/policies/${policy.id}?back=/app/database/policies`}>Classic view</a></div></header>
    <dl className="detail-summary"><div><dt>Carrier</dt><dd>{policy.carrier_name ?? "—"}</dd></div><div><dt>Policy type</dt><dd>{policy.policy_type ?? "—"}</dd></div><div><dt>Effective</dt><dd>{formatDate(policy.effective_date)}</dd></div><div><dt>Expiration</dt><dd>{formatDate(policy.expiration_date)}</dd></div><div><dt>Premium</dt><dd>{policy.premium ?? "—"}</dd></div><div><dt>NAIC</dt><dd>{policy.naic_number ?? "—"}</dd></div></dl>
    <section className="detail-section"><h3>Coverages <span>{policy.coverages.length}</span></h3>{policy.coverages.length ? <div className="database-table-wrap"><table className="database-table"><thead><tr><th>Coverage</th><th>Limit</th><th>Aggregate</th><th>Deductible</th><th>Vehicle</th></tr></thead><tbody>{policy.coverages.map((item) => <tr key={`${item.code ?? item.name}-${item.vehicle_vin ?? "all"}-${item.descriptor ?? ""}`}><td data-label="Coverage">{item.name}{item.descriptor ? <small>{item.descriptor}</small> : null}</td><td data-label="Limit">{money(item.combined_single_limit ?? item.per_occurrence ?? item.per_accident ?? item.per_person)}</td><td data-label="Aggregate">{money(item.aggregate)}</td><td data-label="Deductible">{money(item.deductible)}</td><td data-label="Vehicle">{item.vehicle_vin ?? "—"}</td></tr>)}</tbody></table></div> : <p className="detail-empty">No coverage rows recorded.</p>}</section>
    <div className="detail-columns"><section className="detail-section"><h3>Vehicles <span>{policy.vehicles.length}</span></h3>{policy.vehicles.length ? <ul className="detail-records">{policy.vehicles.map((item) => <li key={item.vin || `vehicle-${item.year ?? ""}-${item.make ?? ""}-${item.model ?? ""}-${item.chassis ?? ""}-${item.body ?? ""}-${item.vehicle_type ?? ""}`}><strong>{[item.year, item.make, item.model].filter(Boolean).join(" ") || "Vehicle"}</strong><span>{item.vin ?? "VIN not recorded"}</span><small>{[item.vehicle_type, item.gvw ? `${item.gvw.toLocaleString()} GVW` : null].filter(Boolean).join(" · ")}</small></li>)}</ul> : <p className="detail-empty">No vehicles recorded.</p>}</section><section className="detail-section"><h3>Drivers <span>{policy.drivers.length}</span></h3>{policy.drivers.length ? <ul className="detail-records">{policy.drivers.map((item) => <li key={`${item.full_name}-${item.license_number ?? ""}-${item.is_excluded ? "excluded" : "included"}`}><strong>{item.full_name}</strong><span>{item.license_number ?? "License not recorded"}</span>{item.is_excluded ? <small>Excluded driver</small> : null}</li>)}</ul> : <p className="detail-empty">No drivers recorded.</p>}</section></div>
  </article>;
}
