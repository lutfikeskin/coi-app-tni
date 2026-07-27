import { useState } from "react";

import type { DashboardExpirationsData, DashboardPolicyItem } from "../../api/schema.generated";
import { DashboardSection, SectionSkeleton } from "./DashboardSection";

const dateFormatter = new Intl.DateTimeFormat("en-US", { day: "numeric", month: "short", year: "numeric" });

function PolicyRows({ items, databaseBase }: { items: DashboardPolicyItem[]; databaseBase: string }) {
  if (items.length === 0) {
    return <p className="dashboard-empty">No policies are in this expiration window.</p>;
  }
  return (
    <div className="dashboard-table-wrap">
      <table className="dashboard-table">
        <thead><tr><th>Policy</th><th>Insured</th><th>Carrier</th><th>Expiration</th><th>Days</th></tr></thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id}>
              <td data-label="Policy"><a href={`${databaseBase}/${item.id}${databaseBase.startsWith("/app/") ? "" : "?back=/app/dashboard"}`}>{item.policy_number || "No policy number"}</a></td>
              <td data-label="Insured">{item.insured_name}</td>
              <td data-label="Carrier">{item.carrier_name ?? "Not recorded"}</td>
              <td data-label="Expiration">{item.expiration_date ? dateFormatter.format(new Date(`${item.expiration_date}T00:00:00`)) : "Not recorded"}</td>
              <td data-label="Days"><span className="expiration-status">{item.days_until_expiration ?? "—"}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ExpirationTable({
  data,
  error,
  pending,
  onRetry,
  databaseBase,
}: {
  data?: DashboardExpirationsData;
  error: Error | null;
  pending: boolean;
  onRetry: () => void;
  databaseBase: string;
}) {
  const [group, setGroup] = useState<"soon" | "later">("soon");
  const selected = group === "soon" ? data?.within_30_days : data?.days_31_to_60;
  return (
    <DashboardSection
      title="Expiring policies"
      className="expiration-panel"
      error={error}
      onRetry={onRetry}
      action={<a href={`${databaseBase}?sort=expiration_asc`}>View all</a>}
    >
      <div className="expiration-tabs" role="group" aria-label="Expiration window">
        <button type="button" className={group === "soon" ? "is-active" : ""} aria-pressed={group === "soon"} onClick={() => setGroup("soon")}>Within 30 days <span>{data?.within_30_days.total_items ?? 0}</span></button>
        <button type="button" className={group === "later" ? "is-active" : ""} aria-pressed={group === "later"} onClick={() => setGroup("later")}>31–60 days <span>{data?.days_31_to_60.total_items ?? 0}</span></button>
      </div>
      {pending && !data ? <SectionSkeleton rows={5} /> : <PolicyRows items={selected?.items ?? []} databaseBase={databaseBase} />}
    </DashboardSection>
  );
}
