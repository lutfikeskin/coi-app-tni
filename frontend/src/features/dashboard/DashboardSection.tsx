import type { ReactNode } from "react";

type DashboardSectionProps = {
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  error?: Error | null;
  label?: string;
  onRetry?: () => void;
  title: string;
};

export function DashboardSection({
  action,
  children,
  className = "",
  error,
  label,
  onRetry,
  title,
}: DashboardSectionProps) {
  return (
    <section className={`dashboard-panel ${className}`.trim()} aria-labelledby={`dashboard-${title.replaceAll(" ", "-").toLowerCase()}`}>
      <header className="dashboard-panel-header">
        <div>
          {label ? <p>{label}</p> : null}
          <h2 id={`dashboard-${title.replaceAll(" ", "-").toLowerCase()}`}>{title}</h2>
        </div>
        {action}
      </header>
      {error ? (
        <div className="dashboard-section-error" role="alert">
          <strong>This section could not be loaded.</strong>
          <span>Your other dashboard data is still available.</span>
          {onRetry ? <button type="button" onClick={onRetry}>Try again</button> : null}
        </div>
      ) : children}
    </section>
  );
}

export function SectionSkeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="dashboard-skeleton" aria-label="Loading section" aria-busy="true">
      {Array.from({ length: rows }, (_, index) => <span key={index} />)}
    </div>
  );
}
