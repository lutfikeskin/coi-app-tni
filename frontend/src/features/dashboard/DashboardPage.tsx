import { useEffect, useRef } from "react";
import { useQueries } from "@tanstack/react-query";

import {
  ApiError,
  getDashboardActivity,
  getDashboardAnalytics,
  getDashboardExpirations,
  getDashboardMetrics,
} from "../../api/client";
import type { SessionData } from "../../api/schema.generated";
import { RouteState } from "../../app/RouteState";
import { redirectToSignIn } from "../../app/auth";
import { ActivityList } from "./ActivityList";
import { ExpirationTable } from "./ExpirationTable";
import { MetricSummary } from "./MetricSummary";
import { PolicyLookup } from "./PolicyLookup";
import { PortfolioBreakdown } from "./PortfolioBreakdown";

const refreshedFormatter = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
});

function displayName(session: SessionData): string {
  const candidate = session.display_name?.trim() || session.email.split("@")[0] || "there";
  return candidate.split(/[._\-\s]+/)[0].replace(/^./, (letter) => letter.toUpperCase());
}

export function DashboardPage({ session }: { session: SessionData }) {
  const databaseEnabled = session.enabled_workflows.includes("database");
  const createCoiEnabled = session.enabled_workflows.includes("create-coi");
  const databaseBase = databaseEnabled ? "/app/database/policies" : "/database/policies";
  const createCoiBase = createCoiEnabled ? "/app/coi/create" : "/coi/create";
  const redirected = useRef(false);
  const [metrics, expirations, analytics, activity] = useQueries({
    queries: [
      { queryKey: ["dashboard", "metrics"], queryFn: ({ signal }) => getDashboardMetrics(signal) },
      { queryKey: ["dashboard", "expirations"], queryFn: ({ signal }) => getDashboardExpirations(signal) },
      { queryKey: ["dashboard", "analytics"], queryFn: ({ signal }) => getDashboardAnalytics(signal) },
      { queryKey: ["dashboard", "activity"], queryFn: ({ signal }) => getDashboardActivity(signal) },
    ],
  });
  const regions = [metrics, expirations, analytics, activity];
  const authenticationCandidate = regions.map((region) => region.error).find(
    (error) => error instanceof ApiError && error.status === 401,
  );
  const authenticationError = authenticationCandidate instanceof ApiError ? authenticationCandidate : null;
  const allUnavailable = regions.every((region) => region.error && !region.data);
  const refreshing = regions.some((region) => region.isFetching);

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  function refreshAll() {
    void Promise.all(regions.map((region) => region.refetch()));
  }

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to reopen the dashboard." reference={authenticationError.correlationId} />;
  }

  if (allUnavailable) {
    const reference = regions.map((region) => region.error).find((error) => error instanceof ApiError)?.correlationId;
    return <RouteState title="The dashboard could not be loaded." message="The portfolio services did not return dashboard data. Try the request again." reference={reference} action={{ label: "Try again", onClick: refreshAll }} />;
  }

  const metricData = metrics.data?.data;
  const refreshedAt = metricData?.refreshed_at;

  return (
    <div className="dashboard-page">
      <div className="dashboard-breadcrumb" aria-label="Breadcrumb"><a href="/app">Workspace</a><span aria-hidden="true">›</span><span>Dashboard</span></div>
      <header className="dashboard-header">
        <div>
          <h1>Good morning, {displayName(session)}</h1>
          <p>{refreshedAt ? `Portfolio refreshed ${refreshedFormatter.format(new Date(refreshedAt))}` : "Your live portfolio workspace"}</p>
        </div>
        <div className="dashboard-header-actions">
          <button type="button" className="secondary-action" onClick={refreshAll} disabled={refreshing}>{refreshing ? "Refreshing…" : "Refresh"}</button>
          <a className="primary-action" href="/process-policies">Process policies</a>
        </div>
      </header>

      {metrics.error && !metricData ? (
        <div className="dashboard-metrics-error" role="alert"><strong>Portfolio totals are unavailable.</strong><button type="button" onClick={() => void metrics.refetch()}>Try again</button></div>
      ) : <MetricSummary data={metricData} pending={metrics.isPending} />}

      {metricData && metricData.expiring_soon_count > 0 ? (
        <aside className="dashboard-alert" aria-label="Expiration warning">
          <span aria-hidden="true">!</span>
          <div><strong>{metricData.expiring_soon_count} {metricData.expiring_soon_count === 1 ? "policy expires" : "policies expire"} within 30 days</strong><p>Review the upcoming expiration queue and confirm renewal status.</p></div>
          <a href={`${databaseBase}?sort=expiration_asc`}>View expiring</a>
        </aside>
      ) : null}

      <div className="dashboard-primary-grid">
        <PortfolioBreakdown data={analytics.data?.data} error={analytics.error} pending={analytics.isPending} onRetry={() => void analytics.refetch()} />
        <ExpirationTable data={expirations.data?.data} error={expirations.error} pending={expirations.isPending} onRetry={() => void expirations.refetch()} databaseBase={databaseBase} />
      </div>

      <ActivityList data={activity.data?.data} error={activity.error} pending={activity.isPending} onRetry={() => void activity.refetch()} databaseBase={databaseBase} />
      <PolicyLookup databaseBase={databaseBase} createCoiBase={createCoiBase} />
    </div>
  );
}
