import { useState } from "react";

import type {
  TelemetryEventsData,
  TelemetryIncidentsData,
  TelemetryOverviewData,
  TelemetryPageMeta,
  TelemetryUsageData,
} from "../../api/schema.generated";

const dateFormatter = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
});

const integerFormatter = new Intl.NumberFormat("en-US");

function timestamp(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Unknown time" : dateFormatter.format(parsed);
}

function money(value: number, digits = 4): string {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

function tone(value: string | null | undefined): string {
  const normalized = value?.toLowerCase();
  if (["healthy", "success"].includes(normalized ?? "")) return "healthy";
  if (["watch", "warning", "pending"].includes(normalized ?? "")) return "watch";
  if (["critical", "failure", "error", "budget_blocked"].includes(normalized ?? "")) return "critical";
  return "neutral";
}

export function TelemetrySkeleton({ rows = 3 }: { rows?: number }) {
  return <div className="telemetry-skeleton" aria-hidden="true">{Array.from({ length: rows }, (_, index) => <span key={index} />)}</div>;
}

export function SectionError({ onRetry }: { onRetry: () => void }) {
  return (
    <div className="telemetry-section-error" role="alert">
      <div><strong>This region could not be loaded.</strong><p>Other telemetry remains available.</p></div>
      <button type="button" onClick={onRetry}>Retry</button>
    </div>
  );
}

function MagnitudeList({ values }: { values: Array<{ label: string; count: number }> }) {
  const maximum = Math.max(...values.map((item) => item.count), 0);
  return (
    <ul className="telemetry-magnitudes">
      {values.map((item) => (
        <li key={item.label}>
          <div><span>{item.label}</span><strong>{integerFormatter.format(item.count)}</strong></div>
          <div className="telemetry-track" aria-hidden="true"><span style={{ width: `${maximum ? (item.count / maximum) * 100 : 0}%` }} /></div>
        </li>
      ))}
    </ul>
  );
}

export function TelemetryOverview({
  data,
  error,
  pending,
  onRetry,
}: {
  data?: TelemetryOverviewData;
  error: unknown;
  pending: boolean;
  onRetry: () => void;
}) {
  if (error && !data) return <SectionError onRetry={onRetry} />;
  if (pending && !data) return <TelemetrySkeleton rows={8} />;
  if (!data) return null;

  const metrics = [
    { label: "Extractions", value: integerFormatter.format(data.extraction.total), note: `${integerFormatter.format(data.previous_extraction.total)} previous period` },
    { label: "Failure rate", value: `${data.extraction.failure_rate.toFixed(1)}%`, note: `${integerFormatter.format(data.extraction.failed)} failures` },
    { label: "COIs generated", value: integerFormatter.format(data.coi.total), note: `${data.coi.single} single · ${data.coi.bulk} bulk` },
    { label: "LLM spend", value: money(data.usage.spend), note: `${integerFormatter.format(data.usage.calls)} calls` },
    { label: "Cache hits", value: integerFormatter.format(data.extraction.cache_hits), note: "Avoided extraction calls" },
    { label: "LLM calls", value: integerFormatter.format(data.usage.calls), note: `${data.usage.success} ok · ${data.usage.issues} issue` },
    { label: "Retries", value: integerFormatter.format(data.retries), note: `${data.previous_retries} previous period` },
    { label: "Avg LLM latency", value: `${integerFormatter.format(data.usage.avg_latency_ms)} ms`, note: "Mean request latency" },
  ];

  return (
    <>
      <section className={`telemetry-health is-${tone(data.health.tone)}`} aria-live="polite">
        <div><span aria-hidden="true" /><strong>{data.health.label}</strong></div>
        <p>{data.health.note}</p>
      </section>
      <dl className="telemetry-metric-strip" aria-label="Telemetry metrics">
        {metrics.map((metric) => <div key={metric.label}><dt>{metric.label}</dt><dd>{metric.value}</dd><span>{metric.note}</span></div>)}
      </dl>
      <div className="telemetry-outcome-grid">
        <section className="telemetry-panel">
          <header><div><p>Workflow outcomes</p><h2>Extraction</h2></div><span>{integerFormatter.format(data.extraction.avg_duration_ms)} ms avg</span></header>
          <MagnitudeList values={[
            { label: "API success", count: data.extraction.completed_success },
            { label: "Cache hit", count: data.extraction.completed_cache },
            { label: "Non-extractable", count: data.extraction.completed_non_extractable },
            { label: "Failed", count: data.extraction.failed },
          ]} />
        </section>
        <section className="telemetry-panel">
          <header><div><p>Document output</p><h2>COI production</h2></div><span>{integerFormatter.format(data.coi.total)} total</span></header>
          <MagnitudeList values={[
            { label: "Single COIs", count: data.coi.single },
            { label: "Bulk-generated COIs", count: data.coi.bulk },
            { label: "Failures", count: data.coi.failures },
          ]} />
          <p className="telemetry-note">Bulk mode counts each generated COI.</p>
        </section>
      </div>
    </>
  );
}

function Pagination({ page, label, onChange }: { page: TelemetryPageMeta; label: string; onChange: (page: number) => void }) {
  return (
    <nav className="telemetry-pagination" aria-label={label}>
      <button type="button" disabled={!page.has_previous} onClick={() => onChange(page.page - 1)}>Previous</button>
      <span>Page {page.page} of {Math.max(1, page.total_pages)} · {integerFormatter.format(page.total_items)} rows</span>
      <button type="button" disabled={!page.has_next} onClick={() => onChange(page.page + 1)}>Next</button>
    </nav>
  );
}

export function TelemetryUsage({
  data,
  error,
  pending,
  onRetry,
  onPageChange,
}: {
  data?: TelemetryUsageData;
  error: unknown;
  pending: boolean;
  onRetry: () => void;
  onPageChange: (page: number) => void;
}) {
  const [rawOpen, setRawOpen] = useState(false);
  return (
    <section className="telemetry-panel telemetry-wide" aria-labelledby="telemetry-usage-title">
      <header><div><p>Provider ledger</p><h2 id="telemetry-usage-title">LLM usage</h2></div></header>
      {error && !data ? <SectionError onRetry={onRetry} /> : pending && !data ? <TelemetrySkeleton rows={5} /> : data ? <>
        <dl className="telemetry-token-strip">
          <div><dt>Input tokens</dt><dd>{integerFormatter.format(data.aggregate.input_tokens)}</dd></div>
          <div><dt>Output tokens</dt><dd>{integerFormatter.format(data.aggregate.output_tokens)}</dd></div>
          <div><dt>Estimated cost</dt><dd>{money(data.aggregate.spend, 5)}</dd></div>
        </dl>
        {data.breakdown.length ? <div className="telemetry-table-wrap"><table className="telemetry-table"><thead><tr><th>Request type</th><th>Status</th><th>Calls</th><th>Cost</th><th>Avg latency</th></tr></thead><tbody>{data.breakdown.map((row) => <tr key={`${row.label}-${row.status}`}><td data-label="Request type">{row.label}</td><td data-label="Status"><span className={`telemetry-status is-${tone(row.status)}`}>{row.status}</span></td><td data-label="Calls">{integerFormatter.format(row.count)}</td><td data-label="Cost">{money(row.cost, 5)}</td><td data-label="Avg latency">{integerFormatter.format(row.avg_latency_ms)} ms</td></tr>)}</tbody></table></div> : <p className="telemetry-empty">No LLM usage rows for this range.</p>}
        <details className="telemetry-raw" open={rawOpen} onToggle={(event) => setRawOpen(event.currentTarget.open)}><summary>Raw recent LLM usage</summary>{data.rows.length ? <div className="telemetry-table-wrap"><table className="telemetry-table"><thead><tr><th>Time</th><th>Model</th><th>Type</th><th>Status</th><th>Tokens</th><th>Cost</th><th>Latency</th></tr></thead><tbody>{data.rows.map((row) => <tr key={`${row.timestamp}-${row.correlation_id ?? row.model}`}><td data-label="Time">{timestamp(row.timestamp)}</td><td data-label="Model">{row.model}</td><td data-label="Type">{row.request_type}</td><td data-label="Status">{row.status}</td><td data-label="Tokens">{integerFormatter.format(row.input_tokens + row.output_tokens)}</td><td data-label="Cost">{money(row.cost, 5)}</td><td data-label="Latency">{integerFormatter.format(row.latency_ms)} ms</td></tr>)}</tbody></table></div> : <p className="telemetry-empty">No recent usage rows.</p>}<Pagination page={data.page} label="LLM usage pages" onChange={onPageChange} /></details>
      </> : null}
    </section>
  );
}

export function TelemetryIncidents({ data, error, pending, onRetry }: { data?: TelemetryIncidentsData; error: unknown; pending: boolean; onRetry: () => void }) {
  return (
    <section className="telemetry-panel telemetry-wide" aria-labelledby="telemetry-incidents-title">
      <header><div><p>Operational attention</p><h2 id="telemetry-incidents-title">Recent incidents</h2></div>{data ? <span>{data.items.length} shown</span> : null}</header>
      {error && !data ? <SectionError onRetry={onRetry} /> : pending && !data ? <TelemetrySkeleton rows={4} /> : data?.items.length ? <div className="telemetry-table-wrap"><table className="telemetry-table"><thead><tr><th>Time</th><th>Source</th><th>Event</th><th>Status</th><th>Detail</th></tr></thead><tbody>{data.items.map((row) => <tr key={`${row.timestamp}-${row.correlation_id ?? row.event}`}><td data-label="Time">{timestamp(row.timestamp)}</td><td data-label="Source">{row.source}</td><td data-label="Event">{row.event}</td><td data-label="Status"><span className={`telemetry-status is-${tone(row.status)}`}>{row.status}</span></td><td data-label="Detail">{row.detail || "No detail recorded"}</td></tr>)}</tbody></table></div> : <p className="telemetry-empty is-healthy">No incidents in the selected range.</p>}
    </section>
  );
}

export function TelemetryEvents({
  data,
  error,
  pending,
  onRetry,
  onPageChange,
}: {
  data?: TelemetryEventsData;
  error: unknown;
  pending: boolean;
  onRetry: () => void;
  onPageChange: (page: number) => void;
}) {
  const [rawOpen, setRawOpen] = useState(false);
  return (
    <section className="telemetry-panel telemetry-wide" aria-labelledby="telemetry-events-title">
      <header><div><p>Application signals</p><h2 id="telemetry-events-title">Event summary</h2></div></header>
      {error && !data ? <SectionError onRetry={onRetry} /> : pending && !data ? <TelemetrySkeleton rows={5} /> : data ? <>
        {data.summary.length ? <div className="telemetry-table-wrap"><table className="telemetry-table"><thead><tr><th>Event</th><th>Status</th><th>Rows</th><th>Count value</th></tr></thead><tbody>{data.summary.map((row) => <tr key={`${row.label}-${row.status}`}><td data-label="Event">{row.label}</td><td data-label="Status"><span className={`telemetry-status is-${tone(row.status)}`}>{row.status}</span></td><td data-label="Rows">{integerFormatter.format(row.count)}</td><td data-label="Count value">{integerFormatter.format(row.aggregate_value)}</td></tr>)}</tbody></table></div> : <p className="telemetry-empty">No telemetry events for this range.</p>}
        <details className="telemetry-raw" open={rawOpen} onToggle={(event) => setRawOpen(event.currentTarget.open)}><summary>Raw recent app events</summary>{data.rows.length ? <div className="telemetry-table-wrap"><table className="telemetry-table"><thead><tr><th>Time</th><th>Event</th><th>Category</th><th>Status</th><th>Count</th><th>Duration</th><th>Correlation</th></tr></thead><tbody>{data.rows.map((row) => <tr key={`${row.timestamp}-${row.correlation_id ?? row.event}`}><td data-label="Time">{timestamp(row.timestamp)}</td><td data-label="Event">{row.event}</td><td data-label="Category">{row.category || "—"}</td><td data-label="Status">{row.status || "—"}</td><td data-label="Count">{row.count ?? "—"}</td><td data-label="Duration">{row.duration_ms == null ? "—" : `${integerFormatter.format(row.duration_ms)} ms`}</td><td data-label="Correlation">{row.correlation_id || "—"}</td></tr>)}</tbody></table></div> : <p className="telemetry-empty">No recent app events.</p>}<Pagination page={data.page} label="App event pages" onChange={onPageChange} /></details>
      </> : null}
    </section>
  );
}
