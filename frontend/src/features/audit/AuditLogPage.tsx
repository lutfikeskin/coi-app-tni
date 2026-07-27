import { useEffect, useRef } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router";

import {
  ApiError,
  auditExportUrl,
  getAuditEvent,
  getAuditEvents,
  getAuditOptions,
  type AuditListParameters,
} from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";

const FILTER_KEYS = ["start_date", "end_date", "actor_email", "action", "category", "outcome", "object_type"] as const;

function pageValue(value: string | null): number {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : 1;
}

function parametersFromSearch(searchParams: URLSearchParams): AuditListParameters {
  return {
    startDate: searchParams.get("start_date") ?? undefined,
    endDate: searchParams.get("end_date") ?? undefined,
    actorEmail: searchParams.get("actor_email") ?? undefined,
    action: searchParams.get("action") ?? undefined,
    category: searchParams.get("category") ?? undefined,
    outcome: searchParams.get("outcome") ?? undefined,
    objectType: searchParams.get("object_type") ?? undefined,
    page: pageValue(searchParams.get("page")),
  };
}

function timestamp(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function Summary({ parameters, total }: { parameters: AuditListParameters; total: number }) {
  const labels = [
    parameters.startDate && `From ${parameters.startDate}`,
    parameters.endDate && `To ${parameters.endDate}`,
    parameters.actorEmail && `User: ${parameters.actorEmail}`,
    parameters.action && `Action: ${parameters.action}`,
    parameters.category && `Category: ${parameters.category}`,
    parameters.outcome && `Outcome: ${parameters.outcome}`,
    parameters.objectType && `Object: ${parameters.objectType}`,
  ].filter(Boolean);
  return <p className="audit-summary" aria-live="polite">{total.toLocaleString()} matching events · {labels.length ? labels.join(" · ") : "No filters applied"}</p>;
}

function SectionError({ title, error, retry }: { title: string; error: unknown; retry: () => void }) {
  const reference = error instanceof ApiError ? error.correlationId : undefined;
  return <section className="audit-section-error" aria-live="polite"><strong>{title}</strong><span>Try again. {reference ? `Reference: ${reference}` : ""}</span><button type="button" className="secondary-action" onClick={retry}>Retry</button></section>;
}

export function AuditLogPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const redirected = useRef(false);
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const lastFocus = useRef<HTMLElement | null>(null);
  const closingFromUrl = useRef(false);
  const parameters = parametersFromSearch(searchParams);
  const openEvent = searchParams.get("event") ?? "";
  const options = useQuery({ queryKey: ["audit", "options"], queryFn: ({ signal }) => getAuditOptions(signal) });
  const events = useQuery({
    queryKey: ["audit", "events", parameters],
    queryFn: ({ signal }) => getAuditEvents(parameters, signal),
    placeholderData: keepPreviousData,
  });
  const detail = useQuery({
    queryKey: ["audit", "event", openEvent],
    queryFn: ({ signal }) => getAuditEvent(openEvent, signal),
    enabled: Boolean(openEvent),
  });
  const errors = [options.error, events.error, detail.error];
  const authenticationError = errors.find((error) => error instanceof ApiError && error.status === 401) as ApiError | undefined;
  const forbiddenError = errors.find((error) => error instanceof ApiError && error.status === 403) as ApiError | undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    function clearEventFromUrl() {
      setSearchParams((current) => {
        if (!current.get("event")) return current;
        const next = new URLSearchParams(current);
        next.delete("event");
        return next;
      });
    }

    function onClose() {
      lastFocus.current?.focus();
      if (closingFromUrl.current) {
        closingFromUrl.current = false;
        return;
      }
      clearEventFromUrl();
    }

    dialog.addEventListener("close", onClose);
    return () => dialog.removeEventListener("close", onClose);
  }, [setSearchParams]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (openEvent) {
      if (!dialog.open) {
        if (typeof dialog.showModal === "function") {
          dialog.showModal();
        } else {
          dialog.setAttribute("open", "");
        }
      }
      const timer = window.setTimeout(() => {
        dialog.querySelector<HTMLElement>("button, [href], input, select, textarea")?.focus();
      }, 0);
      return () => window.clearTimeout(timer);
    }

    if (dialog.open) {
      closingFromUrl.current = true;
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
        closingFromUrl.current = false;
        lastFocus.current?.focus();
      }
    }
    return undefined;
  }, [openEvent]);

  function updateUrl(values: Record<string, string | number | undefined>, resetPage = false) {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(values)) {
      if (value === undefined || value === "" || (key === "page" && value === 1)) next.delete(key);
      else next.set(key, String(value));
    }
    if (resetPage) next.delete("page");
    setSearchParams(next);
  }

  function clearFilters() {
    const next = new URLSearchParams(searchParams);
    FILTER_KEYS.forEach((key) => next.delete(key));
    next.delete("page");
    next.delete("event");
    setSearchParams(next);
  }

  function openDrawer(eventUuid: string, opener: HTMLElement) {
    lastFocus.current = opener;
    updateUrl({ event: eventUuid });
  }

  function closeDrawer() {
    const dialog = dialogRef.current;
    if (dialog?.open && typeof dialog.close === "function") {
      dialog.close();
      return;
    }
    updateUrl({ event: undefined });
  }

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ["audit"] });
  }

  if (authenticationError) return <RouteState title="Your session has ended." message="Sign in again to reopen Audit Log." reference={authenticationError.correlationId} />;
  if (forbiddenError) return <RouteState title="Audit Log is restricted." message="Administrator access is required for compliance records." reference={forbiddenError.correlationId} />;
  if (events.error && !events.data && options.error && !options.data) {
    const reference = errors.find((error) => error instanceof ApiError)?.correlationId;
    return <RouteState title="Audit Log could not be loaded." message="Compliance records are temporarily unavailable. Try the request again." reference={reference} action={{ label: "Try again", onClick: refresh }} />;
  }

  const page = events.data?.data;
  const choices = options.data?.data;
  const refreshLabel = events.isFetching || options.isFetching ? "Refreshing…" : "Refresh";
  const exportUrl = auditExportUrl(parameters);

  return (
    <div className="audit-page">
      <div className="audit-breadcrumb" aria-label="Breadcrumb"><a href="/app">Workspace</a><span aria-hidden="true">›</span><span>Audit Log</span></div>
      <header className="audit-page-header">
        <div><p>Administration</p><h1>Audit Log</h1><span>Review attributable business actions and sanitized object context.</span></div>
        <div className="audit-header-actions"><button type="button" className="secondary-action" onClick={refresh} disabled={events.isFetching || options.isFetching}>{refreshLabel}</button>{choices?.can_export ? <a className="primary-action" href={exportUrl}>Export CSV</a> : null}</div>
      </header>
      <p className="audit-retention" role="status">Events follow the {choices?.retention_days ?? "configured"}-day audit retention policy. Exports contain sanitized values only.</p>

      {options.error && !choices ? <SectionError title="Audit filters are unavailable." error={options.error} retry={() => void options.refetch()} /> : (
        <section className="audit-filters" aria-label="Audit filters">
          <label>From<input type="date" value={parameters.startDate ?? ""} onChange={(event) => updateUrl({ start_date: event.target.value }, true)} /></label>
          <label>To<input type="date" value={parameters.endDate ?? ""} onChange={(event) => updateUrl({ end_date: event.target.value }, true)} /></label>
          <label>User<select value={parameters.actorEmail ?? ""} onChange={(event) => updateUrl({ actor_email: event.target.value }, true)}><option value="">All users</option>{choices?.users.map((value) => <option key={value}>{value}</option>)}</select></label>
          <label>Action<select value={parameters.action ?? ""} onChange={(event) => updateUrl({ action: event.target.value }, true)}><option value="">All actions</option>{choices?.actions.map((value) => <option key={value}>{value}</option>)}</select></label>
          <label>Category<select value={parameters.category ?? ""} onChange={(event) => updateUrl({ category: event.target.value }, true)}><option value="">All categories</option>{choices?.categories.map((value) => <option key={value}>{value}</option>)}</select></label>
          <label>Outcome<select value={parameters.outcome ?? ""} onChange={(event) => updateUrl({ outcome: event.target.value }, true)}><option value="">All outcomes</option>{choices?.outcomes.map((value) => <option key={value}>{value}</option>)}</select></label>
          <label>Object<select value={parameters.objectType ?? ""} onChange={(event) => updateUrl({ object_type: event.target.value }, true)}><option value="">All object types</option>{choices?.object_types.map((value) => <option key={value}>{value}</option>)}</select></label>
          <button type="button" className="audit-clear" onClick={clearFilters}>Clear</button>
        </section>
      )}

      {events.error && !page ? <SectionError title="Audit results are unavailable." error={events.error} retry={() => void events.refetch()} /> : page ? <>
        <Summary parameters={parameters} total={page.total_items} />
        <section className="audit-results" aria-label="Audit results">
          <div className="audit-table-wrap"><table className="audit-table"><thead><tr><th>Time</th><th>User</th><th>Action</th><th>Category</th><th>Outcome</th><th>Object</th><th>Details</th></tr></thead><tbody>{page.items.length ? page.items.map((item) => <tr key={item.event_uuid}><td data-label="Time">{timestamp(item.timestamp)}</td><td data-label="User">{item.actor_email ?? "System"}</td><td data-label="Action">{item.action}</td><td data-label="Category">{item.category}</td><td data-label="Outcome"><span className={`audit-outcome audit-outcome-${item.outcome}`}>{item.outcome}</span></td><td data-label="Object">{item.object_url ? <a href={item.object_url}>{item.object_type}: {item.object_id}</a> : item.object_type ? `${item.object_type}: ${item.object_id ?? "—"}` : "—"}</td><td data-label="Details"><button type="button" className="audit-detail-button" onClick={(event) => openDrawer(item.event_uuid, event.currentTarget)}>View</button></td></tr>) : <tr><td colSpan={7} className="audit-empty">No audit events match these filters. Older events may have been removed by retention.</td></tr>}</tbody></table></div>
          <nav className="audit-pagination" aria-label="Audit results pages"><button type="button" disabled={!page.has_previous} onClick={() => updateUrl({ page: page.page - 1 })}>Previous</button><span aria-live="polite">Page {page.page} of {page.total_pages} · {page.total_items.toLocaleString()} events</span><button type="button" disabled={!page.has_next} onClick={() => updateUrl({ page: page.page + 1 })}>Next</button></nav>
        </section>
      </> : <section className="audit-skeleton" aria-label="Loading audit results"><span /><span /><span /><span /></section>}

      <dialog ref={dialogRef} className="audit-drawer" aria-labelledby="audit-event-title">
        <div className="audit-drawer-header">
          <div>
            <p>Sanitized event detail</p>
            <h2 id="audit-event-title">Audit event</h2>
          </div>
          <button type="button" onClick={closeDrawer}>Close</button>
        </div>
        {openEvent ? (
          detail.isPending ? <div className="audit-detail-loading">Loading event detail…</div>
          : detail.error ? <SectionError title="This event is no longer available." error={detail.error} retry={() => void detail.refetch()} />
          : detail.data ? (
            <div className="audit-detail">
              <dl>
                <dt>Time</dt><dd>{timestamp(detail.data.data.timestamp)}</dd>
                <dt>Actor</dt><dd>{detail.data.data.actor_email ?? "System"}</dd>
                <dt>Action</dt><dd>{detail.data.data.action}</dd>
                <dt>Outcome</dt><dd>{detail.data.data.outcome}</dd>
                <dt>Correlation</dt><dd>{detail.data.data.correlation_id ?? "—"}</dd>
              </dl>
              <h3>Allowlisted metadata</h3>
              <pre>{detail.data.data.metadata ?? "No sanitized metadata is available."}</pre>
            </div>
          ) : null
        ) : null}
      </dialog>
    </div>
  );
}
