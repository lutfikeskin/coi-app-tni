import type { DashboardAnalyticsData, DashboardBreakdownItem } from "../../api/schema.generated";
import { DashboardSection, SectionSkeleton } from "./DashboardSection";

function maximum(items: DashboardBreakdownItem[]): number {
  return items.reduce((current, item) => Math.max(current, item.count), 0);
}

export function PortfolioBreakdown({
  data,
  error,
  pending,
  onRetry,
}: {
  data?: DashboardAnalyticsData;
  error: Error | null;
  pending: boolean;
  onRetry: () => void;
}) {
  const carrierMaximum = maximum(data?.carrier_distribution ?? []);
  const timelineMaximum = maximum(data?.expiration_timeline ?? []);
  return (
    <DashboardSection title="Portfolio overview" error={error} onRetry={onRetry}>
      {pending && !data ? <SectionSkeleton rows={6} /> : (
        <div className="portfolio-breakdowns">
          <div className="carrier-breakdown">
            <h3>Policies by carrier</h3>
            {data?.carrier_distribution.length ? data.carrier_distribution.map((item) => (
              <div className="magnitude-row" key={item.label}>
                <span title={item.label}>{item.label}</span>
                <div><i style={{ width: `${carrierMaximum ? (item.count / carrierMaximum) * 100 : 0}%` }} /></div>
                <strong>{item.count}</strong>
              </div>
            )) : <p className="dashboard-empty">No carrier data is available.</p>}
          </div>
          <div className="timeline-breakdown">
            <h3>Expiration timeline</h3>
            {data?.expiration_timeline.some((item) => item.count > 0) ? (
              <div className="timeline-bars" aria-label="Policy expirations over the next six months">
                {data.expiration_timeline.map((item) => (
                  <div key={item.label}>
                    <span>{item.count}</span>
                    <i style={{ height: `${timelineMaximum ? Math.max((item.count / timelineMaximum) * 100, item.count ? 8 : 0) : 0}%` }} />
                    <small>{item.label.split(" ")[0]}</small>
                  </div>
                ))}
              </div>
            ) : <p className="dashboard-empty">No policies expire in the next six months.</p>}
          </div>
        </div>
      )}
    </DashboardSection>
  );
}
