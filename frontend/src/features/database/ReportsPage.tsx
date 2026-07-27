import { useQuery } from "@tanstack/react-query";
import { FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { getDatabaseReports } from "../../api/client";
import type { SessionData } from "../../api/schema.generated";
import { DatabaseError, DatabaseSkeleton } from "./DatabaseState";

export function ReportsPage({ session }: { session: SessionData }) {
  const [parameters] = useSearchParams();
  const navigate = useNavigate();
  const days = [30, 60, 90].includes(Number(parameters.get("days"))) ? Number(parameters.get("days")) : 30;
  const query = parameters.get("query") ?? "";
  const result = useQuery({ queryKey: ["database", "reports", days, query], queryFn: ({ signal }) => getDatabaseReports(days, query, signal) });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const next = new URLSearchParams();
    const nextDays = String(data.get("days") ?? "30");
    const nextQuery = String(data.get("query") ?? "");
    if (nextDays !== "30") next.set("days", nextDays);
    if (nextQuery) next.set("query", nextQuery);
    navigate({ search: next.toString() });
  }
  return <section className="database-workspace" aria-labelledby="reports-title">
    <form className="database-filterbar report-filters" onSubmit={submit}>
      <label><span>Expiration window</span><select name="days" defaultValue={days}><option value="30">30 days</option><option value="60">60 days</option><option value="90">90 days</option></select></label>
      <label><span>Search-results report</span><input name="query" defaultValue={query} placeholder="Optional policy search" /></label>
      <button type="submit">Estimate</button>
    </form>
    <header className="database-section-header"><div><h2 id="reports-title">Reports</h2><p>Server-calculated sizes and authorized generation paths.</p></div><a href="/database/reports">Open full report workspace</a></header>
    {result.isPending ? <DatabaseSkeleton rows={4} /> : null}
    {result.isError ? <DatabaseError error={result.error} retry={() => void result.refetch()} /> : null}
    {result.data ? <div className="report-grid">{result.data.data.reports.map((report) => <article key={report.key} className="report-card"><div><h3>{report.label}</h3><strong>{report.row_count.toLocaleString()} rows</strong><p>{report.within_limit ? `Within the ${report.row_limit.toLocaleString()} row synchronous limit.` : `Exceeds the ${report.row_limit.toLocaleString()} row synchronous limit.`}</p></div><div className="report-actions">{Object.entries(report.synchronous_downloads).map(([format, href]) => <form key={format} action={href} method="post"><input type="hidden" name="_csrf" value={session.csrf_token} /><input type="hidden" name="days" value={days} /><button type="submit">Download {format.toUpperCase()}</button></form>)}{report.job_creation_href ? <a href={report.job_creation_href}>Prepare tracked job</a> : null}{!result.data.data.can_export ? <span>Export permission required</span> : null}{result.data.data.can_export && !report.within_limit && !result.data.data.jobs_enabled ? <span>Tracked report jobs are disabled</span> : null}{result.data.data.can_export && report.within_limit && Object.keys(report.synchronous_downloads).length === 0 ? <a href="/database/reports">Generate in report workspace</a> : null}</div></article>)}</div> : null}
  </section>;
}
