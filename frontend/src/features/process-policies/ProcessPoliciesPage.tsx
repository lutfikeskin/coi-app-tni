import { useEffect, useId, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  ApiError,
  cancelProcessPoliciesJob,
  getProcessPoliciesOptions,
  getProcessPoliciesQueue,
  getProcessPoliciesRuns,
  retryProcessPoliciesJob,
  saveExtractedProcessPoliciesJob,
  uploadProcessPoliciesDocuments,
  type ProcessPoliciesQueueRow,
} from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";
import { ProcessPoliciesHref } from "./reviewLinks";

function SectionError({ title, error, retry }: { title: string; error: unknown; retry: () => void }) {
  const reference = error instanceof ApiError ? error.correlationId : undefined;
  return (
    <section className="pp-section-error" aria-live="polite">
      <strong>{title}</strong>
      <span>Try again. {reference ? `Reference: ${reference}` : ""}</span>
      <button type="button" className="secondary-action" onClick={retry}>Retry</button>
    </section>
  );
}

function statusClass(status: string): string {
  if (status === "failed" || status === "cancelled") return `pp-status pp-status-${status}`;
  if (status === "reviewing") return "pp-status pp-status-ready";
  if (status === "completed") return "pp-status pp-status-done";
  return "pp-status pp-status-active";
}

function QueueRow({
  row,
  onCancel,
  onRetry,
  onSave,
  busy,
}: {
  row: ProcessPoliciesQueueRow;
  onCancel: (jobUuid: string) => void;
  onRetry: (jobUuid: string) => void;
  onSave: (row: ProcessPoliciesQueueRow, confirmed: boolean) => void;
  busy: boolean;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const decision = row.decision;
  return (
    <article className="pp-queue-row">
      <div className="pp-queue-row-main">
        <div>
          <strong>{row.filename}</strong>
          <p>{row.created_at} · Attempt {row.attempt_count}</p>
        </div>
        <span className={statusClass(row.status)}>{row.status_label}</span>
      </div>
      {row.error_message ? <p className="pp-error-text">{row.error_message}</p> : null}
      {decision?.completion_message ? <p>{decision.completion_message}</p> : null}
      {decision?.completion_warning ? (
        <p className={decision.requires_update_confirmation ? "pp-warning" : "pp-success"}>
          {decision.completion_warning}
        </p>
      ) : null}
      {decision?.diff_rows && decision.diff_rows.length > 0 ? (
        <details>
          <summary>View differences ({decision.diff_rows.length})</summary>
          <table className="pp-diff-table">
            <thead>
              <tr><th>Field</th><th>Database</th><th>Extracted</th></tr>
            </thead>
            <tbody>
              {decision.diff_rows.map((diff) => (
                <tr key={diff.field} className={`diff-${diff.change_kind}`}>
                  <td data-label="Field">{diff.label}</td>
                  <td data-label="Database">{diff.database_value}</td>
                  <td data-label="Extracted">{diff.extracted_value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ) : null}
      <div className="pp-row-actions">
        <Link className="secondary-action" to={`/policies/process/jobs/${row.job_uuid}`}>Open job</Link>
        {row.review_href ? <ProcessPoliciesHref className="secondary-action" href={row.review_href}>Review before Saving</ProcessPoliciesHref> : null}
        {row.can_cancel ? (
          <button type="button" className="secondary-action" disabled={busy} onClick={() => onCancel(row.job_uuid)}>
            Cancel
          </button>
        ) : null}
        {row.can_retry ? (
          <button type="button" className="secondary-action" disabled={busy} onClick={() => onRetry(row.job_uuid)}>
            Retry
          </button>
        ) : null}
        {decision?.can_save_extracted ? (
          <>
            {decision.requires_update_confirmation ? (
              <label className="pp-confirm">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(event) => setConfirmed(event.target.checked)}
                />
                I reviewed the differences and confirm updating the existing policy.
              </label>
            ) : null}
            <button
              type="button"
              className="primary-action"
              disabled={busy || (decision.requires_update_confirmation && !confirmed)}
              onClick={() => onSave(row, confirmed)}
            >
              Save to the Database
            </button>
          </>
        ) : null}
      </div>
    </article>
  );
}

export function ProcessPoliciesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const redirected = useRef(false);
  const uploadKey = useRef(crypto.randomUUID());
  const fileInputId = useId();
  const [files, setFiles] = useState<File[]>([]);
  const [policyType, setPolicyType] = useState("commercial_auto");
  const [forceRefresh, setForceRefresh] = useState(false);
  const [uploadNotice, setUploadNotice] = useState("");
  const page = Math.max(1, Number(searchParams.get("page") || "1") || 1);

  const options = useQuery({
    queryKey: ["process-policies", "options"],
    queryFn: ({ signal }) => getProcessPoliciesOptions(signal),
  });
  const queue = useQuery({
    queryKey: ["process-policies", "queue"],
    queryFn: ({ signal }) => getProcessPoliciesQueue(signal),
    refetchInterval: (query) => (query.state.data?.data.poll ? 2000 : false),
  });
  const runs = useQuery({
    queryKey: ["process-policies", "runs", page],
    queryFn: ({ signal }) => getProcessPoliciesRuns(page, signal),
  });

  const upload = useMutation({
    mutationFn: () =>
      uploadProcessPoliciesDocuments(files, {
        requestedPolicyType: policyType,
        forceRefresh,
        idempotencyKey: uploadKey.current,
      }),
    onSuccess: (response) => {
      uploadKey.current = crypto.randomUUID();
      setFiles([]);
      const { uploaded_count, error_count, job_uuids } = response.data;
      setUploadNotice(
        error_count
          ? `Uploaded ${uploaded_count} document(s); ${error_count} failed.`
          : `Uploaded ${uploaded_count} document(s).`,
      );
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
      if (uploaded_count === 1 && error_count === 0 && job_uuids[0]) {
        void navigate(`/policies/process/jobs/${job_uuids[0]}`);
      }
    },
  });

  const cancel = useMutation({
    mutationFn: (jobUuid: string) => cancelProcessPoliciesJob(jobUuid),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] }),
  });
  const retry = useMutation({
    mutationFn: (jobUuid: string) => retryProcessPoliciesJob(jobUuid, crypto.randomUUID()),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
      void navigate(`/policies/process/jobs/${response.data.job_uuid}`);
    },
  });
  const saveExtracted = useMutation({
    mutationFn: ({
      row,
      confirmed,
    }: {
      row: ProcessPoliciesQueueRow;
      confirmed: boolean;
    }) =>
      saveExtractedProcessPoliciesJob(
        row.job_uuid,
        {
          duplicate_action: row.decision?.has_existing_policy ? "update_existing" : undefined,
          confirm_existing_update: confirmed,
        },
        row.decision?.save_idempotency_key || crypto.randomUUID(),
      ),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
      if (response.data.next_job_uuid) {
        void navigate(`/policies/process/jobs/${response.data.next_job_uuid}`);
      }
    },
  });

  const errors = [options.error, queue.error, runs.error, upload.error, cancel.error, retry.error, saveExtracted.error];
  const authenticationError = errors.find((error) => error instanceof ApiError && error.status === 401) as ApiError | undefined;
  const forbiddenError = errors.find((error) => error instanceof ApiError && error.status === 403) as ApiError | undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to reopen Process Policies." reference={authenticationError.correlationId} />;
  }
  if (forbiddenError) {
    return <RouteState title="You cannot process policies." message="Your account does not have policy write access." reference={forbiddenError.correlationId} />;
  }

  const optionsData = options.data?.data;
  const queueData = queue.data?.data;
  const runsData = runs.data?.data;
  const busy = upload.isPending || cancel.isPending || retry.isPending || saveExtracted.isPending;

  return (
    <main id="main-content" className="pp-page" tabIndex={-1}>
      <nav className="pp-breadcrumb" aria-label="Breadcrumb">
        <Link to="/">Workspace</Link>
        <span>/</span>
        <span>Process Policies</span>
      </nav>
      <header className="pp-page-header">
        <div>
          <p>Workflow</p>
          <h1>Process Policies</h1>
          <span>Upload PDFs, monitor durable extraction jobs, and save ready documents.</span>
        </div>
        <div className="pp-header-actions">
          <Link className="secondary-action" to="/policies/process/manual">Manual entry</Link>
          <button
            type="button"
            className="secondary-action"
            onClick={() => {
              void Promise.all([
                options.refetch(),
                queue.refetch(),
                runs.refetch(),
              ]);
            }}
          >
            Refresh
          </button>
        </div>
      </header>

      {options.isError ? <SectionError title="Upload options unavailable" error={options.error} retry={() => void options.refetch()} /> : null}
      {optionsData ? (
        <section className="pp-upload" aria-labelledby="pp-upload-heading">
          <div className="pp-section-heading">
            <h2 id="pp-upload-heading">Upload &amp; extract</h2>
            <p>{optionsData.note}</p>
          </div>
          {!optionsData.extraction_enabled ? (
            <p className="pp-warning" role="status">Durable web upload is disabled.</p>
          ) : (
            <form
              className="pp-upload-form"
              onSubmit={(event) => {
                event.preventDefault();
                if (!files.length) return;
                upload.mutate();
              }}
            >
              <label className="pp-field" htmlFor={fileInputId}>
                PDF documents
                <input
                  id={fileInputId}
                  type="file"
                  accept="application/pdf,.pdf"
                  multiple
                  onChange={(event) => setFiles(Array.from(event.target.files ?? []))}
                />
              </label>
              <label className="pp-field">
                Policy type
                <select value={policyType} onChange={(event) => setPolicyType(event.target.value)}>
                  {optionsData.policy_type_options.map((option) => (
                    <option key={option.value || "auto"} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="pp-confirm">
                <input
                  type="checkbox"
                  checked={forceRefresh}
                  onChange={(event) => setForceRefresh(event.target.checked)}
                />
                Force refresh extraction cache
              </label>
              {files.length ? <p className="pp-summary">{files.length} file(s) selected</p> : null}
              {uploadNotice ? <p className="pp-success" role="status">{uploadNotice}</p> : null}
              {upload.isError ? (
                <p className="pp-error-text" role="alert">
                  {upload.error instanceof ApiError ? upload.error.message : "Upload failed."}
                </p>
              ) : null}
              <button type="submit" className="primary-action" disabled={busy || !files.length}>
                {upload.isPending ? "Uploading…" : "Start extraction"}
              </button>
            </form>
          )}
        </section>
      ) : options.isPending ? (
        <div className="pp-skeleton" aria-hidden="true"><span /><span /><span /></div>
      ) : null}

      {queue.isError ? <SectionError title="Queue unavailable" error={queue.error} retry={() => void queue.refetch()} /> : null}
      {queueData ? (
        <section className="pp-queue" aria-labelledby="pp-queue-heading" aria-live="polite">
          <div className="pp-section-heading">
            <h2 id="pp-queue-heading">Recent uploads</h2>
            <p>{queueData.poll ? "Polling while jobs are in progress." : "Queue is idle."}</p>
          </div>
          {queueData.empty ? <p className="pp-empty">No recent uploads yet.</p> : null}
          {queueData.inflight.length ? (
            <div className="pp-queue-group">
              <h3>In progress</h3>
              {queueData.inflight.map((row) => (
                <QueueRow
                  key={row.job_uuid}
                  row={row}
                  busy={busy}
                  onCancel={(jobUuid) => cancel.mutate(jobUuid)}
                  onRetry={(jobUuid) => retry.mutate(jobUuid)}
                  onSave={(target, confirmed) => saveExtracted.mutate({ row: target, confirmed })}
                />
              ))}
            </div>
          ) : null}
          {queueData.decisions.length ? (
            <div className="pp-queue-group">
              <h3>Needs a decision</h3>
              {queueData.decisions.map((row) => (
                <QueueRow
                  key={row.job_uuid}
                  row={row}
                  busy={busy}
                  onCancel={(jobUuid) => cancel.mutate(jobUuid)}
                  onRetry={(jobUuid) => retry.mutate(jobUuid)}
                  onSave={(target, confirmed) => saveExtracted.mutate({ row: target, confirmed })}
                />
              ))}
            </div>
          ) : null}
          {queueData.recent.length ? (
            <div className="pp-queue-group">
              <h3>Completed</h3>
              {queueData.recent.map((row) => (
                <QueueRow
                  key={row.job_uuid}
                  row={row}
                  busy={busy}
                  onCancel={(jobUuid) => cancel.mutate(jobUuid)}
                  onRetry={(jobUuid) => retry.mutate(jobUuid)}
                  onSave={(target, confirmed) => saveExtracted.mutate({ row: target, confirmed })}
                />
              ))}
            </div>
          ) : null}
        </section>
      ) : queue.isPending ? (
        <div className="pp-skeleton" aria-hidden="true"><span /><span /></div>
      ) : null}

      {runs.isError ? <SectionError title="Extraction history unavailable" error={runs.error} retry={() => void runs.refetch()} /> : null}
      {runsData ? (
        <section className="pp-runs" aria-labelledby="pp-runs-heading">
          <div className="pp-section-heading">
            <h2 id="pp-runs-heading">Extraction history</h2>
            <p>{runsData.migration_note}</p>
          </div>
          {runsData.empty ? <p className="pp-empty">No extraction runs yet.</p> : (
            <div className="pp-table-wrap">
              <table className="pp-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Started</th>
                    <th>Document</th>
                    <th>Policy type</th>
                    <th>Model</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {runsData.items.map((row) => (
                    <tr key={row.id}>
                      <td data-label="Status">{row.status}</td>
                      <td data-label="Started">{row.started_at}</td>
                      <td data-label="Document">{row.document_type || "—"}</td>
                      <td data-label="Policy type">{row.policy_type || "—"}</td>
                      <td data-label="Model">{row.model || "—"}</td>
                      <td data-label="Detail">
                        <Link to={`/policies/process/runs/${row.id}?page=${page}`}>Open</Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="pp-pagination">
            <button
              type="button"
              className="secondary-action"
              disabled={!runsData.has_previous}
              onClick={() =>
                setSearchParams((current) => {
                  const next = new URLSearchParams(current);
                  next.set("page", String(page - 1));
                  return next;
                })
              }
            >
              Previous
            </button>
            <span>
              Page {runsData.page} of {runsData.total_pages} · {runsData.total_items} runs
            </span>
            <button
              type="button"
              className="secondary-action"
              disabled={!runsData.has_next}
              onClick={() =>
                setSearchParams((current) => {
                  const next = new URLSearchParams(current);
                  next.set("page", String(page + 1));
                  return next;
                })
              }
            >
              Next
            </button>
          </div>
        </section>
      ) : null}
    </main>
  );
}
