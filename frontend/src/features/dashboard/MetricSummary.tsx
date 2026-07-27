import type { DashboardMetricsData } from "../../api/schema.generated";
import { SectionSkeleton } from "./DashboardSection";

const integerFormatter = new Intl.NumberFormat("en-US");
const currencyFormatter = new Intl.NumberFormat("en-US", {
  currency: "USD",
  maximumFractionDigits: 0,
  style: "currency",
});

export function MetricSummary({ data, pending }: { data?: DashboardMetricsData; pending: boolean }) {
  if (pending && !data) {
    return <div className="dashboard-metrics"><SectionSkeleton rows={5} /></div>;
  }
  const metrics = [
    ["Total policies", integerFormatter.format(data?.total_policies ?? 0), "All recorded policies"],
    ["Active policies", integerFormatter.format(data?.active_policies ?? 0), "Currently in force"],
    ["Covered vehicles", integerFormatter.format(data?.total_vehicles ?? 0), "Across the portfolio"],
    ["Recorded premium", currencyFormatter.format(data?.total_premium ?? 0), "Parsed policy records"],
    ["Expiring ≤ 30 d", integerFormatter.format(data?.expiring_soon_count ?? 0), "Immediate review queue"],
  ] as const;

  return (
    <dl className="dashboard-metrics" aria-label="Portfolio summary">
      {metrics.map(([label, value, detail], index) => (
        <div key={label} className={index === metrics.length - 1 ? "is-urgent" : ""}>
          <dt>{label}</dt>
          <dd>{value}</dd>
          <span>{detail}</span>
        </div>
      ))}
    </dl>
  );
}
