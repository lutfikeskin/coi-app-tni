import { useEffect, useRef } from "react";
import { useQueries } from "@tanstack/react-query";
import { Route, Routes } from "react-router";

import { ApiError, getSession, getShell } from "./api/client";
import { AppShell } from "./app/AppShell";
import { RouteState } from "./app/RouteState";
import { redirectToSignIn } from "./app/auth";
import { DashboardPage } from "./features/dashboard/DashboardPage";
import { CustomerDetailPage } from "./features/database/CustomerDetailPage";
import { CustomerListPage } from "./features/database/CustomerListPage";
import { DatabaseLayout } from "./features/database/DatabaseLayout";
import { PolicyDetailPage } from "./features/database/PolicyDetailPage";
import { PolicyEditorPage } from "./features/database/PolicyEditorPage";
import { PolicyListPage } from "./features/database/PolicyListPage";
import { ReportsPage } from "./features/database/ReportsPage";
import { TelemetryPage } from "./features/telemetry/TelemetryPage";
import { AuditLogPage } from "./features/audit/AuditLogPage";
import { ManualEntryPage } from "./features/process-policies/ManualEntryPage";
import { ProcessPoliciesJobPage } from "./features/process-policies/ProcessPoliciesJobPage";
import { ProcessPoliciesPage } from "./features/process-policies/ProcessPoliciesPage";
import { ProcessPoliciesReviewPage } from "./features/process-policies/ProcessPoliciesReviewPage";
import { ProcessPoliciesRunPage } from "./features/process-policies/ProcessPoliciesRunPage";
import { CreateCoiPage } from "./features/create-coi/CreateCoiPage";
import { FoundationPage } from "./pages/FoundationPage";
import { NotFoundPage } from "./pages/NotFoundPage";

function LoadingState() {
  return (
    <main id="main-content" className="shell-loading" tabIndex={-1} aria-live="polite">
      <div className="loading-brand" aria-hidden="true">P</div>
      <div className="loading-copy">
        <span />
        <span />
      </div>
      <p>Opening your secure workspace…</p>
    </main>
  );
}

export function App() {
  const redirected = useRef(false);
  const [session, shell] = useQueries({
    queries: [
      {
        queryKey: ["session"],
        queryFn: ({ signal }) => getSession(signal),
      },
      {
        queryKey: ["shell"],
        queryFn: ({ signal }) => getShell(signal),
      },
    ],
  });

  const authenticationError = [session.error, shell.error].find(
    (candidate) => candidate instanceof ApiError && candidate.status === 401,
  );
  const error = authenticationError ?? session.error ?? shell.error;

  useEffect(() => {
    if (
      !redirected.current &&
      error instanceof ApiError &&
      error.status === 401
    ) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [error]);

  if (session.isPending || shell.isPending) {
    return <LoadingState />;
  }

  if (error) {
    if (error instanceof ApiError && error.status === 401) {
      return (
        <RouteState
          title="Redirecting to sign in…"
          message="Your session is no longer valid. Opening the sign-in page."
          reference={error.correlationId}
        />
      );
    }
    if (error instanceof ApiError && error.status === 403) {
      return (
        <RouteState
          title="You do not have access to this workspace."
          message="Your account is signed in, but the requested shell state is not permitted."
          reference={error.correlationId}
        />
      );
    }
    return (
      <RouteState
        title="The workspace could not be opened."
        message="The server did not return the application shell. Try the request again."
        reference={error instanceof ApiError ? error.correlationId : undefined}
        action={{
          label: "Try again",
          onClick: () => {
            void Promise.all([session.refetch(), shell.refetch()]);
          },
        }}
      />
    );
  }

  if (!session.data || !shell.data) {
    return (
      <RouteState
        title="The workspace response was incomplete."
        message="Try again. If the problem continues, contact an administrator."
        action={{
          label: "Try again",
          onClick: () => {
            void Promise.all([session.refetch(), shell.refetch()]);
          },
        }}
      />
    );
  }

  const sessionData = session.data.data;
  const shellData = shell.data.data;
  const dashboardEnabled = sessionData.enabled_workflows.includes("dashboard");
  const databaseEnabled = sessionData.enabled_workflows.includes("database");
  const telemetryEnabled = sessionData.enabled_workflows.includes("telemetry");
  const auditEnabled = sessionData.enabled_workflows.includes("audit-log");
  const processPoliciesEnabled = sessionData.enabled_workflows.includes("process-policies");
  const createCoiEnabled = sessionData.enabled_workflows.includes("create-coi");
  const canWritePolicies = sessionData.capabilities.includes("policy.write");
  const canDeletePolicies = sessionData.capabilities.includes("policy.delete");

  return (
    <AppShell session={sessionData} shell={shellData}>
      <Routes>
        <Route index element={<FoundationPage session={sessionData} dashboardEnabled={dashboardEnabled} />} />
        {dashboardEnabled ? <Route path="dashboard" element={<DashboardPage session={sessionData} />} /> : null}
        {databaseEnabled ? <Route path="database" element={<DatabaseLayout><PolicyListPage /></DatabaseLayout>} /> : null}
        {databaseEnabled ? <Route path="database/policies" element={<DatabaseLayout><PolicyListPage /></DatabaseLayout>} /> : null}
        {databaseEnabled ? <Route path="database/policies/:policyId" element={<DatabaseLayout><PolicyDetailPage canWrite={canWritePolicies} createCoiEnabled={createCoiEnabled} /></DatabaseLayout>} /> : null}
        {databaseEnabled && canWritePolicies ? <Route path="database/policies/:policyId/edit" element={<DatabaseLayout><PolicyEditorPage canDelete={canDeletePolicies} /></DatabaseLayout>} /> : null}
        {databaseEnabled ? <Route path="database/customers" element={<DatabaseLayout><CustomerListPage /></DatabaseLayout>} /> : null}
        {databaseEnabled ? <Route path="database/customers/:customerId" element={<DatabaseLayout><CustomerDetailPage canWrite={canWritePolicies} /></DatabaseLayout>} /> : null}
        {databaseEnabled ? <Route path="database/reports" element={<DatabaseLayout><ReportsPage session={sessionData} /></DatabaseLayout>} /> : null}
        {telemetryEnabled ? <Route path="telemetry" element={<TelemetryPage />} /> : null}
        {auditEnabled ? <Route path="audit-log" element={<AuditLogPage />} /> : null}
        {processPoliciesEnabled ? <Route path="policies/process" element={<ProcessPoliciesPage />} /> : null}
        {processPoliciesEnabled ? <Route path="policies/process/manual" element={<ManualEntryPage />} /> : null}
        {processPoliciesEnabled ? <Route path="policies/process/jobs/:jobUuid" element={<ProcessPoliciesJobPage />} /> : null}
        {processPoliciesEnabled ? <Route path="policies/process/jobs/:jobUuid/review" element={<ProcessPoliciesReviewPage />} /> : null}
        {processPoliciesEnabled ? <Route path="policies/process/runs/:runId" element={<ProcessPoliciesRunPage />} /> : null}
        {createCoiEnabled ? <Route path="coi/create" element={<CreateCoiPage />} /> : null}
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </AppShell>
  );
}
