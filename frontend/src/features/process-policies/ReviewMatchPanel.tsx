import { Link } from "react-router";

import type { ProcessPoliciesReviewData } from "../../api/client";
import type {
  ProcessPoliciesReviewDiffRow,
  ProcessPoliciesReviewRelatedPolicy,
} from "../../api/schema.generated";

type Props = {
  display: ProcessPoliciesReviewData;
  busy: boolean;
  duplicateAction: string;
  confirmExistingUpdate: boolean;
  commercialOwnerName: string;
  relatedPolicyId: number | null;
  onConfirmCustomer: () => void;
  onDenyCustomer: () => void;
  onCommercialOwnerName: (value: string) => void;
  onDuplicateAction: (value: string) => void;
  onConfirmExistingUpdate: (value: boolean) => void;
  onRelatedPolicy: (policyId: number, relationshipType: string) => void;
};

export function ReviewMatchPanel({
  display,
  busy,
  duplicateAction,
  confirmExistingUpdate,
  commercialOwnerName,
  relatedPolicyId,
  onConfirmCustomer,
  onDenyCustomer,
  onCommercialOwnerName,
  onDuplicateAction,
  onConfirmExistingUpdate,
  onRelatedPolicy,
}: Props) {
  const diffRows = (display.diff_rows ?? []).filter((row: ProcessPoliciesReviewDiffRow) => row.change_kind !== "unchanged");
  const relatedPolicies = display.related_policies ?? [];
  if (!display.customer_match && !display.duplicate && relatedPolicies.length === 0) return null;

  const matchHeading = display.duplicate?.is_noop
    ? "Policy already up to date"
    : display.duplicate?.has_existing_policy
      ? "Existing policy found"
      : "Customer matching";
  const matchSummary =
    display.duplicate?.message
    || display.duplicate?.outcome_label
    || display.customer_match?.reason
    || "Confirm the customer and save decision before writing policy history.";
  const changeCount = display.duplicate?.change_count || diffRows.length;

  return (
    <section className="pp-match-panel" aria-labelledby="pp-match-heading">
      <div className="pp-match-heading">
        <div>
          <h3 id="pp-match-heading">{matchHeading}</h3>
          <p className="pp-summary">{matchSummary}</p>
        </div>
        {display.duplicate?.existing_policy_id ? (
          <Link className="secondary-action" to={`/database/policies/${display.duplicate.existing_policy_id}`}>
            Open policy
          </Link>
        ) : null}
      </div>

      {display.duplicate?.is_noop ? (
        <p className="pp-success" role="status">
          Saving acknowledges the exact match without writing policy history.
        </p>
      ) : null}

      {diffRows.length ? (
        <details className="pp-diff-disclosure">
          <summary>
            <span>View differences</span>
            <span>{changeCount} changed field{changeCount === 1 ? "" : "s"}</span>
          </summary>
          <div className="pp-table-wrap">
            <table className="pp-diff-table">
              <thead>
                <tr>
                  <th>Field</th>
                  <th>Database</th>
                  <th>Review value</th>
                </tr>
              </thead>
              <tbody>
                {diffRows.map((row) => (
                  <tr key={row.field} className={`pp-diff-${row.change_kind}`}>
                    <td data-label="Field">{row.label}</td>
                    <td data-label="Database" className="pp-diff-value">{row.database_value || "—"}</td>
                    <td data-label="Review value" className="pp-diff-value">{row.edited_value || row.extracted_value || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}

      {display.customer_match ? (
        <div className="pp-customer-match">
          <div className="pp-customer-match-status">
            <strong>{display.customer_match.customer_name || "No customer matched"}</strong>
            <span className={`pp-match-badge pp-match-badge-${(display.customer_match.confidence || "none").toLowerCase()}`}>
              {display.customer_match.confidence || "none"}
            </span>
          </div>
          {display.customer_match.reason ? <p className="pp-summary">{display.customer_match.reason}</p> : null}
          {display.customer_match.needs_confirm ? (
            <div className="pp-row-actions">
              <button type="button" className="secondary-action" disabled={busy} onClick={onConfirmCustomer}>
                Confirm customer
              </button>
              <button type="button" className="secondary-action" disabled={busy} onClick={onDenyCustomer}>
                Different person
              </button>
            </div>
          ) : null}
          <label className="pp-field">
            Commercial owner name <span className="pp-optional">(optional)</span>
            <input
              value={commercialOwnerName}
              disabled={busy}
              onChange={(event) => onCommercialOwnerName(event.target.value)}
            />
          </label>
        </div>
      ) : null}

      {display.duplicate?.has_existing_policy ? (
        <fieldset className="pp-duplicate-fieldset">
          <legend>Save as</legend>
          <label className="pp-confirm">
            <input
              type="radio"
              name="duplicate_action"
              checked={duplicateAction === "update_existing"}
              onChange={() => onDuplicateAction("update_existing")}
            />
            Update existing policy
            {display.duplicate.existing_policy_number ? ` ${display.duplicate.existing_policy_number}` : ""}
          </label>
          {display.duplicate.create_new_allowed ? (
            <label className="pp-confirm">
              <input
                type="radio"
                name="duplicate_action"
                checked={duplicateAction === "create_new"}
                onChange={() => onDuplicateAction("create_new")}
              />
              Create as new policy
            </label>
          ) : (
            <p className="pp-summary">Edit the incoming policy number first to create a separate policy.</p>
          )}
          {!display.duplicate.is_noop ? (
            <label className="pp-confirm">
              <input
                type="checkbox"
                checked={confirmExistingUpdate}
                onChange={(event) => onConfirmExistingUpdate(event.target.checked)}
              />
              Confirm update to existing policy
              {display.duplicate.existing_policy_number ? ` ${display.duplicate.existing_policy_number}` : ""}
            </label>
          ) : null}
        </fieldset>
      ) : null}

      {relatedPolicies.length ? (
        <details className="pp-related-disclosure">
          <summary>
            <span>Related policy suggestions</span>
            <span>{relatedPolicies.length}</span>
          </summary>
          <div className="pp-queue-group">
            {relatedPolicies.map((item: ProcessPoliciesReviewRelatedPolicy) => (
              <label className="pp-queue-row" key={item.policy_id}>
                <input
                  type="radio"
                  name="related_policy"
                  checked={relatedPolicyId === item.policy_id}
                  onChange={() => onRelatedPolicy(item.policy_id, item.relationship_type)}
                />
                <span>
                  <strong>{item.relationship_label}</strong>
                  <p className="pp-summary">
                    {item.policy_number || item.policy_id} · {item.insured_name} · {item.carrier_name}
                    {item.score_percent ? ` · ${item.score_percent}` : ""}
                  </p>
                </span>
              </label>
            ))}
          </div>
        </details>
      ) : null}
    </section>
  );
}
