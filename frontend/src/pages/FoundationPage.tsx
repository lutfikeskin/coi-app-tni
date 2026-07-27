import type { SessionData } from "../api/schema.generated";

export function FoundationPage({ session, dashboardEnabled }: { session: SessionData; dashboardEnabled: boolean }) {
  return (
    <div className="workspace-page">
      <nav className="breadcrumbs" aria-label="Breadcrumb">
        <span>Workspace</span>
        <span aria-hidden="true">›</span>
        <span>React foundation</span>
      </nav>
      <section className="workspace-intro" aria-labelledby="workspace-title">
        <div>
          <h1 id="workspace-title">Application shell is ready.</h1>
          <p>
            The shared React workspace is connected to FastAPI. Each destination opens
            its complete current workflow until that page receives its bounded React migration.
          </p>
        </div>
        <a className="primary-action" href={dashboardEnabled ? "/app/dashboard" : "/dashboard"}>Open Dashboard</a>
      </section>
      <dl className="workspace-summary">
        <div>
          <dt>Signed in</dt>
          <dd>{session.email}</dd>
        </div>
        <div>
          <dt>Role</dt>
          <dd>{session.role === "admin" ? "Admin" : "Operator"}</dd>
        </div>
        <div>
          <dt>Enabled workflow</dt>
          <dd>Application shell</dd>
        </div>
      </dl>
    </div>
  );
}
