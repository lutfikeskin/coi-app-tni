import { useEffect, useRef } from "react";
import { keepPreviousData, useQueries, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router";

import {
  ApiError,
  getTelemetryEvents,
  getTelemetryIncidents,
  getTelemetryOverview,
  getTelemetryUsage,
} from "../../api/client";
import { RouteState } from "../../app/RouteState";
import { redirectToSignIn } from "../../app/auth";
import {
  TelemetryEvents,
  TelemetryIncidents,
  TelemetryOverview,
  TelemetryUsage,
} from "./TelemetrySections";

const RANGE_OPTIONS = ["Last 24 hours", "Last 7 days", "Last 30 days", "Last 90 days", "All time"];
const DEFAULT_RANGE = "Last 30 days";

function pageValue(value: string | null): number {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : 1;
}

export function TelemetryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const redirected = useRef(false);
  const requestedRange = searchParams.get("range") ?? DEFAULT_RANGE;
  const range = RANGE_OPTIONS.includes(requestedRange) ? requestedRange : DEFAULT_RANGE;
  const eventPage = pageValue(searchParams.get("event_page"));
  const usagePage = pageValue(searchParams.get("usage_page"));

  const [overview, usage, incidents, events] = useQueries({
    queries: [
      { queryKey: ["telemetry", "overview", range], queryFn: ({ signal }) => getTelemetryOverview(range, signal), placeholderData: keepPreviousData },
      { queryKey: ["telemetry", "usage", range, usagePage], queryFn: ({ signal }) => getTelemetryUsage(range, usagePage, signal), placeholderData: keepPreviousData },
      { queryKey: ["telemetry", "incidents", range], queryFn: ({ signal }) => getTelemetryIncidents(range, signal), placeholderData: keepPreviousData },
      { queryKey: ["telemetry", "events", range, eventPage], queryFn: ({ signal }) => getTelemetryEvents(range, eventPage, signal), placeholderData: keepPreviousData },
    ],
  });
  const regions = [overview, usage, incidents, events];
  const authenticationError = regions.map((region) => region.error).find(
    (error) => error instanceof ApiError && error.status === 401,
  ) as ApiError | undefined;
  const forbiddenError = regions.map((region) => region.error).find(
    (error) => error instanceof ApiError && error.status === 403,
  ) as ApiError | undefined;
  const allUnavailable = regions.every((region) => region.error && !region.data);
  const refreshing = regions.some((region) => region.isFetching);
  const newestRefresh = regions
    .map((region) => region.data?.data.refreshed_at)
    .filter((value): value is string => Boolean(value))
    .sort()
    .at(-1);

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  function updateUrl(values: { range?: string; eventPage?: number; usagePage?: number }) {
    const next = new URLSearchParams(searchParams);
    if (values.range) {
      next.set("range", values.range);
      next.delete("event_page");
      next.delete("usage_page");
    }
    if (values.eventPage !== undefined) {
      if (values.eventPage === 1) next.delete("event_page");
      else next.set("event_page", String(values.eventPage));
    }
    if (values.usagePage !== undefined) {
      if (values.usagePage === 1) next.delete("usage_page");
      else next.set("usage_page", String(values.usagePage));
    }
    setSearchParams(next);
  }

  function refreshAll() {
    void queryClient.invalidateQueries({ queryKey: ["telemetry"] });
  }

  if (authenticationError) return <RouteState title="Your session has ended." message="Sign in again to reopen Telemetry." reference={authenticationError.correlationId} />;
  if (forbiddenError) return <RouteState title="Telemetry is restricted." message="Administrator access is required for operational telemetry." reference={forbiddenError.correlationId} />;
  if (allUnavailable) {
    const reference = regions.map((region) => region.error).find((error) => error instanceof ApiError)?.correlationId;
    return <RouteState title="Telemetry could not be loaded." message="Operational telemetry is temporarily unavailable. Try the request again." reference={reference} action={{ label: "Try again", onClick: refreshAll }} />;
  }

  return (
    <div className="telemetry-page">
      <div className="telemetry-breadcrumb" aria-label="Breadcrumb"><a href="/app">Workspace</a><span aria-hidden="true">›</span><span>Telemetry</span></div>
      <header className="telemetry-page-header">
        <div><p>Administration</p><h1>Telemetry</h1><span>Operational health for extraction, COI production, and LLM usage.</span></div>
        <div className="telemetry-controls">
          <label htmlFor="telemetry-range">Time range</label>
          <select id="telemetry-range" value={range} onChange={(event) => updateUrl({ range: event.target.value })}>{RANGE_OPTIONS.map((option) => <option key={option}>{option}</option>)}</select>
          <button type="button" className="secondary-action" onClick={refreshAll} disabled={refreshing}>{refreshing ? "Refreshing…" : "Refresh"}</button>
        </div>
      </header>
      <div className="telemetry-freshness" role="status">
        <span>Telemetry is retained for 90 days; All time reflects retained rows only.</span>
        <span>{refreshing && newestRefresh ? "Updating retained data…" : newestRefresh ? `Refreshed ${new Date(newestRefresh).toLocaleString()}` : "Loading latest snapshot…"}</span>
      </div>

      <TelemetryOverview data={overview.data?.data} error={overview.error} pending={overview.isPending} onRetry={() => void overview.refetch()} />
      <TelemetryUsage data={usage.data?.data} error={usage.error} pending={usage.isPending} onRetry={() => void usage.refetch()} onPageChange={(page) => updateUrl({ usagePage: page })} />
      <TelemetryIncidents data={incidents.data?.data} error={incidents.error} pending={incidents.isPending} onRetry={() => void incidents.refetch()} />
      <TelemetryEvents data={events.data?.data} error={events.error} pending={events.isPending} onRetry={() => void events.refetch()} onPageChange={(page) => updateUrl({ eventPage: page })} />
    </div>
  );
}
