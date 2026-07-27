import { useEffect, useRef } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { useQuery } from "@tanstack/react-query";

import { ApiError, getProcessPoliciesRun } from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";

export function ProcessPoliciesRunPage() {
  const { runId = "" } = useParams();
  const [searchParams] = useSearchParams();
  const page = Math.max(1, Number(searchParams.get("page") || "1") || 1);
  const redirected = useRef(false);
  const numericId = Number(runId);

  const run = useQuery({
    queryKey: ["process-policies", "run", numericId, page],
    queryFn: ({ signal }) => getProcessPoliciesRun(numericId, page, signal),
    enabled: Number.isInteger(numericId) && numericId > 0,
  });

  const authenticationError =
    run.error instanceof ApiError && run.error.status === 401 ? run.error : undefined;
  const forbiddenError =
    run.error instanceof ApiError && run.error.status === 403 ? run.error : undefined;
  const notFoundError =
    run.error instanceof ApiError && run.error.status === 404 ? run.error : undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to open this extraction run." reference={authenticationError.correlationId} />;
  }
  if (forbiddenError) {
    return <RouteState title="You cannot open this extraction run." message="Your account does not have policy write access." reference={forbiddenError.correlationId} />;
  }
  if (notFoundError || !Number.isInteger(numericId) || numericId < 1) {
    return <RouteState title="Extraction run not found." message="Return to Process Policies and choose another run." />;
  }

  const data = run.data?.data;

  return (
    <main id="main-content" className="pp-page" tabIndex={-1}>
      <nav className="pp-breadcrumb" aria-label="Breadcrumb">
        <Link to={`/policies/process?page=${page}`}>Process Policies</Link>
        <span>/</span>
        <span>Run {runId}</span>
      </nav>
      {run.isPending ? <div className="pp-skeleton" aria-hidden="true"><span /><span /></div> : null}
      {run.isError && !notFoundError ? (
        <section className="pp-section-error" aria-live="polite">
          <strong>Extraction run unavailable</strong>
          <button type="button" className="secondary-action" onClick={() => void run.refetch()}>Retry</button>
        </section>
      ) : null}
      {data ? (
        <section className="pp-run" aria-labelledby="pp-run-heading">
          <header className="pp-page-header">
            <div>
              <p>Extraction run</p>
              <h1 id="pp-run-heading">Run {data.id}</h1>
              <span>{data.status} · {data.duration_label}</span>
            </div>
            {data.policy_href ? <a className="secondary-action" href={data.policy_href}>Open policy</a> : null}
          </header>
          <dl className="pp-job-meta">
            <div><dt>Correlation</dt><dd>{data.correlation_id}</dd></div>
            <div><dt>Document SHA</dt><dd>{data.document_sha256_short}</dd></div>
            <div><dt>Started</dt><dd>{data.started_at}</dd></div>
            <div><dt>Completed</dt><dd>{data.completed_at || "—"}</dd></div>
            <div><dt>Document type</dt><dd>{data.document_type || "—"}</dd></div>
            <div><dt>Policy type</dt><dd>{data.resolved_policy_type || data.requested_policy_type || "—"}</dd></div>
            <div><dt>Extraction model</dt><dd>{data.extraction_model || "—"}</dd></div>
            <div><dt>Tokens</dt><dd>{data.total_tokens || "—"}</dd></div>
            <div><dt>Cost</dt><dd>{data.cost_label || "—"}</dd></div>
            <div><dt>Error class</dt><dd>{data.error_class || "—"}</dd></div>
          </dl>
          <div className="pp-row-actions">
            <Link className="secondary-action" to={data.back_href.replace(/^\/app/, "") || "/policies/process"}>
              Back to history
            </Link>
          </div>
        </section>
      ) : null}
    </main>
  );
}
