import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  ApiError,
  cancelProcessPoliciesJob,
  getProcessPoliciesJob,
  retryProcessPoliciesJob,
  saveExtractedProcessPoliciesJob,
} from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";
import { ProcessPoliciesHref } from "./reviewLinks";

export function ProcessPoliciesJobPage() {
  const { jobUuid = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const redirected = useRef(false);
  const [confirmed, setConfirmed] = useState(false);

  const job = useQuery({
    queryKey: ["process-policies", "job", jobUuid],
    queryFn: ({ signal }) => getProcessPoliciesJob(jobUuid, signal),
    enabled: Boolean(jobUuid),
    refetchInterval: (query) => (query.state.data?.data.poll ? 1000 : false),
  });

  const cancel = useMutation({
    mutationFn: () => cancelProcessPoliciesJob(jobUuid),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
      void navigate("/policies/process");
    },
  });
  const retry = useMutation({
    mutationFn: () => retryProcessPoliciesJob(jobUuid, crypto.randomUUID()),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
      void navigate(`/policies/process/jobs/${response.data.job_uuid}`);
    },
  });
  const saveExtracted = useMutation({
    mutationFn: () => {
      const decision = job.data?.data.decision;
      return saveExtractedProcessPoliciesJob(
        jobUuid,
        {
          duplicate_action: decision?.has_existing_policy ? "update_existing" : undefined,
          confirm_existing_update: confirmed,
        },
        decision?.save_idempotency_key || crypto.randomUUID(),
      );
    },
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
      if (response.data.next_job_uuid) {
        void navigate(`/policies/process/jobs/${response.data.next_job_uuid}`);
        return;
      }
      void navigate("/policies/process");
    },
  });

  const errors = [job.error, cancel.error, retry.error, saveExtracted.error];
  const authenticationError = errors.find((error) => error instanceof ApiError && error.status === 401) as ApiError | undefined;
  const forbiddenError = errors.find((error) => error instanceof ApiError && error.status === 403) as ApiError | undefined;
  const notFoundError = errors.find((error) => error instanceof ApiError && error.status === 404) as ApiError | undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to reopen this job." reference={authenticationError.correlationId} />;
  }
  if (forbiddenError) {
    return <RouteState title="You cannot open this job." message="Your account does not have policy write access." reference={forbiddenError.correlationId} />;
  }
  if (notFoundError) {
    return <RouteState title="Extraction job not found." message="Return to Process Policies and choose another upload." action={{ label: "Back to queue", onClick: () => void navigate("/policies/process") }} />;
  }

  const data = job.data?.data;
  const decision = data?.decision;
  const busy = cancel.isPending || retry.isPending || saveExtracted.isPending;

  return (
    <main id="main-content" className="pp-page" tabIndex={-1}>
      <nav className="pp-breadcrumb" aria-label="Breadcrumb">
        <Link to="/policies/process">Process Policies</Link>
        <span>/</span>
        <span>Job</span>
      </nav>
      {job.isPending ? <div className="pp-skeleton" aria-hidden="true"><span /><span /><span /></div> : null}
      {job.isError ? (
        <section className="pp-section-error" aria-live="polite">
          <strong>Job status unavailable</strong>
          <button type="button" className="secondary-action" onClick={() => void job.refetch()}>Retry</button>
        </section>
      ) : null}
      {data ? (
        <section className="pp-job" aria-labelledby="pp-job-heading">
          <header className="pp-page-header">
            <div>
              <p>Extraction job</p>
              <h1 id="pp-job-heading">{data.filename}</h1>
              <span>{data.note}</span>
            </div>
            <span className={`pp-status pp-status-${data.status}`}>{data.status_label}</span>
          </header>
          <dl className="pp-job-meta">
            <div><dt>Attempts</dt><dd>{data.attempt_count}</dd></div>
            <div><dt>Finished</dt><dd>{data.finished_at || "—"}</dd></div>
            {data.error_code ? <div><dt>Error code</dt><dd>{data.error_code}</dd></div> : null}
          </dl>
          {data.error_message ? <p className="pp-error-text">{data.error_message}</p> : null}
          {data.action_error ? <p className="pp-error-text">{data.action_error}</p> : null}
          {data.retry_unavailable_reason ? <p className="pp-warning">{data.retry_unavailable_reason}</p> : null}
          {decision?.completion_message ? <p>{decision.completion_message}</p> : null}
          {decision?.completion_warning ? (
            <p className={decision.requires_update_confirmation ? "pp-warning" : "pp-success"}>
              {decision.completion_warning}
            </p>
          ) : null}
          {decision?.diff_rows && decision.diff_rows.length > 0 ? (
            <details className="pp-diff-disclosure" open>
              <summary>
                <span>View differences</span>
                <span>{decision.diff_rows.length} changed field{decision.diff_rows.length === 1 ? "" : "s"}</span>
              </summary>
              <div className="pp-table-wrap">
                <table className="pp-diff-table">
                  <thead>
                    <tr><th>Field</th><th>Database</th><th>Review value</th></tr>
                  </thead>
                  <tbody>
                    {decision.diff_rows.map((diff) => (
                      <tr key={diff.field} className={`pp-diff-${diff.change_kind}`}>
                        <td data-label="Field">{diff.label}</td>
                        <td data-label="Database" className="pp-diff-value">{diff.database_value}</td>
                        <td data-label="Review value" className="pp-diff-value">{diff.extracted_value}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}
          <div className="pp-row-actions">
            <Link className="secondary-action" to="/policies/process">Back to queue</Link>
            {data.review_href ? <ProcessPoliciesHref className="secondary-action" href={data.review_href}>Review before Saving</ProcessPoliciesHref> : null}
            {data.run_href ? <Link className="secondary-action" to={data.run_href.replace(/^\/app/, "")}>Open extraction run</Link> : null}
            {data.poll || data.status === "queued" || data.status === "running" ? (
              <button type="button" className="secondary-action" disabled={busy} onClick={() => cancel.mutate()}>
                Cancel
              </button>
            ) : null}
            {data.can_retry ? (
              <button type="button" className="secondary-action" disabled={busy} onClick={() => retry.mutate()}>
                Retry
              </button>
            ) : null}
            {decision?.can_save_extracted ? (
              <>
                {decision.requires_update_confirmation ? (
                  <label className="pp-confirm">
                    <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
                    I reviewed the differences and confirm updating the existing policy.
                  </label>
                ) : null}
                <button
                  type="button"
                  className="primary-action"
                  disabled={busy || (decision.requires_update_confirmation && !confirmed)}
                  onClick={() => saveExtracted.mutate()}
                >
                  Save to the Database
                </button>
              </>
            ) : null}
          </div>
        </section>
      ) : null}
    </main>
  );
}
