import type { DashboardActivityData } from "../../api/schema.generated";
import { DashboardSection, SectionSkeleton } from "./DashboardSection";

const dateFormatter = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

export function ActivityList({
  data,
  error,
  pending,
  onRetry,
  databaseBase,
}: {
  data?: DashboardActivityData;
  error: Error | null;
  pending: boolean;
  onRetry: () => void;
  databaseBase: string;
}) {
  return (
    <DashboardSection title="Recent policy activity" error={error} onRetry={onRetry} action={<a href={databaseBase}>View all</a>}>
      {pending && !data ? <SectionSkeleton rows={5} /> : data?.items.length ? (
        <div className="dashboard-table-wrap"><table className="dashboard-table activity-table">
          <thead><tr><th>Policy</th><th>Insured</th><th>Carrier</th><th>Status</th><th>Updated</th></tr></thead>
          <tbody>{data.items.map((item) => <tr key={item.id}>
            <td data-label="Policy"><a href={`${databaseBase}/${item.id}${databaseBase.startsWith("/app/") ? "" : "?back=/app/dashboard"}`}>{item.policy_number || "No policy number"}</a></td>
            <td data-label="Insured">{item.insured_name}</td>
            <td data-label="Carrier">{item.carrier_name ?? "Not recorded"}</td>
            <td data-label="Status"><span className="policy-status">{item.status.replaceAll("_", " ")}</span></td>
            <td data-label="Updated">{dateFormatter.format(new Date(item.updated_at))}</td>
          </tr>)}</tbody>
        </table></div>
      ) : <p className="dashboard-empty">No policy activity has been recorded yet.</p>}
    </DashboardSection>
  );
}
