import { Link } from "react-router";

import type { ProcessPoliciesRunsData } from "../../api/schema.generated";

type Props = {
  runsData: ProcessPoliciesRunsData;
  page: number;
  onPageChange: (page: number) => void;
};

export function ProcessPoliciesRunsSection({ runsData, page, onPageChange }: Props) {
  return (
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
          onClick={() => onPageChange(page - 1)}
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
          onClick={() => onPageChange(page + 1)}
        >
          Next
        </button>
      </div>
    </section>
  );
}
