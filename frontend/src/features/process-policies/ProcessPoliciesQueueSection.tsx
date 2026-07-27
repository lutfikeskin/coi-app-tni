import { useState } from "react";
import { Link } from "react-router";

import { type ProcessPoliciesQueueRow } from "../../api/client";
import type { ProcessPoliciesQueueData } from "../../api/schema.generated";
import { ProcessPoliciesHref } from "./reviewLinks";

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
        <details className="pp-diff-disclosure">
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

export function ProcessPoliciesQueueSection({
  queueData,
  busy,
  onCancel,
  onRetry,
  onSave,
}: {
  queueData: ProcessPoliciesQueueData;
  busy: boolean;
  onCancel: (jobUuid: string) => void;
  onRetry: (jobUuid: string) => void;
  onSave: (row: ProcessPoliciesQueueRow, confirmed: boolean) => void;
}) {
  return (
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
            <QueueRow key={row.job_uuid} row={row} busy={busy} onCancel={onCancel} onRetry={onRetry} onSave={onSave} />
          ))}
        </div>
      ) : null}
      {queueData.decisions.length ? (
        <div className="pp-queue-group">
          <h3>Needs a decision</h3>
          {queueData.decisions.map((row) => (
            <QueueRow key={row.job_uuid} row={row} busy={busy} onCancel={onCancel} onRetry={onRetry} onSave={onSave} />
          ))}
        </div>
      ) : null}
      {queueData.recent.length ? (
        <div className="pp-queue-group">
          <h3>Completed</h3>
          {queueData.recent.map((row) => (
            <QueueRow key={row.job_uuid} row={row} busy={busy} onCancel={onCancel} onRetry={onRetry} onSave={onSave} />
          ))}
        </div>
      ) : null}
    </section>
  );
}
