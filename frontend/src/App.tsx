import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";

import { ApiError, getSession } from "./api/client";

function redirectToSignIn(): void {
  const returnTarget = `${window.location.pathname}${window.location.search}`;
  window.location.assign(`/?next=${encodeURIComponent(returnTarget)}`);
}

export function App() {
  const session = useQuery({
    queryKey: ["session"],
    queryFn: ({ signal }) => getSession(signal),
  });

  useEffect(() => {
    if (session.error instanceof ApiError && session.error.status === 401) {
      redirectToSignIn();
    }
  }, [session.error]);

  return (
    <div className="foundation-shell">
      <header className="foundation-header">
        <a className="brand" href="/app" aria-label="PolicyParse home">
          <span className="brand-mark" aria-hidden="true">P</span>
          <span>
            <strong>PolicyParse</strong>
            <small>React migration</small>
          </span>
        </a>
      </header>
      <main id="main-content" className="foundation-main" tabIndex={-1}>
        {session.isPending ? (
          <section className="foundation-panel" aria-live="polite">
            <p className="eyeline">Secure session</p>
            <h1>Connecting to the policy platform…</h1>
            <p>Resolving your server-side session and permissions.</p>
          </section>
        ) : session.isError ? (
          <section className="foundation-panel error-panel" role="alert">
            <p className="eyeline">Connection unavailable</p>
            <h1>We could not open the React workspace.</h1>
            <p>
              {session.error instanceof ApiError
                ? `${session.error.message} Reference ${session.error.correlationId}.`
                : "Try again. If the problem continues, contact an administrator."}
            </p>
            <button type="button" onClick={() => void session.refetch()}>
              Try again
            </button>
          </section>
        ) : (
          <section className="foundation-panel" aria-labelledby="foundation-title">
            <p className="eyeline">API foundation connected</p>
            <h1 id="foundation-title">React workspace is ready.</h1>
            <p>
              Signed in as <strong>{session.data.data.email}</strong>. Page migrations
              can now use the shared FastAPI runtime through typed JSON contracts.
            </p>
            <dl className="foundation-facts">
              <div>
                <dt>Role</dt>
                <dd>{session.data.data.role}</dd>
              </div>
              <div>
                <dt>Capabilities</dt>
                <dd>{session.data.data.capabilities.length}</dd>
              </div>
              <div>
                <dt>Enabled workflows</dt>
                <dd>{session.data.data.enabled_workflows.join(", ")}</dd>
              </div>
            </dl>
          </section>
        )}
      </main>
    </div>
  );
}
